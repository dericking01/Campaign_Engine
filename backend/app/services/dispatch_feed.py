"""Fair dispatch: releases each running run's messages in small windows.

Each channel has one Kafka topic that the dispatch workers read first in,
first out. Publishing a whole run at its start made every later run on
the same channel wait behind all of it. Instead, a run's start only
queues its messages (status QUEUED) and creates one feed per channel
(campaign.dispatch_feeds). The dispatch feeder (app.workers.
dispatch_feeder_worker) then keeps, for every RUNNING run, a bounded
number of commands outstanding in the topic:

* per channel, the window is about LOOKAHEAD_SECONDS of sending at the
  channel's current rate, split equally between the runs that still have
  messages to release;
* a run whose outstanding commands (QUEUED messages up to its cursor)
  fall to half its share gets the next messages in id order;
* a run that finishes, pauses or runs out of messages stops taking a
  share, so the others get its capacity at once (work conserving);
* a new or resumed run gets its first window on the next pass and waits
  behind at most one window of the others.

Sending order and limits are unchanged: dispatch workers still claim each
message by CAS, the shared rate limiter still caps every channel and the
global ceiling, and duplicate commands are still harmless. The feed keeps
(time, cursor) checkpoints so recovery can tell commands lost after
release from commands still waiting (recovery_service.republish_stranded).
"""

from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.kafka.producer import publish_batch
from app.observability import metrics
from app.redis.client import get_redis
from app.services import run_rates

logger = get_logger(component="dispatch_feed")

LOOKAHEAD_SECONDS = 12.0  # commands outstanding per channel, in seconds of sending
MIN_CHANNEL_WINDOW = 600  # never smaller (start-up, before a rate is measured)
MIN_RUN_WINDOW = 100
MAX_RELEASE = 5000  # per run and pass
CHECKPOINT_EVERY_SECONDS = 20
CHECKPOINTS_KEPT = 400  # ~2 h at one per 20 s
STATE_KEY = "campaign:dispatch_feed:state"
STATE_TTL_SECONDS = 30


@dataclass
class Feed:
    run_id: int
    channel: str
    cursor_id: int
    released: int
    exhausted: bool
    outstanding: int = 0


def ensure_feeds(db: Session, run_id: int) -> int:
    """One feed per channel the run has messages on (idempotent). Caller commits."""
    return db.execute(text("""
        INSERT INTO campaign.dispatch_feeds (campaign_run_id, channel)
        SELECT :r, ch.channel FROM campaign.campaign_runs r JOIN campaign.campaigns c ON c.id = r.campaign_id
        CROSS JOIN unnest(c.channels) AS ch(channel)
        WHERE r.id = :r
        ON CONFLICT DO NOTHING
    """), {"r": run_id}).rowcount


def reset_feeds(db: Session, run_id: int) -> None:
    """On resume: release every still-queued message again from the start
    (commands consumed while the run was paused were no-ops). Caller commits."""
    ensure_feeds(db, run_id)
    db.execute(text("""
        UPDATE campaign.dispatch_feeds SET cursor_id = 0, checkpoints = '[]'::jsonb, exhausted_at = NULL,
               updated_at = now()
        WHERE campaign_run_id = :r
    """), {"r": run_id})


def channel_rate(channel: str, configured: float) -> float:
    measured = run_rates.channel_tps(channel) or 0.0
    return min(configured, max(measured, 0.0))


def _load_feeds(db: Session) -> list[Feed]:
    rows = db.execute(text("""
        SELECT f.campaign_run_id, f.channel, f.cursor_id, f.released, f.exhausted_at IS NOT NULL AS exhausted
        FROM campaign.dispatch_feeds f JOIN campaign.campaign_runs r ON r.id = f.campaign_run_id
        WHERE r.status = 'RUNNING'
        ORDER BY f.channel, f.campaign_run_id
    """)).all()
    return [Feed(r.campaign_run_id, r.channel, r.cursor_id, r.released, r.exhausted) for r in rows]


def _outstanding(db: Session, f: Feed) -> int:
    return db.execute(text("""
        SELECT count(*) FROM campaign.messages
        WHERE campaign_run_id = :r AND channel = :c AND status = 'QUEUED' AND id <= :cur
    """), {"r": f.run_id, "c": f.channel, "cur": f.cursor_id}).scalar()


