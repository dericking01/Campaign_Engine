"""Retry scheduling and recovery (Phase 2 §6, D-4).

All functions are set-based, bounded per call, idempotent, and safe with
several concurrent callers (FOR UPDATE SKIP LOCKED + status CAS).
Anything that must reach Kafka is written to the transactional outbox in
the same transaction as the state change, so a crash can never leave a
message moved to QUEUED without its dispatch command (the pre-Phase-2
retry scheduler committed QUEUED and only then published directly).

* retry_due_messages      RETRYING (due, run RUNNING) -> QUEUED + command
* expire_stale_claims     SUBMITTING older than the claim expiry ->
                          FAILED_UNCONFIRMED (reason CLAIM_EXPIRED); never
                          back to QUEUED (the request may have been sent)
* republish_stranded      QUEUED messages whose command was lost (all
                          commands published before them were consumed,
                          yet they are still QUEUED) -> new command
* sweep_runs              completion for RUNNING runs (cheap EXISTS) and
                          finalisation (rotation reservations, totals) for
                          COMPLETED/CANCELLED runs with nothing in flight
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.observability import metrics
from app.services import dispatch_service as ds
from app.services import eligibility_service as elig
from app.services import frequency_service as freq

settings = get_settings()
logger = get_logger(component="recovery")

_COMMAND_EVENT_SQL = """
    INSERT INTO campaign.events (created_at, aggregate_type, aggregate_id, event_type, payload, kafka_topic, kafka_key)
    SELECT now(), 'message', moved.id::text, 'dispatch.command',
           jsonb_build_object('message_id', moved.id, 'campaign_run_id', moved.campaign_run_id,
                              'customer_msisdn', moved.customer_msisdn, 'channel', moved.channel,
                              'text', moved.message_body, 'sender_id', moved.sender_id,
                              'reason', CAST(:reason AS text)),
           'campaign.dispatch.' || lower(moved.channel), moved.customer_msisdn
    FROM moved
