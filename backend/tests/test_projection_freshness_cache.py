"""The freshness cache must never extend the configured maximum age."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.services import eligibility_service as elig


class FakeDB:
    def __init__(self, ts):
        self.ts, self.queries = ts, 0

    def execute(self, *_a, **_k):
        self.queries += 1
        return SimpleNamespace(all=lambda: [SimpleNamespace(code="AFYACALL_SUBSCRIBER", last_success_at=self.ts)])


def test_cached_fresh_verdict_turns_stale_when_max_age_passes(monkeypatch):
    monkeypatch.setattr(elig.settings, "subscription_projection_max_age_hours", 2.0)
    elig._fresh_cache.clear()
    now = datetime.now(timezone.utc)
    db = FakeDB(now - timedelta(hours=2) + timedelta(seconds=1))   # 1 s from the limit
    assert elig.projection_freshness(db, ["AFYACALL_SUBSCRIBER"], cache_seconds=30) == {}

    real_dt = elig.datetime

    class Later(real_dt):
        @classmethod
        def now(cls, tz=None):
            return real_dt.now(tz) + timedelta(seconds=5)
    monkeypatch.setattr(elig, "datetime", Later)
    stale = elig.projection_freshness(db, ["AFYACALL_SUBSCRIBER"], cache_seconds=30)
    assert "AFYACALL_SUBSCRIBER" in stale       # cache hit, but age re-evaluated
    assert db.queries == 2                      # a stale reading is always confirmed from the DB


def test_healed_projection_is_seen_despite_cached_stale_timestamp(monkeypatch):
    monkeypatch.setattr(elig.settings, "subscription_projection_max_age_hours", 2.0)
    elig._fresh_cache.clear()
    now = datetime.now(timezone.utc)
    db = FakeDB(now - timedelta(hours=49))
    assert elig.projection_freshness(db, ["AFYACALL_SUBSCRIBER"], cache_seconds=30)
    db.ts = now  # a sync succeeded
    assert elig.projection_freshness(db, ["AFYACALL_SUBSCRIBER"], cache_seconds=30) == {}
    db.queries = 0
    assert elig.projection_freshness(db, ["AFYACALL_SUBSCRIBER"], cache_seconds=30) == {}
    assert db.queries == 0                      # fresh readings are served from the cache
