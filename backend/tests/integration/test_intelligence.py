"""Campaign Intelligence read model reconciles with the raw data: contacted
and acceptance from messages, attributed outcomes counted once, A/B
experiment refuses conclusions on small samples, CSV export is gated."""

import os
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from app.analytics import intelligence_refresh as ir
from app.core.db import engine
from app.services import dispatch_service as ds
from app.services import intelligence_service as svc

from .test_dispatch_lifecycle import AMBIG, PERM, SENT, outcome, started_run


def F(**kw):  # factory runs are dated 2027-01-01; outcomes happen today
    return svc.Filters(from_=date.today() - timedelta(days=3), to=date(2027, 1, 31), **kw)


@pytest.fixture
def src():
    eng = create_engine(f"postgresql+psycopg2://postgres:{os.environ['ITEST_PG_SUPERUSER_PASSWORD']}"
                        f"@{os.environ['POSTGRES_HOST']}:5432/itest")
    with eng.begin() as c:
        c.execute(text("TRUNCATE subscription.opt_in_logs, subscription.churn_logs, billing.icg_payments, "
                       "chat.incoming_sms_logs, subscription.subscription_usages, customer.customers, "
                       "customer.blacklists RESTART IDENTITY"))

    def run(sql, params=None):
        with eng.begin() as c:
            c.execute(text(sql), params or {})
    yield run
    eng.dispose()


def _send(db, rid, results):
    mids = [r[0] for r in db.execute(text("SELECT id FROM campaign.messages WHERE campaign_run_id = :r "
                                          "AND status = 'QUEUED' ORDER BY id"), {"r": rid})]
    for mid, res in zip(mids, results):
        claim = ds.claim_message(db, message_id=mid, campaign_run_id=rid, worker_id="w")
        outcome(db, claim, res, rid)
    db.commit()


def test_metrics_reconcile_with_messages_and_sources(db, published, src):
    rid = started_run(db, published, n=6)
    _send(db, rid, [SENT, SENT, SENT, SENT, PERM, AMBIG])
    sent = [r[0] for r in db.execute(text("SELECT customer_msisdn FROM campaign.messages WHERE campaign_run_id = :r "
                                          "AND status = 'SENT' ORDER BY id"), {"r": rid})]
    src("""INSERT INTO subscription.opt_in_logs (msisdn, plan_code, status, created_at)
           VALUES (:a, 'AC_P01', 'SUCCESS', now()), (:a, 'AC_P01', 'SUCCESS', now()), (:b, 'AC_P01', 'FAILED', now());
           INSERT INTO billing.icg_payments (msisdn, plan_code, amount, status, created_at)
           VALUES (:a, 'AC_P01', 150, 'SUCCESS', now() AT TIME ZONE 'Africa/Dar_es_Salaam'),
                  (:b, 'AC_P01', 300, 'SUCCESS', now() AT TIME ZONE 'Africa/Dar_es_Salaam');""",
        {"a": sent[0], "b": sent[1]})
    assert "failed" not in ir.refresh(engine).values()
    ir.refresh(engine)  # idempotent
    db.rollback()

    m = {x["key"]: x for x in svc.overview(db, F())["metrics"]}
    assert m["contacted"]["value"] == 4 and m["messages_sent"]["value"] == 4
    assert m["accepted_rate"]["value"] == pytest.approx(4 / 6) and m["accepted_rate"]["denominator"] == 6
    assert m["activations"]["value"] == 2  # two activation events for one customer, each once
    assert m["payers"]["value"] == 2 and m["revenue_tzs"]["value"] == 450
    assert m["conversion_rate"]["value"] == pytest.approx(2 / 4)
    assert not m["delivered_rate"]["available"] and not m["sms_cost"]["available"]
    assert m["all_activations"]["value"] == 2

    rows = svc.campaigns(db, F())["rows"]
    assert len(rows) == 1 and rows[0]["contacted"] == 4 and rows[0]["failed"] == 1 and rows[0]["ambiguous"] == 1
    detail = svc.campaign_detail(db, rows[0]["campaign_id"], F())
    assert detail["runs"][0]["contacted"] == 4 and detail["by_zone"][0]["contacted"] == 4
    by = svc.messages(db, F(), "zone")["rows"]
    assert by[0]["key"] == "Z1" and by[0]["contacted"] == 4 and by[0]["low_sample"]
    # Zone filter that matches nothing yields zeros, not the unfiltered totals.
    mz = {x["key"]: x for x in svc.overview(db, F(zone="NOPE"))["metrics"]}
    assert mz["contacted"]["value"] == 0 and mz["activations"]["value"] == 0


def test_experiment_statistics():
    lo, hi = svc.wilson(10, 100)
    assert 0.05 < lo < 0.1 < hi < 0.18
    assert svc.two_prop_p(50, 1000, 50, 1000) == pytest.approx(1.0)
    assert svc.two_prop_p(100, 1000, 50, 1000) < 0.001


def test_csv_export_requires_permission(db):
    from app.core.deps import get_current_user
    from app.main import app
    from app.models.user import User

    db.execute(text("INSERT INTO campaign.users (email, password_hash, role) VALUES ('viewer@itest.example', 'x', "
                    "'SUPER_ADMIN') ON CONFLICT (email) DO NOTHING"))
    db.commit()
    user = db.query(User).filter(User.email == "viewer@itest.example").one()
    app.dependency_overrides[get_current_user] = lambda: user
    try:
        c = TestClient(app)
        r = c.get("/api/v1/intelligence/campaigns?format=csv")
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
        assert c.get("/api/v1/intelligence/overview").json()["meta"]["attribution_model"] == "last_confirmed_touch"
        user.role = "VIEWER_NO_EXPORT"
        assert c.get("/api/v1/intelligence/campaigns?format=csv").status_code == 403
    finally:
        app.dependency_overrides.clear()
