"""Mandatory campaign dispatch hours: 08:00 <= local time < 18:30,
Africa/Dar_es_Salaam, every day (owner business rule, 2026-12-28).

Code constants on purpose: there is no setting, API or switch that widens
them. Campaigns may only use narrower windows. Enforced by the dispatch
workers immediately before every gateway request (so retries, resends,
recovery and replays - which all re-enter through the dispatchers - are
covered), by run start/resume, by schedule validation and by the 18:30
auto-pause. OTPs and other transactional messages do not use this path.

Fail closed: if the time cannot be established, the window is closed.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from app.core.logging import get_logger

logger = get_logger(component="campaign_hours")

TZ_NAME = "Africa/Dar_es_Salaam"
TZ = ZoneInfo(TZ_NAME)
OPEN = time(8, 0)
CLOSE = time(18, 30)
CLOSED_REASON = "campaign hours closed (permitted 08:00-18:30 EAT)"


class CampaignHoursClosed(RuntimeError):
    pass


_offset = {"value": 0.0, "at": -1e9}


def _now(db=None) -> datetime:
    """Server UTC time. In staging only, the scheduler test clock offset
    applies too (cached 2 s), so boundaries can be tested; production
    refuses offsets and never reads it."""
    import time as _t

    from app.services.settings_service import clock_offset_allowed, get_setting

    now = datetime.now(timezone.utc)
    if not clock_offset_allowed():
        return now
    if db is not None:
        return now + timedelta(seconds=float(get_setting(db, "automation_clock_offset_seconds", 0) or 0))
    if _t.monotonic() - _offset["at"] > 2.0:
        from app.core.db import SessionLocal

        with SessionLocal() as s:
            _offset["value"] = float(get_setting(s, "automation_clock_offset_seconds", 0) or 0)
        _offset["at"] = _t.monotonic()
    return now + timedelta(seconds=_offset["value"])


def is_open_at(now: datetime) -> bool:
    local = now.astimezone(TZ).time()
    return OPEN <= local < CLOSE


def is_open(db=None) -> bool:
    try:
        return is_open_at(_now(db))
    except Exception as exc:  # noqa: BLE001 - fail closed
        logger.error("campaign_hours.check_failed", error_type=type(exc).__name__)
        return False


def assert_open(db=None) -> None:
    if not is_open(db):
        raise CampaignHoursClosed(CLOSED_REASON)


def window_within_hours(start: time | None, end: time | None) -> bool:
    """A campaign/schedule window must lie inside the permitted hours."""
    if start is None or end is None:
        return False
    return OPEN <= start < end <= CLOSE


def status(db=None) -> dict:
    try:
        now = _now(db)
        ok = is_open_at(now)
    except Exception:  # noqa: BLE001
        now, ok = None, False
    out = {"timezone": TZ_NAME, "opens": OPEN.strftime("%H:%M"), "closes": CLOSE.strftime("%H:%M"),
           "open_now": ok, "server_time": now.isoformat() if now else None}
    if now is not None:
        local = now.astimezone(TZ)
        if ok:
            nxt = local.replace(hour=CLOSE.hour, minute=CLOSE.minute, second=0, microsecond=0)
        else:
            nxt = local.replace(hour=OPEN.hour, minute=OPEN.minute, second=0, microsecond=0)
            if local.time() >= CLOSE:
                nxt += timedelta(days=1)
        out["next_change"] = nxt.isoformat()
    return out
