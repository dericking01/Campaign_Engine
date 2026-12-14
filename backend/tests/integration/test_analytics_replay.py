"""Analytics admin replay and the SQL-joined conversion metric."""

from fastapi.testclient import TestClient
from sqlalchemy import text

from app.analytics.conversion import compute_run_conversion, compute_subscription_conversion
from app.core.deps import get_current_user
from app.main import app
from app.models.user import User
from app.workers import analytics_worker

from .factory import add_subscribed, make_base, make_campaign, make_run, msisdn


def _audience(db, run_id, numbers, eligible=True):
    for m in numbers:
        db.execute(text("""INSERT INTO campaign.audience_members (campaign_run_id, customer_msisdn, zone, eligible)
                           VALUES (:r, :m, 'DAR', :e)"""), {"r": run_id, "m": m, "e": eligible})
    db.commit()


def test_run_conversion_matches_array_version(db):
    nums = [msisdn(i) for i in range(20)]
    base_id, _ = make_base(db, {"DAR": nums})
    rid = make_run(db, make_campaign(db, base_id, {"DAR": 20}), status="COMPLETED")
    _audience(db, rid, nums[:15])
    _audience(db, rid, nums[15:], eligible=False)  # ineligible members are not the audience
    add_subscribed(db, nums[:4] + nums[16:18])
    a = compute_run_conversion(db, rid, "AFYACALL_SUBSCRIBER")
    b = compute_subscription_conversion(db, nums[:15], "AFYACALL_SUBSCRIBER")
    assert a == b and a["subscribed_count"] == 4 and a["audience_size"] == 15


def test_recompute_queues_outbox_event_and_worker_handles_it(db, monkeypatch):
    base_id, _ = make_base(db, {"DAR": [msisdn(1)]})
    cid = make_campaign(db, base_id, {"DAR": 1})
    done, running = make_run(db, cid, status="COMPLETED"), make_run(db, cid, day=1, status="RUNNING")
    admin = db.execute(text("SELECT * FROM campaign.users WHERE role = 'SUPER_ADMIN' LIMIT 1")).first()
    user = db.get(User, admin.id) if admin else None
    if user is None:
        db.execute(text("""INSERT INTO campaign.users (email, password_hash, role) VALUES
                           ('replay@itest.example', 'x', 'SUPER_ADMIN')"""))
        db.commit()
        user = db.query(User).filter(User.email == "replay@itest.example").one()
    app.dependency_overrides[get_current_user] = lambda: user
    try:
        c = TestClient(app)
        assert c.post(f"/api/v1/analytics/runs/{running}/recompute").status_code == 409
        r = c.post(f"/api/v1/analytics/runs/{done}/recompute")
        assert r.status_code == 202, r.text
    finally:
        app.dependency_overrides.clear()
    ev = db.execute(text("""SELECT event_type, payload FROM campaign.events
                            WHERE kafka_topic = 'campaign.analytics.events' ORDER BY id DESC LIMIT 1""")).one()
    assert ev.event_type == "analytics.recompute_requested" and ev.payload["campaign_run_id"] == done

    seen = []
    monkeypatch.setattr(analytics_worker, "compute_and_store_rollup", lambda _db, rid: seen.append(rid))
    analytics_worker.handle_event({"event_type": ev.event_type, "payload": ev.payload})
    assert seen == [done]
