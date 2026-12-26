"""Operational switches in campaign.system_settings (Phase 3).

    automation_enabled   master kill switch for the autonomous scheduler
    dispatch_enabled     master kill switch for gateway submissions
    retention            archival/retention policy (disabled until approved)
    automation_clock_offset_seconds
                         STAGING ONLY: shifts the scheduler's clock so
                         consecutive days can be simulated; ignored (and
                         refused by the API) when ENVIRONMENT=production

Both kill switches are created FALSE by migration 0015. Reads on hot paths
go through a short per-process cache (cached_flag) - a switch turned off
takes effect within CACHE_SECONDS everywhere.
"""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import get_settings

settings = get_settings()

CACHE_SECONDS = 2.0
KNOWN_FLAGS = ("automation_enabled", "dispatch_enabled")
_cache: dict[str, tuple[float, object]] = {}
_lock = threading.Lock()


def get_setting(db: Session, key: str, default=None):
    row = db.execute(text("SELECT value FROM campaign.system_settings WHERE key = :k"), {"k": key}).first()
    return default if row is None else row[0]


def set_setting(db: Session, key: str, value, actor_id: int | None) -> None:
    db.execute(
        text("""
            INSERT INTO campaign.system_settings (key, value, updated_at, updated_by)
            VALUES (:k, CAST(:v AS jsonb), now(), :a)
            ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now(), updated_by = EXCLUDED.updated_by
        """),
        {"k": key, "v": json.dumps(value), "a": actor_id},
    )
    with _lock:
        _cache.pop(key, None)


def cached_flag(db_factory, key: str, default: bool = False) -> bool:
    """Boolean switch with a CACHE_SECONDS per-process cache. Fails closed:
    if the setting cannot be read, returns False."""
    now = time.monotonic()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < CACHE_SECONDS:
            return bool(hit[1])
    try:
        db = db_factory()
        try:
            val = bool(get_setting(db, key, default))
        finally:
            db.close()
    except Exception:  # noqa: BLE001 - unreadable switch = off
        val = False
    with _lock:
        _cache[key] = (now, val)
    return val


def clock_offset_allowed() -> bool:
    return settings.environment != "production"


def automation_now(db: Session) -> datetime:
    """Scheduler clock: real UTC time, plus the staging-only test offset."""
    now = datetime.now(timezone.utc)
    if not clock_offset_allowed():
        return now
    off = get_setting(db, "automation_clock_offset_seconds", 0) or 0
    return now + timedelta(seconds=float(off))