def _release(db: Session, f: Feed, n: int) -> int:
    from app.services.dispatch_service import dispatch_command, dispatch_topic

    rows = db.execute(text("""
        SELECT id, customer_msisdn, channel, message_body, sender_id FROM campaign.messages
        WHERE campaign_run_id = :r AND channel = :c AND status = 'QUEUED' AND id > :cur
        ORDER BY id LIMIT :n
    """), {"r": f.run_id, "c": f.channel, "cur": f.cursor_id, "n": n}).all()
    exhausted = len(rows) < n
    if rows:
        publish_batch([(dispatch_topic(r.channel), r.customer_msisdn,
                        dispatch_command(r.id, f.run_id, r.customer_msisdn, r.channel, r.message_body, r.sender_id))
                       for r in rows])
    new_cursor = rows[-1].id if rows else f.cursor_id
    # CAS on the cursor: a second feeder (or a stale one) can never move it back.
    moved = db.execute(text("""
        UPDATE campaign.dispatch_feeds
        SET cursor_id = :new, released = released + :n, updated_at = now(),
            exhausted_at = CASE WHEN :ex THEN now() ELSE NULL END,
            checkpoints = CASE
                WHEN jsonb_array_length(checkpoints) = 0
                  OR (checkpoints -> -1 ->> 0)::float8 < :now - :every
                THEN (SELECT COALESCE(jsonb_agg(e ORDER BY o), '[]'::jsonb) FROM (
                        SELECT e, o FROM jsonb_array_elements(checkpoints || jsonb_build_array(
                            jsonb_build_array(CAST(:now AS float8), CAST(:new AS bigint)))) WITH ORDINALITY x(e, o)
                        ORDER BY o DESC LIMIT :keep) k)
                ELSE checkpoints END
        WHERE campaign_run_id = :r AND channel = :c AND cursor_id = :old
    """), {"new": new_cursor, "n": len(rows), "ex": exhausted, "now": time.time(), "every": CHECKPOINT_EVERY_SECONDS,
           "keep": CHECKPOINTS_KEPT, "r": f.run_id, "c": f.channel, "old": f.cursor_id}).rowcount
    db.commit()
    if not moved:
        logger.warning("dispatch_feed.cursor_moved_elsewhere", campaign_run_id=f.run_id, channel=f.channel)
        return 0
    if rows:
        metrics.incr("dispatch:commands_published", len(rows))
    f.cursor_id, f.released, f.exhausted = new_cursor, f.released + len(rows), exhausted
    return len(rows)


def feed_once(db: Session, *, configured: dict[str, float] | None = None, sending_open: bool = True) -> dict:
    """One pass over every RUNNING run's feeds. Returns the state shown by
    the run monitor (also stored in Redis)."""
    if configured is None:
        from app.redis.ratelimit import effective_factor, get_limits
        lim = get_limits()
        configured = {c: v * effective_factor() for c, v in lim.channel.items()}
    feeds = _load_feeds(db)
    db.rollback()
    by_channel: dict[str, list[Feed]] = {}
    for f in feeds:
        by_channel.setdefault(f.channel, []).append(f)
    state: dict = {"ts": time.time(), "sending_open": sending_open, "channels": {}}
    for channel, fs in by_channel.items():
        cap = float(configured.get(channel) or 0.0)
        rate = channel_rate(channel, cap)
        window = max(MIN_CHANNEL_WINDOW, math.ceil(max(rate, 1.0) * LOOKAHEAD_SECONDS))
        for f in fs:
            f.outstanding = _outstanding(db, f)
        db.rollback()
        wanting = [f for f in fs if not f.exhausted]
        share = max(MIN_RUN_WINDOW, math.ceil(window / max(1, len(wanting))))
        released = {}
        if sending_open:
            for f in wanting:
                if f.outstanding <= share // 2:
                    released[f.run_id] = _release(db, f, min(MAX_RELEASE, share - f.outstanding))
                    f.outstanding += released[f.run_id]
        active = [f for f in fs if not f.exhausted or f.outstanding > 0]
        state["channels"][channel] = {
            "capacity_tps": round(cap, 1),
            "measured_tps": round(rate, 1),
            "runs_sharing": len(active),
            "share_tps": round(cap / max(1, len(active)), 1),
            "runs": {str(f.run_id): {"outstanding": f.outstanding, "released": f.released,
                                     "exhausted": f.exhausted, "just_released": released.get(f.run_id, 0)}
                     for f in fs},
        }
    try:
        get_redis().set(STATE_KEY, json.dumps(state), ex=STATE_TTL_SECONDS)
    except Exception:  # noqa: BLE001 - display only
        pass
    return state


def read_state() -> dict | None:
    try:
        raw = get_redis().get(STATE_KEY)
    except Exception:  # noqa: BLE001
        return None
    return json.loads(raw) if raw else None
