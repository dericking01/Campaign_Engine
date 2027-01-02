"""Run preparation progress: every step is recorded in order while a run is
built and queued, and the API view reports it."""

from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.deps import get_current_user
from app.main import app
from app.models.user import User
from app.redis.client import get_redis
from app.services import campaign_service as cs
from app.services import dispatch_service as ds
from app.services import run_progress as rp

from .factory import fresh_projection, make_base, make_campaign, make_run, msisdn


def test_steps_are_recorded_in_order_and_reported(db, published):
    base_id, _ = make_base(db, {"Z1": [msisdn(i) for i in range(1, 6)]})
    cid = make_campaign(db, base_id, {"Z1": 5}, cooldown_days=0)
    fresh_projection(db)
    rid = make_run(db, cid)
    get_redis().delete(rp.KEY.format(rid))

    cs.generate_audience(db, rid)
    mid = rp.read(db, rid)
    db.rollback()
    assert mid["status"] == "READY" and mid["active_step"] == "waiting_start"
    assert [s["state"] for s in mid["steps"][:4]] == ["done"] * 4
    assert mid["audience"] == 5

    db.execute(text("UPDATE campaign.campaign_runs SET status = 'SCHEDULED' WHERE id = :r"), {"r": rid})
    db.commit()
    ds.queue_run_messages(db, rid)
    out = rp.read(db, rid)
    db.rollback()
    states = {s["key"]: s["state"] for s in out["steps"]}
    assert all(states[k] == "done" for k in ("materialize", "eligibility", "subscriptions"))
    assert states["sending"] == "active" and out["messages"] == 5
    sending = next(s for s in out["steps"] if s["key"] == "sending")
    assert sending["detail"]["queued"] == 5 and sending["detail"]["init_seconds"] >= 0
    assert out["dispatch"]["remaining"] == 5


def test_progress_is_inferred_without_recorded_steps_and_endpoint_answers(db):
    base_id, _ = make_base(db, {"Z1": [msisdn(9)]})
    cid = make_campaign(db, base_id, {"Z1": 1}, cooldown_days=0)
    rid = make_run(db, cid, status="READY")
    get_redis().delete(rp.KEY.format(rid))
    db.execute(text("""INSERT INTO campaign.users (email, password_hash, role) VALUES
                       ('progress@itest.example', 'x', 'SUPER_ADMIN') ON CONFLICT (email) DO NOTHING"""))
    db.commit()
    user = db.query(User).filter(User.email == "progress@itest.example").one()
    app.dependency_overrides[get_current_user] = lambda: user
    try:
        client = TestClient(app)
        r = client.get(f"/api/v1/campaign-runs/{rid}/progress")
        assert r.status_code == 200
        body = r.json()
        assert body["recorded"] is False and body["active_step"] == "waiting_start"
        assert [s["state"] for s in body["steps"][:4]] == ["done"] * 4
        assert client.get("/api/v1/campaign-runs/999999999/progress").status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_redis_failure_never_breaks_a_run(monkeypatch):
    def boom():
        raise ConnectionError("redis down")

    monkeypatch.setattr(rp, "get_redis", boom)
    rp.step(1, "breakdown")  # must not raise
    rp.update(1, "publish", published=1)
    rp.end(1, "publish")
