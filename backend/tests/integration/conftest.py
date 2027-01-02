"""Integration tests: run only via `deploy/staging/stagingctl.sh itest`, which
creates a fresh least-privilege scratch database (`itest`) on the ISOLATED
staging Postgres, migrates it to head, and points these tests at it
(and at staging Redis DB 9). Never runs against production.
"""

import os

import pytest

if os.environ.get("ITEST") != "1":
    pytest.skip("integration tests run via deploy/staging/stagingctl.sh itest", allow_module_level=True)

if os.environ.get("POSTGRES_DB") != "itest" or not os.environ.get("POSTGRES_HOST", "").startswith("10.250.250."):
    raise RuntimeError("refusing to run integration tests outside the staging scratch database")

from sqlalchemy import text  # noqa: E402

from app.core.db import SessionLocal, engine  # noqa: E402
from app.redis.client import get_redis  # noqa: E402

DATA_TABLES = [
    "message_attempts", "messages", "events", "audience_members", "audience_snapshots", "rotation_members",
    "rotation_state", "campaign_runs", "campaign_zone_allocations", "campaigns", "base_members", "base_versions",
    "bases", "dnd_records", "dnd_lists", "cooldown_state", "customer_subscription_state", "subscription_sync_status",
    "staff_contacts", "audit_logs", "contact_frequency", "campaign_variants", "message_template_versions",
    "message_templates", "plans", "customer_lifecycle", "customer_engagement", "attributed_outcomes", "run_metrics",
    "src_activations", "src_churn", "src_charges", "src_engagement_daily", "analytics_watermarks",
    "contact_subscriptions",
]


@pytest.fixture(autouse=True)
def clean_state():
    with engine.begin() as c:
        c.execute(text("TRUNCATE " + ", ".join(f"campaign.{t}" for t in DATA_TABLES) + " RESTART IDENTITY CASCADE"))
        c.execute(text("""
            INSERT INTO campaign.channel_configs (channel, sender_id, tps_allocation, default_retry_policy)
            VALUES ('SMS','15723',140,'{"max_attempts": 3}'), ('IVR','15723',40,'{}'), ('DOCTOR','AFYACALL',20,'{}')
            ON CONFLICT (channel) DO UPDATE SET default_retry_policy = EXCLUDED.default_retry_policy
        """))
    r = get_redis()
    assert r.connection_pool.connection_kwargs.get("db") == 9, "integration tests must use Redis DB 9"
    r.flushdb()
    from app.services import dispatch_service as ds

    getattr(ds, "_max_attempts_cache", {}).clear()
    yield


@pytest.fixture
def db():
    s = SessionLocal()
    yield s
    s.rollback()
    s.close()


@pytest.fixture
def published(monkeypatch):
    """Records dispatch-command publishes (the dispatch feeder's) instead of talking to Kafka."""
    from app.services import dispatch_feed

    sent: list[tuple[str, str, dict]] = []

    def fake_publish_batch(records):
        sent.extend(records)
        return len(records)

    monkeypatch.setattr(dispatch_feed, "publish_batch", fake_publish_batch)
    return sent


FEED_RATES = {"SMS": 195.0, "IVR": 195.0, "DOCTOR": 195.0}


def feed(db, **kw):
    """One dispatch-feeder pass (releases running runs' commands)."""
    from app.services import dispatch_feed

    return dispatch_feed.feed_once(db, configured=kw.pop("configured", FEED_RATES), **kw)