"""


def retry_due_messages(db: Session, limit: int = 1000) -> int:
    """RETRYING -> QUEUED for due messages of RUNNING runs only (paused or
    stopped runs keep/cancel theirs). Max attempts were already enforced
    when the transient failure was recorded; eligibility is re-checked by
    the pre-submission check of the next attempt. The CAS makes a double
    move impossible, so a message can never get two effective retries."""
    n = db.execute(
        text(f"""
            WITH due AS (
                SELECT m.id, m.campaign_run_id FROM campaign.messages m
                JOIN campaign.campaign_runs r ON r.id = m.campaign_run_id AND r.status = 'RUNNING'
                WHERE m.status = 'RETRYING' AND m.next_attempt_at <= now()
                ORDER BY m.next_attempt_at
                LIMIT :limit
                FOR UPDATE OF m SKIP LOCKED
            ), moved AS (
                UPDATE campaign.messages m SET status = 'QUEUED', next_attempt_at = NULL, updated_at = now()
                FROM due WHERE m.id = due.id AND m.campaign_run_id = due.campaign_run_id AND m.status = 'RETRYING'
                RETURNING m.id, m.campaign_run_id, m.customer_msisdn, m.channel, m.message_body, m.sender_id
            )
            {_COMMAND_EVENT_SQL}
        """),
        {"limit": limit, "reason": "retry"},
    ).rowcount
    db.commit()
    if n:
        metrics.incr("retry:requeued", n)
        logger.info("recovery.retries_requeued", count=n)
    return n


def expire_stale_claims(db: Session, *, expiry_seconds: int | None = None, limit: int = 1000) -> int:
    expiry = expiry_seconds if expiry_seconds is not None else settings.dispatch_claim_expiry_seconds
    rows = db.execute(
        text("""
            WITH expired AS (
                SELECT id, campaign_run_id, claim_token FROM campaign.messages
                WHERE status = 'SUBMITTING' AND claimed_at < now() - make_interval(secs => :expiry)
                ORDER BY claimed_at
                LIMIT :limit
                FOR UPDATE SKIP LOCKED
            )
            UPDATE campaign.messages m
            SET status = 'FAILED_UNCONFIRMED', last_outcome = 'CLAIM_EXPIRED',
                last_error = 'claim by ' || coalesce(m.claimed_by, '?') || ' expired after '
                             || CAST(:expiry AS text) || 's without a recorded outcome',
                updated_at = now()
            FROM expired e
            WHERE m.id = e.id AND m.campaign_run_id = e.campaign_run_id
              AND m.status = 'SUBMITTING' AND m.claim_token = e.claim_token
            RETURNING m.id, m.campaign_run_id, m.customer_msisdn, m.channel, m.attempt_count, m.claim_token,
                      m.claimed_by
        """),
        {"expiry": expiry, "limit": limit},
    ).all()
    if not rows:
        db.commit()
        return 0
    db.execute(
        text("""
            INSERT INTO campaign.message_attempts
                (campaign_run_id, message_id, attempt_number, outcome, claim_token, worker_id, outcome_detail,
                 kannel_response_body)
            SELECT k.rid, k.mid, k.attempt, 'AMBIGUOUS', k.tok, k.worker, 'CLAIM_EXPIRED',
                   'resolved by recovery: no outcome recorded before claim expiry'
            FROM unnest(CAST(:rids AS bigint[]), CAST(:mids AS bigint[]), CAST(:attempts AS int[]),
                        CAST(:toks AS uuid[]), CAST(:workers AS text[])) AS k(rid, mid, attempt, tok, worker)
        """),
        {
            "rids": [r.campaign_run_id for r in rows],
            "mids": [r.id for r in rows],
            "attempts": [r.attempt_count for r in rows],
            "toks": [str(r.claim_token) for r in rows],
            "workers": [r.claimed_by for r in rows],
        },
    )
    # The request may have reached the gateway: the frequency reservation
    # becomes an AMBIGUOUS contact (counted until reconciled).
    freq.set_state_for_tokens(db, [str(r.claim_token) for r in rows], "AMBIGUOUS")
    # Conservative cooldown: the request may have reached the gateway.
    db.execute(
        text("""
            INSERT INTO campaign.cooldown_state
                (customer_msisdn, campaign_category, cooldown_until, last_campaign_run_id, last_channel,
                 last_outcome, updated_at)
            SELECT DISTINCT ON (k.msisdn, COALESCE(c.cooldown_category, :default_cat))
                   k.msisdn, COALESCE(c.cooldown_category, :default_cat),
                   now() + make_interval(days => c.cooldown_days), k.rid, k.channel, 'FAILED_UNCONFIRMED', now()
            FROM unnest(CAST(:rids AS bigint[]), CAST(:msisdns AS text[]), CAST(:channels AS text[]))
                 AS k(rid, msisdn, channel)
            JOIN campaign.campaign_runs r ON r.id = k.rid
            JOIN campaign.campaigns c ON c.id = r.campaign_id
            WHERE c.cooldown_days > 0
              AND NOT EXISTS (SELECT 1 FROM campaign.staff_contacts sc WHERE sc.msisdn = k.msisdn AND sc.is_active)
            ON CONFLICT (customer_msisdn, campaign_category) DO UPDATE
            SET cooldown_until = GREATEST(campaign.cooldown_state.cooldown_until, EXCLUDED.cooldown_until),
                last_campaign_run_id = EXCLUDED.last_campaign_run_id, last_channel = EXCLUDED.last_channel,
                last_outcome = EXCLUDED.last_outcome, updated_at = now()
        """),
        {
            "rids": [r.campaign_run_id for r in rows],
            "msisdns": [r.customer_msisdn for r in rows],
            "channels": [r.channel for r in rows],
            "default_cat": elig.DEFAULT_COOLDOWN_CATEGORY,
        },
    )
    for run_id in sorted({r.campaign_run_id for r in rows}):
        count = sum(1 for r in rows if r.campaign_run_id == run_id)
        db.execute(
            text("""
                INSERT INTO campaign.events (created_at, aggregate_type, aggregate_id, event_type, payload,
                                             kafka_topic, kafka_key)
                VALUES (now(), 'campaign_run', :rid, 'message.batch_outcome',
                        jsonb_build_object('campaign_run_id', CAST(:rid AS bigint), 'status', 'FAILED_UNCONFIRMED',
                                           'reason', 'CLAIM_EXPIRED', 'count', CAST(:n AS int)),
                        'campaign.message-events', :rid)
            """),
            {"rid": str(run_id), "n": count},
        )
    db.commit()
    metrics.incr("recovery:claims_expired", len(rows))
    logger.warning("recovery.claims_expired", count=len(rows), expiry_s=expiry,
                   runs=sorted({r.campaign_run_id for r in rows}))
    return len(rows)


def republish_stranded(db: Session, *, consumed_before: dict[str, datetime], limit: int = 5000) -> int:
    """consumed_before[channel] = a time t such that every dispatch command
    published to that channel's topic before t has been consumed and
    committed (computed from Kafka offsets by the caller). A message still
    QUEUED that the dispatch feeder had released before t (its feed's
    checkpoints), whose QUEUED state also predates t and the stranded
    threshold, had its command consumed or lost without being claimed:
    publish a new one. Messages not yet released are backlog, not
    stranded. Duplicate commands are harmless (claims are CAS)."""
    total = 0
    for channel, t_s in consumed_before.items():
        n = db.execute(
            text(f"""
                WITH feeds AS (
                    -- Highest message id each running run had released before t_s
                    -- (checkpoints are (epoch, cursor) pairs written by the feeder).
                    SELECT f.campaign_run_id, f.channel,
                           (SELECT max((e ->> 1)::bigint) FROM jsonb_array_elements(f.checkpoints) e
                            WHERE (e ->> 0)::float8 < EXTRACT(EPOCH FROM CAST(:t_s AS timestamptz)))
                             AS released_before
                    FROM campaign.dispatch_feeds f JOIN campaign.campaign_runs r ON r.id = f.campaign_run_id
                    WHERE r.status = 'RUNNING' AND r.dispatch_published_at IS NOT NULL
                      AND r.dispatch_published_at < :t_s AND f.channel = :channel
                ), stranded AS (
                    SELECT m.id, m.campaign_run_id FROM feeds f
                    JOIN campaign.messages m ON m.campaign_run_id = f.campaign_run_id AND m.channel = f.channel
                    WHERE f.released_before IS NOT NULL
                      AND m.status = 'QUEUED' AND m.id <= f.released_before
                      AND m.updated_at < LEAST(CAST(:t_s AS timestamptz),
                                              now() - make_interval(secs => :threshold))
                    LIMIT :limit
                    FOR UPDATE OF m SKIP LOCKED
                ), moved AS (
                    UPDATE campaign.messages m SET updated_at = now()
                    FROM stranded s WHERE m.id = s.id AND m.campaign_run_id = s.campaign_run_id
                      AND m.status = 'QUEUED'
                    RETURNING m.id, m.campaign_run_id, m.customer_msisdn, m.channel, m.message_body, m.sender_id
                )
                {_COMMAND_EVENT_SQL}
            """),
            {"t_s": t_s, "channel": channel, "threshold": settings.stranded_queued_threshold_seconds,
             "limit": limit, "reason": "stranded"},
        ).rowcount
        db.commit()
        if n:
            total += n
            logger.warning("recovery.stranded_republished", channel=channel, count=n)
    if total:
        metrics.incr("recovery:stranded_republished", total)
    return total


def sweep_runs(db: Session) -> dict:
    """Completes RUNNING runs with nothing pending; finalises terminal runs."""
    from app.rotation import engine as rotation

    out = {"completed": 0, "finalized": 0}
    running = [r.id for r in db.execute(text("SELECT id FROM campaign.campaign_runs WHERE status = 'RUNNING'")).all()]
    db.rollback()
    for run_id in running:
        if ds.check_and_complete_run(db, run_id):
            out["completed"] += 1
    to_finalize = db.execute(
        text("""
            SELECT r.id FROM campaign.campaign_runs r
            WHERE r.status IN ('COMPLETED', 'CANCELLED') AND r.finalized_at IS NULL
              AND NOT EXISTS (SELECT 1 FROM campaign.messages m
                              WHERE m.campaign_run_id = r.id AND m.status = 'SUBMITTING')
            ORDER BY r.id LIMIT 20
        """)
    ).all()
    db.rollback()
    for row in to_finalize:
        rotation.finalize_run(db, row.id)
        if db.execute(text("SELECT status FROM campaign.campaign_runs WHERE id = :id"), {"id": row.id}).scalar() \
                == "CANCELLED":
            counts = ds.run_status_counts(db, row.id)
            db.execute(
                text("""UPDATE campaign.campaign_runs SET stats = COALESCE(stats, '{}'::jsonb) || CAST(:s AS jsonb)
                        WHERE id = :id"""),
                {"id": row.id, "s": ds._json({"message_status_counts": counts,
                                              "messages_total": sum(counts.values())})},
            )
        db.execute(text("UPDATE campaign.campaign_runs SET finalized_at = now() WHERE id = :id"), {"id": row.id})
        db.commit()
        out["finalized"] += 1
        logger.info("recovery.run_finalized", campaign_run_id=row.id)
    return out


def backlog_gauges(db: Session) -> dict:
    row = db.execute(
        text("""
            SELECT
              (SELECT count(*) FROM campaign.messages WHERE status = 'RETRYING') AS retrying,
              (SELECT count(*) FROM campaign.messages WHERE status = 'SUBMITTING') AS submitting,
              (SELECT EXTRACT(EPOCH FROM now() - min(claimed_at)) FROM campaign.messages
                WHERE status = 'SUBMITTING') AS oldest_claim_s
        """)
    ).one()
    db.rollback()
    g = {"retrying": row.retrying, "submitting": row.submitting, "oldest_claim_s": float(row.oldest_claim_s or 0)}
    for k, v in g.items():
        metrics.gauge(f"recovery:{k}", v)
    return g
