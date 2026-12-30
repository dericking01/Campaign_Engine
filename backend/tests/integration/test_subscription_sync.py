"""Atomic, per-product subscriber projection sync (E-3/E-5)."""

import os

import pytest
from sqlalchemy import create_engine, text

from app.services import subscription_service as subs

@pytest.fixture
def source():
    """Superuser connection to seed the external (read-only to the app) table."""
    url = (f"postgresql+psycopg2://postgres:{os.environ['ITEST_PG_SUPERUSER_PASSWORD']}"
           f"@{os.environ['POSTGRES_HOST']}:5432/itest")
    eng = create_engine(url)
    with eng.begin() as c:
        c.execute(text("TRUNCATE subscription.subscribers"))

    def seed(rows):
        with eng.begin() as c:
            c.execute(text("TRUNCATE subscription.subscribers"))
            if rows:
                c.execute(text("INSERT INTO subscription.subscribers (customer_msisdn, plan_code) VALUES (:m, :p)"),
                          [{"m": m, "p": p} for m, p in rows])

    yield seed
    eng.dispose()


def subscribed(db, product):
    db.rollback()
    return {r[0] for r in db.execute(text(
        "SELECT customer_msisdn FROM campaign.customer_subscription_state WHERE product_code = :p AND is_subscribed"),
        {"p": product}).all()}


def test_generic_and_per_product_projection(db, source):
    source([("255799000001", "921465_P01"), ("255799000002", "921465_P02"), ("255799000003", "921465_P03"),
            ("255799000004", "921465_P02"), ("2557990", "921465_P02")])  # malformed MSISDN ignored
    for p in ("AFYACALL_SUBSCRIBER", "AFYACALL_IVR", "AFYACALL_SMS_TIPS", "AFYACALL_DOCTOR"):
        subs.sync_subscriptions(db, p)
    assert subscribed(db, "AFYACALL_SUBSCRIBER") == {"255799000001", "255799000002", "255799000003", "255799000004"}
    assert subscribed(db, "AFYACALL_IVR") == {"255799000001"}
    assert subscribed(db, "AFYACALL_SMS_TIPS") == {"255799000002", "255799000004"}
    assert subscribed(db, "AFYACALL_DOCTOR") == {"255799000003"}
    st = {r["product_code"]: r for r in subs.sync_status(db)}
    assert st["AFYACALL_IVR"]["last_success_at"] is not None and st["AFYACALL_IVR"]["subscribed_count"] == 1
    assert st["AFYACALL_DOCTOR"]["label"]  # shown in the campaign form's product dropdown


def test_unsubscribe_and_failure_keeps_previous_projection(db, source, monkeypatch):
    source([("255799000001", "921465_P02"), ("255799000002", "921465_P02")])
    subs.sync_subscriptions(db, "AFYACALL_SUBSCRIBER")
    before = db.execute(text("SELECT last_success_at FROM campaign.subscription_sync_status "
                             "WHERE product_code = 'AFYACALL_SUBSCRIBER'")).scalar()
    source([("255799000002", "921465_P02"), ("255799000003", "921465_P02")])

    real_execute = db.execute
    calls = {"n": 0}

    def failing_execute(stmt, *a, **k):
        calls["n"] += 1
        if "UPDATE campaign.customer_subscription_state" in str(stmt):  # dies after the upsert step
            raise RuntimeError("simulated failure mid-sync")
        return real_execute(stmt, *a, **k)

    monkeypatch.setattr(db, "execute", failing_execute)
    with pytest.raises(RuntimeError):
        subs.sync_subscriptions(db, "AFYACALL_SUBSCRIBER")
    monkeypatch.setattr(db, "execute", real_execute)
    # Atomic: the half-applied upsert of 255799000003 was rolled back; old projection intact.
    assert subscribed(db, "AFYACALL_SUBSCRIBER") == {"255799000001", "255799000002"}
    row = db.execute(text("SELECT last_success_at, last_error FROM campaign.subscription_sync_status "
                          "WHERE product_code = 'AFYACALL_SUBSCRIBER'")).one()
    assert row.last_success_at == before and "simulated failure" in row.last_error

    subs.sync_subscriptions(db, "AFYACALL_SUBSCRIBER")
    assert subscribed(db, "AFYACALL_SUBSCRIBER") == {"255799000002", "255799000003"}


def test_unknown_product_rejected(db):
    with pytest.raises(subs.UnknownProduct):
        subs.sync_subscriptions(db, "NOT_A_PRODUCT")
