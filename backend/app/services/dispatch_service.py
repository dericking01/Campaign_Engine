"""Message queuing, dispatch, and run lifecycle orchestration.

Phase 2 rewrite of the dispatch path (D-1, D-3, D-4, D-6..D-9). The full
state machine is documented in docs/architecture.md "Dispatch state
machine"; in short:

    CREATED -> QUEUED | SUPPRESSED | CANCELLED
    QUEUED -> SUBMITTING (claim) | SUPPRESSED (pre-submit check) | CANCELLED
    SUBMITTING -> SENT | RETRYING | DEAD | FAILED_UNCONFIRMED
    RETRYING -> QUEUED (retry scheduler, run RUNNING) | CANCELLED
    terminal: SENT, DEAD, FAILED_UNCONFIRMED, CANCELLED, SUPPRESSED

One submission attempt = three steps, never one long transaction:

1. claim_message(): a short transaction that CASes QUEUED -> SUBMITTING
   with a fresh claim_token (UUID = attempt id), claimed_at and claimed_by,
   and COMMITS before the gateway is contacted. No transaction or row lock
   is held during the HTTP request.
2. the Kannel request (app.gateways.kannel, pooled client).
3. record_outcome(): a separate transaction that applies the outcome only
   if the message is still SUBMITTING *with the same claim_token*. If the
   recovery reaper already resolved an expired claim (FAILED_UNCONFIRMED),
   the late outcome is stored as audit evidence only and never overwrites
   the recovery decision. Replaying it is idempotent.

A crash between 1 and 3 leaves SUBMITTING behind; the reaper resolves it
to FAILED_UNCONFIRMED after settings.dispatch_claim_expiry_seconds. The
message is never put back to QUEUED, because it may have been sent.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.gateways import kannel
from app.gateways.kannel import DispatchOutcome, GatewayDetail
from app.models.campaigns import Campaign, CampaignRun
from app.observability import metrics
from app.services import eligibility_service as elig
from app.services import frequency_service as freq
from app.services import run_progress
from app.services.audit import write_audit_log
from app.services.outbox import write_event

settings = get_settings()
logger = get_logger(component="dispatch_service")

DEFAULT_MAX_ATTEMPTS = 5
RUNNABLE_STATUSES = {"READY", "SCHEDULED"}
CANCELLABLE_MESSAGE_STATUSES = ("CREATED", "QUEUED", "RETRYING")
NON_TERMINAL_MESSAGE_STATUSES = ("CREATED", "QUEUED", "SUBMITTING", "RETRYING")
TERMINAL_MESSAGE_STATUSES = ("SENT", "DEAD", "FAILED_UNCONFIRMED", "CANCELLED", "SUPPRESSED")
# Customer may have received the message -> counts as contacted for
# cooldown and rotation (conservative for ambiguous outcomes).
CONTACTED_STATUSES = ("SENT", "FAILED_UNCONFIRMED")


def dispatch_topic(channel: str) -> str:
    return f"campaign.dispatch.{channel.lower()}"


def dispatch_command(message_id: int, campaign_run_id: int, msisdn: str, channel: str, body: str | None,
                     sender_id: str | None) -> dict:
    return {
        "message_id": message_id,
        "campaign_run_id": campaign_run_id,
        "customer_msisdn": msisdn,
        "channel": channel,
        "text": body,
        "sender_id": sender_id,
    }


# ===========================================================================
# Run start / queueing
# ===========================================================================


def _assert_campaign_hours(db: Session) -> None:
    """Start/resume only inside the mandatory campaign hours (08:00-18:30 EAT)."""
    from app.services import campaign_hours
    from app.services.campaign_service import CampaignNotRunnable

    if not campaign_hours.is_open(db):
        raise CampaignNotRunnable(campaign_hours.CLOSED_REASON)


def _assert_schedule_window(db: Session, run: CampaignRun, verb: str) -> None:
    """A scheduled run sends only inside its schedule's window (the window
    pauser would pause it again within one tick), so a start or resume
    outside it is refused with when it will happen by itself."""
    if run.trigger != "SCHEDULE" or run.schedule_id is None:
        return
    from app.services import scheduling as cal
    from app.services.campaign_service import CampaignNotRunnable
    from app.services.settings_service import automation_now

    s = db.execute(text("""
        SELECT schedule_type, run_date, weekdays, month_days, start_date, end_date, window_start, window_end,
               timezone, continue_next_window FROM campaign.schedules WHERE id = :id"""),
        {"id": run.schedule_id}).mappings().first()
    if s is None:
        return
    now = automation_now(db)
    if cal.run_window_open(s, now):
        return
    window = f"{s['window_start']:%H:%M}-{s['window_end']:%H:%M}"
    nxt = cal.next_window_start(s, now)
    if nxt is None:
        when = ("Its schedule has ended and 'Continue next window' is off, so it will not "
                f"{verb} by itself.")
    else:
        local = nxt.astimezone(cal.tz_of(s))
        day = "today" if local.date() == now.astimezone(cal.tz_of(s)).date() else f"on {local:%a %d %b}"
        when = f"It will {verb} automatically at {local:%H:%M} {day}."
    raise CampaignNotRunnable(f"This run follows its schedule, which sends only {window}. {when}")


def request_run_start(db: Session, campaign_run_id: int, actor_id: int | None = None) -> CampaignRun:
    run = db.get(CampaignRun, campaign_run_id)
    if run is None:
        raise ValueError(f"campaign_run {campaign_run_id} not found")
    if run.status not in RUNNABLE_STATUSES:
        raise ValueError(f"campaign_run {campaign_run_id} is '{run.status}', not ready to start")
    campaign = db.get(Campaign, run.campaign_id)
    from app.services.campaign_service import assert_runnable
    assert_runnable(db, campaign)  # approved and unchanged since approval (raises CampaignNotRunnable)
    _assert_campaign_hours(db)
    _assert_schedule_window(db, run, "start")
    stale = elig.projection_freshness(db, list(campaign.product_exclusion_codes or []))
    if stale:
        raise ValueError(str(elig.ProjectionStale(stale)) + " - run a subscriber sync first")

    write_event(
        db,
        aggregate_type="campaign_run",
        aggregate_id=str(campaign_run_id),
        event_type="run.start_requested",
        payload={"campaign_run_id": campaign_run_id},
        kafka_topic="campaign.audience.events",
        kafka_key=str(campaign_run_id),
    )
    write_audit_log(
        db, actor_id=actor_id, action="campaign_run.start", entity_type="campaign_run", entity_id=str(campaign_run_id)
    )
    db.commit()
    run_progress.update(campaign_run_id, "waiting_start", start_requested_at=time.time())
    return run


def _materialize_messages(db: Session, campaign_run_id: int, campaign) -> None:
    """Campaign-level content (message_template / channel_messages)."""
    params = {
        "run_id": campaign_run_id,
        "message_body": campaign.message_template,
        "channel_messages": json.dumps(campaign.channel_messages or {}),
        "channels": campaign.channels,
        "sender_id_override": campaign.sender_id,
    }
    # sender_id: campaign override, else the channel default - resolved once
    # here and carried on the row (dispatch never looks it up again).
    db.execute(
        text("""
            INSERT INTO campaign.messages
                (campaign_run_id, customer_msisdn, channel, status, message_body, sender_id)
            SELECT :run_id, am.customer_msisdn, ch.channel, 'QUEUED',
                   COALESCE(NULLIF(CAST(:channel_messages AS jsonb) ->> ch.channel, ''), :message_body),
                   COALESCE(:sender_id_override, cc.sender_id)
            FROM campaign.audience_members am
            CROSS JOIN unnest(CAST(:channels AS text[])) AS ch(channel)
            JOIN campaign.channel_configs cc ON cc.channel = ch.channel
            WHERE am.campaign_run_id = :run_id AND am.eligible
            ON CONFLICT (campaign_run_id, customer_msisdn, channel) DO NOTHING
        """),
        params,
    )
    if campaign.include_staff_notifications:
        # Compliance copies: every active staff contact receives every message
        # (deduplicated against the audience by the unique constraint).
        db.execute(
            text("""
                INSERT INTO campaign.messages
                    (campaign_run_id, customer_msisdn, channel, status, message_body, sender_id)
                SELECT :run_id, sc.msisdn, ch.channel, 'QUEUED',
                       COALESCE(NULLIF(CAST(:channel_messages AS jsonb) ->> ch.channel, ''), :message_body),
                       COALESCE(:sender_id_override, cc.sender_id)
                FROM campaign.staff_contacts sc
                CROSS JOIN unnest(CAST(:channels AS text[])) AS ch(channel)
                JOIN campaign.channel_configs cc ON cc.channel = ch.channel
                WHERE sc.is_active
                ON CONFLICT (campaign_run_id, customer_msisdn, channel) DO NOTHING
            """),
            params,
        )


def _has_variants(db: Session, campaign_id: int) -> bool:
    return db.execute(text("SELECT EXISTS (SELECT 1 FROM campaign.campaign_variants WHERE campaign_id = :c)"),
                      {"c": campaign_id}).scalar()


def _series_step(db: Session, run, campaign) -> int | None:
    if campaign.campaign_type != "SERIES":
        return None
    if run.series_step:
        return run.series_step
    step = db.execute(text("""SELECT count(*) + 1 FROM campaign.campaign_runs
                              WHERE campaign_id = :c AND id <> :r AND started_at IS NOT NULL"""),
                      {"c": campaign.id, "r": run.id}).scalar()
    run.series_step = step
    return step


def _materialize_variant_messages(db: Session, run, campaign) -> None:
    """Assigns each eligible audience member its approved variant
    (strategy_service) and creates one message per channel with that
    variant's exact body and template version. Members without a variant
    (A/B holdout; an exhausted series) receive nothing. Per-customer
    {{zone}} is resolved here (fallback from the template version)."""
    from app.services import strategy_service as ss

    step = _series_step(db, run, campaign)
    counts = ss.assign_run_variants(db, campaign, run.id, series_step=step)
    params = {"run_id": run.id, "channels": campaign.channels, "sender_id_override": campaign.sender_id,
              "cid": campaign.id}
    db.execute(
        text("""
            INSERT INTO campaign.messages
                (campaign_run_id, customer_msisdn, channel, status, message_body, sender_id, variant_key,
                 template_version_id)
            SELECT :run_id, am.customer_msisdn, cv.channel, 'QUEUED',
                   replace(cv.body, '{{zone}}', COALESCE(NULLIF(am.zone, ''), cv.variables ->> 'zone', '')),
                   COALESCE(:sender_id_override, cc.sender_id), cv.variant_key, cv.template_version_id
            FROM campaign.audience_members am
            JOIN campaign.campaign_variants cv ON cv.campaign_id = :cid AND cv.variant_key = am.variant_key
                 AND cv.channel = ANY(CAST(:channels AS text[]))
            JOIN campaign.channel_configs cc ON cc.channel = cv.channel
            WHERE am.campaign_run_id = :run_id AND am.eligible
            ON CONFLICT (campaign_run_id, customer_msisdn, channel) DO NOTHING
        """),
        params,
    )
    if campaign.include_staff_notifications:
        # Compliance copies: the fallback (else first) variant of each channel.
        db.execute(
            text("""
                INSERT INTO campaign.messages
                    (campaign_run_id, customer_msisdn, channel, status, message_body, sender_id, variant_key,
                     template_version_id)
                SELECT DISTINCT ON (sc.msisdn, cv.channel) :run_id, sc.msisdn, cv.channel, 'QUEUED',
                       replace(cv.body, '{{zone}}', COALESCE(cv.variables ->> 'zone', '')),
                       COALESCE(:sender_id_override, cc.sender_id), cv.variant_key, cv.template_version_id
                FROM campaign.staff_contacts sc
                JOIN campaign.campaign_variants cv ON cv.campaign_id = :cid AND cv.channel = ANY(CAST(:channels AS text[]))
                JOIN campaign.channel_configs cc ON cc.channel = cv.channel
                WHERE sc.is_active
                ORDER BY sc.msisdn, cv.channel, cv.is_fallback DESC, cv.priority, cv.variant_key
                ON CONFLICT (campaign_run_id, customer_msisdn, channel) DO NOTHING
            """),
            params,
        )
    logger.info("dispatch.variants_assigned", campaign_run_id=run.id, series_step=step, **counts)


def _snapshot_subscriptions(db: Session, campaign_run_id: int) -> None:
    """Products each about-to-be-messaged customer is subscribed to when
    dispatch starts (the churn-intelligence cohort baseline)."""
    db.execute(
        text("""
            INSERT INTO campaign.contact_subscriptions (campaign_run_id, customer_msisdn, product_code)
            SELECT DISTINCT m.campaign_run_id, m.customer_msisdn, s.product_code
            FROM campaign.messages m
            JOIN campaign.customer_subscription_state s
              ON s.customer_msisdn = m.customer_msisdn AND s.is_subscribed
            WHERE m.campaign_run_id = :rid AND m.status = 'QUEUED'
            ON CONFLICT DO NOTHING
        """),
        {"rid": campaign_run_id},
    )


INIT_STATEMENT_TIMEOUT = "20min"  # bounds a run's initialisation, also one orphaned by a killed worker
_INIT_LOCK_NS = 0x72756E  # advisory lock namespace ("run"): (namespace, run id)


def queue_run_messages(db: Session, campaign_run_id: int) -> int:
    """Initialises a READY/SCHEDULED run for sending: materialises its
    messages (QUEUED), re-checks eligibility (DND / subscription / cooldown
    / frequency cap -> SUPPRESSED), snapshots subscriptions, creates its
    dispatch feeds and marks it RUNNING - all in ONE transaction, so a
    crash leaves nothing behind and the redelivered event starts over.
    The dispatch feeder then releases the messages in fair windows
    (app.services.dispatch_feed); nothing is published here.

    Concurrency (several scheduler workers): the run is initialised under a
    per-run advisory transaction lock - a second worker that receives the
    same event (duplicate delivery, rebalance, restart) finds it taken and
    retries later, by which time the run is RUNNING and it only verifies.
    The final step moves the run to RUNNING only from READY/SCHEDULED: a run
    cancelled meanwhile is never overwritten (everything rolls back).
    Returns the number of messages queued."""
    got = db.execute(text("SELECT pg_try_advisory_xact_lock(:ns, :id)"),
                     {"ns": _INIT_LOCK_NS, "id": campaign_run_id}).scalar()
    if not got:
        db.rollback()
        from app.redis.locks import LockNotAcquired
        raise LockNotAcquired(f"campaign_run {campaign_run_id} is being initialised by another worker")
    run = db.get(CampaignRun, campaign_run_id)
    if run is None:
        raise ValueError(f"campaign_run {campaign_run_id} not found")
    db.refresh(run)
    if run.status in ("RUNNING", "PAUSED"):
        # Redelivered event for an initialised run: make sure its feeds exist.
        from app.services import dispatch_feed
        dispatch_feed.ensure_feeds(db, campaign_run_id)
        db.commit()
        logger.info("dispatch.run_already_initialised", campaign_run_id=campaign_run_id, status=run.status)
        if run.status == "RUNNING":
            check_and_complete_run(db, campaign_run_id, force=True)
        return 0
    if run.status not in RUNNABLE_STATUSES:
        logger.info("dispatch.skip_not_runnable", campaign_run_id=campaign_run_id, status=run.status)
        db.rollback()
        return 0

    campaign = db.get(Campaign, run.campaign_id)
    if campaign is None:
        raise ValueError(f"campaign {run.campaign_id} not found")

    stale = elig.projection_freshness(db, list(campaign.product_exclusion_codes or []))
    if stale:
        # Fail closed: leave the run READY (operator syncs, then starts again).
        db.execute(
            text("UPDATE campaign.campaign_runs SET status_reason = :r, updated_at = now() WHERE id = :id"),
            {"id": campaign_run_id, "r": f"start refused: {elig.ProjectionStale(stale)}"[:500]},
        )
        db.commit()
        logger.warning("dispatch.start_refused_projection_stale", campaign_run_id=campaign_run_id, stale=stale)
        metrics.incr("eligibility:projection_stale_refusals")
        return 0

    t0 = time.monotonic()
    db.execute(text(f"SET LOCAL statement_timeout = '{INIT_STATEMENT_TIMEOUT}'"))
    db.execute(text("SELECT set_config('application_name', :n, true)"), {"n": run_progress.APP_NAME.format(run.id)})
    run_progress.step(campaign_run_id, "materialize")
    if _has_variants(db, campaign.id):
        _materialize_variant_messages(db, run, campaign)
    else:
        _materialize_messages(db, campaign_run_id, campaign)
    # (variant assignment sets its own shorter timeout; the remaining steps get this one)
    db.execute(text(f"SET LOCAL statement_timeout = '{INIT_STATEMENT_TIMEOUT}'"))

    run_progress.step(campaign_run_id, "eligibility")
    suppressed = elig.suppress_ineligible_at_start(db, campaign_run_id, status="QUEUED")
    run_progress.step(campaign_run_id, "subscriptions")
    _snapshot_subscriptions(db, campaign_run_id)

    from app.services import dispatch_feed
    dispatch_feed.ensure_feeds(db, campaign_run_id)
    moved = db.execute(
        text("""
            UPDATE campaign.campaign_runs
            SET status = 'RUNNING', started_at = COALESCE(started_at, clock_timestamp()), status_reason = NULL,
                dispatch_published_at = clock_timestamp(), updated_at = clock_timestamp()
            WHERE id = :run_id AND status IN ('READY', 'SCHEDULED')
        """),
        {"run_id": campaign_run_id},
    ).rowcount
    if not moved:
        db.rollback()
        logger.warning("dispatch.init_abandoned_status_changed", campaign_run_id=campaign_run_id)
        return 0
    queued = db.execute(text("SELECT count(*) FROM campaign.messages WHERE campaign_run_id = :r AND status = 'QUEUED'"),
                        {"r": campaign_run_id}).scalar()
    db.commit()
    secs = round(time.monotonic() - t0, 1)
    if any(suppressed.values()):
        logger.info("dispatch.run_start_suppressed", campaign_run_id=campaign_run_id, **suppressed)
        metrics.incr("dispatch:suppressed_at_start", sum(suppressed.values()))
    run_progress.step(campaign_run_id, "sending", queued=queued, suppressed=sum(suppressed.values()),
                      init_seconds=secs)
    logger.info("dispatch.run_initialised", campaign_run_id=campaign_run_id, queued=queued, seconds=secs)
    # Zero-eligible / fully-suppressed runs have nothing to dispatch and must
    # still complete (D-8).
    check_and_complete_run(db, campaign_run_id, force=True)
    return queued


# ===========================================================================
# Pause / resume / stop
# ===========================================================================


def pause_run(db: Session, campaign_run_id: int, actor_id: int | None = None, reason: str | None = None) -> bool:
    """RUNNING -> PAUSED. Dispatchers stop claiming (the claim CAS requires
    RUNNING); in-flight SUBMITTING requests finish and record normally;
    RETRYING messages stay RETRYING until the run resumes."""
    result = db.execute(
        text("""
            UPDATE campaign.campaign_runs SET status = 'PAUSED', paused_at = now(), status_reason = :reason,
                   updated_at = now()
            WHERE id = :id AND status = 'RUNNING'
        """),
        {"id": campaign_run_id, "reason": reason},
    )
    if result.rowcount > 0:
        write_audit_log(
            db, actor_id=actor_id, action="campaign_run.pause", entity_type="campaign_run",
            entity_id=str(campaign_run_id), reason=reason,
        )
    db.commit()
    return result.rowcount > 0


def resume_run(db: Session, campaign_run_id: int, actor_id: int | None = None) -> int:
    """PAUSED -> RUNNING; the dispatch feeder then releases every
    still-QUEUED message again (commands consumed during the pause were
    no-ops). Returns the number of queued messages, or -1 if the run was
    not PAUSED."""
    run = db.get(CampaignRun, campaign_run_id)
    if run is None or run.status != "PAUSED":
        return -1
    campaign = db.get(Campaign, run.campaign_id)
    from app.services.campaign_service import assert_runnable
    assert_runnable(db, campaign)  # approved and unchanged since approval (raises CampaignNotRunnable)
    _assert_campaign_hours(db)
    _assert_schedule_window(db, run, "resume")
    stale = elig.projection_freshness(db, list(campaign.product_exclusion_codes or []))
    if stale:
        raise ValueError(str(elig.ProjectionStale(stale)) + " - run a subscriber sync first")
    result = db.execute(
        text("""
            UPDATE campaign.campaign_runs SET status = 'RUNNING', status_reason = NULL, updated_at = now()
            WHERE id = :id AND status = 'PAUSED'
        """),
        {"id": campaign_run_id},
    )
    if result.rowcount == 0:
        db.commit()
        return -1
    write_audit_log(
        db, actor_id=actor_id, action="campaign_run.resume", entity_type="campaign_run", entity_id=str(campaign_run_id)
    )
    from app.services import dispatch_feed
    dispatch_feed.reset_feeds(db, campaign_run_id)  # the feeder releases its queued messages again
    queued = db.execute(text("SELECT count(*) FROM campaign.messages WHERE campaign_run_id = :r AND status = 'QUEUED'"),
                        {"r": campaign_run_id}).scalar()
    db.commit()
    check_and_complete_run(db, campaign_run_id, force=True)
    return queued


def stop_run(db: Session, campaign_run_id: int, actor_id: int | None = None) -> bool:
    """READY/SCHEDULED/RUNNING/PAUSED -> CANCELLED (terminal). Every
    not-yet-submitted message (CREATED/QUEUED/RETRYING) is CANCELLED;
    SUBMITTING requests in flight finish and record their real outcome.
    Rotation reservations are released by the recovery loop's
    finalisation once nothing is in flight."""
    result = db.execute(
        text("""
            UPDATE campaign.campaign_runs SET status = 'CANCELLED', completed_at = now(), updated_at = now()
            WHERE id = :id AND status IN ('READY', 'SCHEDULED', 'RUNNING', 'PAUSED')
        """),
        {"id": campaign_run_id},
    )
    if result.rowcount > 0:
        cancelled = db.execute(
            text("""
                UPDATE campaign.messages SET status = 'CANCELLED', updated_at = now()
                WHERE campaign_run_id = :id AND status = ANY(:statuses)
            """),
            {"id": campaign_run_id, "statuses": list(CANCELLABLE_MESSAGE_STATUSES)},
        ).rowcount
        write_audit_log(
            db, actor_id=actor_id, action="campaign_run.stop", entity_type="campaign_run",
            entity_id=str(campaign_run_id), new_value={"messages_cancelled": cancelled},
        )
    db.commit()
    return result.rowcount > 0


# ===========================================================================
# Completion (D-7, D-8)
# ===========================================================================


def run_status_counts(db: Session, campaign_run_id: int) -> dict[str, int]:
    rows = db.execute(
        text("SELECT status, count(*) AS n FROM campaign.messages WHERE campaign_run_id = :id GROUP BY status"),
        {"id": campaign_run_id},
    ).all()
    return {r.status: r.n for r in rows}


def has_pending_messages(db: Session, campaign_run_id: int) -> bool:
    """EXISTS probe per non-terminal status on ix_messages_run_status - a
    handful of index lookups, independent of run size (replaces the
    count(*) per message event)."""
    return bool(
        db.execute(
            text("""
                SELECT EXISTS (
                    SELECT 1 FROM campaign.messages
                    WHERE campaign_run_id = :id AND status = ANY(:statuses)
                )
            """),
            {"id": campaign_run_id, "statuses": list(NON_TERMINAL_MESSAGE_STATUSES)},
        ).scalar()
    )


def check_and_complete_run(db: Session, campaign_run_id: int, *, force: bool = False) -> bool:
    """RUNNING -> COMPLETED once no message is CREATED/QUEUED/SUBMITTING/
    RETRYING. Idempotent (CAS on status). Stores reconciled per-status
    totals in campaign_runs.stats and emits one run.completed event."""
    if has_pending_messages(db, campaign_run_id):
        db.rollback()
        return False
    counts = run_status_counts(db, campaign_run_id)
    total = sum(counts.values())
    stats = {"message_status_counts": counts, "messages_total": total,
             "reconciled": sum(counts.get(s, 0) for s in TERMINAL_MESSAGE_STATUSES) == total}
    result = db.execute(
        text("""
            UPDATE campaign.campaign_runs
            SET status = 'COMPLETED', completed_at = now(), updated_at = now(),
                stats = COALESCE(stats, '{}'::jsonb) || CAST(:stats AS jsonb)
            WHERE id = :id AND status = 'RUNNING'
        """),
        {"id": campaign_run_id, "stats": _json(stats)},
    )
    if result.rowcount > 0:
        write_event(
            db,
            aggregate_type="campaign_run",
            aggregate_id=str(campaign_run_id),
            event_type="run.completed",
            payload={"campaign_run_id": campaign_run_id, **stats},
            kafka_topic="campaign.analytics.events",
            kafka_key=str(campaign_run_id),
        )
        logger.info("dispatch.run_completed", campaign_run_id=campaign_run_id, **{"total": total})
        metrics.incr("runs:completed")
    db.commit()
    return result.rowcount > 0


def _json(obj) -> str:
    import json

    return json.dumps(obj)


# ===========================================================================
# Submission attempt: suppress / claim / outcome
# ===========================================================================


def suppress_messages(db: Session, campaign_run_id: int, items: list[tuple[int, str]]) -> int:
    """Pre-submission eligibility failures: QUEUED -> SUPPRESSED (CAS) with
    the reason; no limiter capacity is consumed. Emits one outbox event
    for completion tracking. Caller commits."""
    if not items:
        return 0
    ids = [i for i, _ in items]
    reasons = [r for _, r in items]
    n = db.execute(
        text("""
            UPDATE campaign.messages m
            SET status = 'SUPPRESSED', suppression_reason = k.reason, updated_at = now()
            FROM unnest(CAST(:ids AS bigint[]), CAST(:reasons AS text[])) AS k(id, reason)
            WHERE m.campaign_run_id = :rid AND m.id = k.id AND m.status = 'QUEUED'
        """),
        {"rid": campaign_run_id, "ids": ids, "reasons": reasons},
    ).rowcount
    if n:
        write_event(
            db,
            aggregate_type="campaign_run",
            aggregate_id=str(campaign_run_id),
            event_type="message.batch_outcome",
            payload={"campaign_run_id": campaign_run_id, "status": "SUPPRESSED", "count": n},
            kafka_topic="campaign.message-events",
            kafka_key=str(campaign_run_id),
        )
    return n


@dataclass(frozen=True, slots=True)
class Claim:
    message_id: int
    campaign_run_id: int
    customer_msisdn: str
    attempt_number: int
    claim_token: str
    claimed_by: str
    is_staff: bool = False


def claim_message(db: Session, *, message_id: int, campaign_run_id: int, worker_id: str) -> Claim | None:
    """Short transaction: QUEUED -> SUBMITTING with a unique claim token,
    COMMITTED before the gateway request (D-1). Returns None if the message
    is not claimable (already handled, cancelled, or run not RUNNING).

    The global frequency reservation (app.services.frequency_service) is
    taken in the same transaction under a per-customer lock: a customer
    already at the cap is never claimed - the message becomes SUPPRESSED
    (FREQUENCY_CAP) and None is returned. Staff compliance copies are not
    customer contacts and take no reservation."""
    token = str(uuid.uuid4())
    row = db.execute(
        text("""
            UPDATE campaign.messages m
            SET status = 'SUBMITTING', attempt_count = m.attempt_count + 1, claim_token = CAST(:tok AS uuid),
                claimed_at = now(), claimed_by = :worker, updated_at = now()
            FROM campaign.campaign_runs r
            WHERE m.campaign_run_id = :rid AND m.id = :mid
              AND r.id = m.campaign_run_id
              AND m.status = 'QUEUED' AND r.status = 'RUNNING'
            RETURNING m.customer_msisdn, m.attempt_count, m.channel,
                      EXISTS (SELECT 1 FROM campaign.staff_contacts sc
                              WHERE sc.msisdn = m.customer_msisdn AND sc.is_active) AS is_staff
        """),
        {"mid": message_id, "rid": campaign_run_id, "tok": token, "worker": worker_id},
    ).first()
    if row is None:
        db.commit()
        return None
    if not row.is_staff and not freq.reserve(db, msisdn=row.customer_msisdn, campaign_run_id=campaign_run_id,
                                             message_id=message_id, channel=row.channel, claim_token=token):
        db.execute(
            text("""
                UPDATE campaign.messages
                SET status = 'SUPPRESSED', suppression_reason = :reason, attempt_count = GREATEST(attempt_count - 1, 0),
                    claim_token = NULL, claimed_at = NULL, claimed_by = NULL, updated_at = now()
                WHERE campaign_run_id = :rid AND id = :mid AND claim_token = CAST(:tok AS uuid)
            """),
            {"rid": campaign_run_id, "mid": message_id, "tok": token, "reason": freq.REASON_FREQUENCY},
        )
        write_event(
            db,
            aggregate_type="campaign_run",
            aggregate_id=str(campaign_run_id),
            event_type="message.batch_outcome",
            payload={"campaign_run_id": campaign_run_id, "status": "SUPPRESSED", "count": 1,
                     "reason": freq.REASON_FREQUENCY},
            kafka_topic="campaign.message-events",
            kafka_key=str(campaign_run_id),
        )
        db.commit()
        return None
    db.commit()
    return Claim(message_id, campaign_run_id, row.customer_msisdn, row.attempt_count, token, worker_id,
                 bool(row.is_staff))


def verify_frequency(db: Session, claim: Claim) -> bool:
    """Final re-check immediately before the gateway request."""
    return claim.is_staff or freq.verify_reservation(db, msisdn=claim.customer_msisdn, claim_token=claim.claim_token)


def release_claim(db: Session, claim: Claim) -> bool:
    """Undoes a claim that was never sent (no rate-limit slot in time, or
    the limiter is unavailable): SUBMITTING -> QUEUED, attempt not counted.
    Guarded by the claim token, so it can never undo a claim a recovery
    sweep or another worker has since resolved. Safe because the gateway
    was not contacted."""
    n = db.execute(
        text("""
            UPDATE campaign.messages
            SET status = 'QUEUED', attempt_count = GREATEST(attempt_count - 1, 0), claim_token = NULL,
                claimed_at = NULL, claimed_by = NULL, updated_at = now()
            WHERE campaign_run_id = :rid AND id = :mid AND status = 'SUBMITTING'
              AND claim_token = CAST(:tok AS uuid)
        """),
        {"rid": claim.campaign_run_id, "mid": claim.message_id, "tok": claim.claim_token},
    ).rowcount
    if n == 1:
        freq.set_state(db, claim.claim_token, "RELEASED")  # never sent: not a contact
    db.commit()
    return n == 1


def retry_backoff_seconds(attempt_count: int) -> int:
    return min(30 * (2 ** max(attempt_count - 1, 0)), settings.retry_max_backoff_seconds)


_max_attempts_cache: dict[str, tuple[float, int]] = {}


def max_attempts(db: Session, channel: str) -> int:
    import time

    hit = _max_attempts_cache.get(channel)
    if hit and time.time() - hit[0] < 60:
        return hit[1]
    row = db.execute(
        text("SELECT default_retry_policy FROM campaign.channel_configs WHERE channel = :c"), {"c": channel}
    ).first()
    value = DEFAULT_MAX_ATTEMPTS
    if row and row.default_retry_policy:
        value = int(row.default_retry_policy.get("max_attempts", DEFAULT_MAX_ATTEMPTS))
    _max_attempts_cache[channel] = (time.time(), value)
    return value


_ATTEMPT_OUTCOME = {
    DispatchOutcome.SENT: "SENT",
    DispatchOutcome.FAILED_PERMANENT: "FAILED",
    DispatchOutcome.FAILED_TRANSIENT: "FAILED",
    DispatchOutcome.FAILED_UNCONFIRMED: "AMBIGUOUS",
}


# Ledger state after an outcome: accepted and ambiguous submissions count;
# a gateway rejection or a transient refusal (retried later under a new
# reservation) establishes non-submission and releases it.
_LEDGER_STATE = {"SENT": "CONTACTED", "FAILED_UNCONFIRMED": "AMBIGUOUS", "DEAD": "RELEASED", "RETRYING": "RELEASED"}


def decide_status(outcome: DispatchOutcome, attempt_number: int, max_attempts_: int) -> tuple[str, int | None]:
    """Returns (new status, retry delay seconds or None)."""
    if outcome == DispatchOutcome.SENT:
        return "SENT", None
    if outcome == DispatchOutcome.FAILED_PERMANENT:
        return "DEAD", None
    if outcome == DispatchOutcome.FAILED_TRANSIENT:
        if attempt_number >= max_attempts_:
            return "DEAD", None
        return "RETRYING", retry_backoff_seconds(attempt_number)
    return "FAILED_UNCONFIRMED", None


def record_cooldown(db: Session, *, msisdn: str, category: str, days: int, campaign_run_id: int, channel: str,
                    outcome: str) -> None:
    """Upsert, idempotent on replay: cooldown_until only ever moves forward.
    Written in the same transaction as the outcome (E-1)."""
    if days <= 0:
        return
    db.execute(
        text("""
            INSERT INTO campaign.cooldown_state
                (customer_msisdn, campaign_category, cooldown_until, last_campaign_run_id, last_channel,
                 last_outcome, updated_at)
            VALUES (:msisdn, :cat, now() + make_interval(days => :days), :rid, :channel, :outcome, now())
            ON CONFLICT (customer_msisdn, campaign_category) DO UPDATE
            SET cooldown_until = GREATEST(campaign.cooldown_state.cooldown_until, EXCLUDED.cooldown_until),
                last_campaign_run_id = EXCLUDED.last_campaign_run_id,
                last_channel = EXCLUDED.last_channel,
                last_outcome = EXCLUDED.last_outcome,
                updated_at = now()
        """),
        {"msisdn": msisdn, "cat": category, "days": days, "rid": campaign_run_id, "channel": channel,
         "outcome": outcome},
    )


def record_outcome(
    db: Session,
    *,
    claim: Claim,
    channel: str,
    result: kannel.KannelResult,
    cooldown_category: str | None,
    cooldown_days: int,
    is_staff: bool,
) -> str | None:
    """Separate, idempotent outcome transaction (guarded by claim_token).
    Returns the new status, or None when the claim was already resolved by
    recovery (stale worker) - then the outcome is kept as audit evidence
    only and the recovery decision stands."""
    new_status, retry_in = decide_status(result.outcome, claim.attempt_number, max_attempts(db, channel))
    next_attempt_at = datetime.now(timezone.utc) + timedelta(seconds=retry_in) if retry_in else None
    updated = db.execute(
        text("""
            UPDATE campaign.messages
            SET status = :status, next_attempt_at = :next_attempt_at, last_outcome = :detail,
                last_error = :error, updated_at = now()
            WHERE campaign_run_id = :rid AND id = :mid
              AND status = 'SUBMITTING' AND claim_token = CAST(:tok AS uuid)
            RETURNING id
        """),
        {
            "status": new_status,
            "next_attempt_at": next_attempt_at,
            "detail": result.detail.value,
            "error": None if new_status == "SENT" else (result.response_body or "")[:300],
            "rid": claim.campaign_run_id,
            "mid": claim.message_id,
            "tok": claim.claim_token,
        },
    ).first()
    stale = updated is None
    db.execute(
        text("""
            INSERT INTO campaign.message_attempts
                (campaign_run_id, message_id, attempt_number, kannel_port, http_status, kannel_response_body,
                 outcome, claim_token, worker_id, outcome_detail, latency_ms)
            VALUES (:rid, :mid, :attempt, :port, :http_status, :body, :outcome, CAST(:tok AS uuid), :worker,
                    :detail, :latency)
        """),
        {
            "rid": claim.campaign_run_id,
            "mid": claim.message_id,
            "attempt": claim.attempt_number,
            "port": result.kannel_port,
            "http_status": result.http_status,
            "body": result.response_body,
            "outcome": _ATTEMPT_OUTCOME[result.outcome],
            "tok": claim.claim_token,
            "worker": claim.claimed_by,
            "detail": ("STALE_" if stale else "") + result.detail.value,
            "latency": result.latency_ms,
        },
    )
    if stale:
        # Recovery already resolved this claim (AMBIGUOUS in the ledger). A late
        # acceptance confirms the contact; a late failure keeps the conservative
        # AMBIGUOUS hold (the recovery decision stands).
        if new_status == "SENT":
            freq.set_state(db, claim.claim_token, "CONTACTED", only_from=("RESERVED", "AMBIGUOUS"))
        db.commit()
        logger.warning("dispatch.stale_outcome_ignored", message_id=claim.message_id,
                       campaign_run_id=claim.campaign_run_id, detail=result.detail.value)
        metrics.incr("dispatch:stale_outcomes")
        return None

    if not claim.is_staff:
        freq.set_state(db, claim.claim_token, _LEDGER_STATE[new_status])
    if new_status in CONTACTED_STATUSES and not is_staff:
        record_cooldown(
            db, msisdn=claim.customer_msisdn, category=elig.cooldown_category(cooldown_category), days=cooldown_days,
            campaign_run_id=claim.campaign_run_id, channel=channel, outcome=new_status,
        )

    write_event(
        db,
        aggregate_type="message",
        aggregate_id=str(claim.message_id),
        event_type="message.attempt_outcome",
        payload={
            "message_id": claim.message_id,
            "campaign_run_id": claim.campaign_run_id,
            "channel": channel,
            "status": new_status,
            "outcome": result.outcome.value,
            "detail": result.detail.value,
            "attempt_count": claim.attempt_number,
        },
        kafka_topic="campaign.message-events",
        kafka_key=str(claim.campaign_run_id),
    )
    if new_status == "DEAD":
        write_event(
            db,
            aggregate_type="message",
            aggregate_id=str(claim.message_id),
            event_type="message.dead_lettered",
            payload={
                "message_id": claim.message_id,
                "campaign_run_id": claim.campaign_run_id,
                "channel": channel,
                "final_outcome": result.outcome.value,
                "detail": result.detail.value,
                "attempts": claim.attempt_number,
            },
            kafka_topic=f"{dispatch_topic(channel)}.dlq",
            kafka_key=str(claim.message_id),
        )
    db.commit()
    return new_status


def submit_claimed(claim: Claim, *, text_body: str | None, sender_id: str) -> kannel.KannelResult:
    return kannel.send(to_msisdn=claim.customer_msisdn, text=text_body or "", sender_id=sender_id)


GATEWAY_DETAIL_METRIC = {d: f"dispatch:detail:{d.value}" for d in GatewayDetail}
