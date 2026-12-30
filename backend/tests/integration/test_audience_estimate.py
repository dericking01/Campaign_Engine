"""Campaign-form audience estimate: a base's zones, and per-zone counts that
match what the audience job then selects, computed without writing."""

from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.deps import get_current_user
from app.main import app
from app.models.user import User
from app.services import audience_estimate as ae
from app.services import campaign_service as cs

from .factory import add_cooldown, add_dnd, add_subscribed, fresh_projection, make_base, make_campaign, make_run, msisdn


def _setup(db):
    fresh_projection(db)
    z1 = [msisdn(i) for i in range(10)]
    z2 = [msisdn(100 + i) for i in range(5)]
    base_id, _ = make_base(db, {"Z1": z1, "Z2": z2})
    add_dnd(db, [z1[0]])
    add_subscribed(db, [z1[1]])
    add_cooldown(db, [z1[2]])
    db.commit()
    return base_id, z1, z2


def test_base_zones_lists_only_the_base_zones(db):
    base_id, _, _ = _setup(db)
    out = ae.base_zones(db, base_id)
    assert {z["zone"]: z["members"] for z in out["zones"]} == {"Z1": 10, "Z2": 5}
    assert out["unzoned_members"] == 0


def test_estimate_matches_the_audience_job_and_writes_nothing(db):
    base_id, _, _ = _setup(db)
    est = ae.estimate(db, base_id=base_id, excluded_product_codes=["AFYACALL_SUBSCRIBER"], cooldown_category=None)
    by_zone = {z["zone"]: z for z in est["zones"]}
    assert by_zone["Z1"]["dnd"] == 1 and by_zone["Z1"]["already_subscribed"] == 1 and by_zone["Z1"]["cooldown"] == 1
    assert by_zone["Z1"]["available"] == 7 and by_zone["Z2"]["available"] == 5
    assert est["total_available"] == 12 and est["cached"] is False
    # Read-only: the job's rotation state is not created by an estimate.
    assert db.execute(text("SELECT count(*) FROM campaign.rotation_state WHERE base_id = :b"),
                      {"b": base_id}).scalar() == 0
    assert ae.estimate(db, base_id=base_id, excluded_product_codes=["AFYACALL_SUBSCRIBER"],
                       cooldown_category=None)["cached"] is True

    # Asking for more than is available: the job selects exactly the estimate.
    cid = make_campaign(db, base_id, {"Z1": 50, "Z2": 50})
    rid = make_run(db, cid)
    cs.generate_audience(db, rid)
    got = dict(db.execute(text("SELECT zone, count(*) FROM campaign.audience_members WHERE campaign_run_id = :r "
                               "GROUP BY zone"), {"r": rid}).all())
    assert got == {"Z1": 7, "Z2": 5}

    # Without the subscriber exclusion the subscribed customer counts as available.
    est2 = ae.estimate(db, base_id=base_id, excluded_product_codes=[], cooldown_category="OTHER")
    z1 = {z["zone"]: z for z in est2["zones"]}["Z1"]
    assert z1["already_subscribed"] == 0 and z1["cooldown"] == 0
    assert z1["rotation_consumed"] == 7 and z1["reusable_after_rotation"] == 0  # held by the run above


def test_estimate_and_zones_endpoints(db):
    base_id, _, _ = _setup(db)
    db.execute(text("""INSERT INTO campaign.users (email, password_hash, role) VALUES
                       ('estimate@itest.example', 'x', 'SUPER_ADMIN') ON CONFLICT (email) DO NOTHING"""))
    db.commit()
    user = db.query(User).filter(User.email == "estimate@itest.example").one()
    app.dependency_overrides[get_current_user] = lambda: user
    try:
        client = TestClient(app)
        r = client.get(f"/api/v1/bases/{base_id}/zones")
        assert r.status_code == 200 and len(r.json()["zones"]) == 2
        r = client.post("/api/v1/audience/estimate",
                        json={"base_id": base_id, "excluded_product_codes": ["AFYACALL_SUBSCRIBER"]})
        assert r.status_code == 200 and r.json()["total_available"] == 12
        assert client.post("/api/v1/audience/estimate", json={"base_id": 999999}).status_code == 404
        assert client.post("/api/v1/audience/estimate",
                           json={"base_id": base_id, "subscriber_policy": "NOPE"}).status_code == 400
    finally:
        app.dependency_overrides.clear()
