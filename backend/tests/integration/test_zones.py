"""Zone configuration API: validation, seed from base, active-run
protection, and inactive zones skipped (recorded) by generation."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.deps import get_current_user
from app.main import app
from app.models.user import User
from app.services.campaign_service import generate_audience

from .factory import fresh_projection, make_base, make_campaign, make_run, msisdn


@pytest.fixture
def admin(db):
    db.execute(text("""INSERT INTO campaign.users (email, password_hash, role) VALUES
                       ('zones@itest.example', 'x', 'SUPER_ADMIN') ON CONFLICT (email) DO NOTHING"""))
    db.commit()
    user = db.query(User).filter(User.email == "zones@itest.example").one()
    app.dependency_overrides[get_current_user] = lambda: user
    yield TestClient(app)
    app.dependency_overrides.clear()
    with db.bind.begin() as c:
        c.execute(text("UPDATE campaign.zone_configs SET is_active = true, parent_zone_id = NULL"))
        c.execute(text("DELETE FROM campaign.zone_configs WHERE code LIKE 'ZT%' AND code NOT IN "
                       "(SELECT zone_code FROM campaign.campaign_zone_allocations)"))


def test_create_validates_and_rejects_duplicates(admin):
    assert admin.post("/api/v1/system/zones", json={"code": "zt north", "label": "ZT North"}).status_code == 201
    assert admin.post("/api/v1/system/zones", json={"code": "ZT_NORTH", "label": "x"}).status_code == 409
    assert admin.post("/api/v1/system/zones", json={"code": "!", "label": "x"}).status_code == 400
    assert admin.post("/api/v1/system/zones", json={"code": "ZTX", "label": ""}).status_code == 400


def test_parent_cycles_refused(admin):
    a = admin.post("/api/v1/system/zones", json={"code": "ZTA", "label": "A"}).json()
    b = admin.post("/api/v1/system/zones", json={"code": "ZTB", "label": "B", "parent_zone_id": a["id"]}).json()
    assert admin.patch(f"/api/v1/system/zones/{a['id']}", json={"parent_zone_id": b["id"]}).status_code == 400
    assert admin.patch(f"/api/v1/system/zones/{a['id']}", json={"parent_zone_id": a["id"]}).status_code == 400


def test_seed_from_base_creates_only_missing_verbatim_codes(admin, db):
    base_id, _ = make_base(db, {"ZTLAKE": [msisdn(1)], "ZTCOAST": [msisdn(2)], "Zt mixed": [msisdn(3)]})
    db.execute(text("INSERT INTO campaign.zone_configs (code, label, is_active) VALUES ('ZTLAKE', 'Lake', false)"))
    db.commit()
    cand = admin.get(f"/api/v1/system/zones/base-candidates/{base_id}").json()
    assert {z["territory"]: z["configured"] for z in cand["zones"]} == {
        "ZTLAKE": True, "ZTCOAST": False, "Zt mixed": False}
    r = admin.post("/api/v1/system/zones/seed-from-base", json={"base_id": base_id}).json()
    assert r["created"] == ["ZTCOAST"] and [s["territory"] for s in r["skipped"]] == ["Zt mixed"]
    # existing inactive zone left inactive
    assert db.execute(text("SELECT is_active FROM campaign.zone_configs WHERE code='ZTLAKE'")).scalar() is False


def test_cannot_deactivate_zone_of_unfinished_run(admin, db):
    base_id, _ = make_base(db, {"ZTRUN": [msisdn(i) for i in range(3)]})
    cid = make_campaign(db, base_id, {"ZTRUN": 2})
    rid = make_run(db, cid, status="RUNNING")
    zid = db.execute(text("SELECT id FROM campaign.zone_configs WHERE code='ZTRUN'")).scalar()
    r = admin.patch(f"/api/v1/system/zones/{zid}", json={"is_active": False})
    assert r.status_code == 409 and str(rid) in r.json()["detail"]
    db.execute(text("UPDATE campaign.campaign_runs SET status='COMPLETED' WHERE id=:i"), {"i": rid})
    db.commit()
    assert admin.patch(f"/api/v1/system/zones/{zid}", json={"is_active": False}).json()["is_active"] is False
    actions = [a for (a,) in db.execute(text("SELECT action FROM campaign.audit_logs"))]
    assert "zone_config.update" in actions


def test_inactive_zone_skipped_and_recorded_at_generation(db):
    fresh_projection(db)
    base_id, _ = make_base(db, {"ZTON": [msisdn(i) for i in range(5)], "ZTOFF": [msisdn(10 + i) for i in range(5)]})
    cid = make_campaign(db, base_id, {"ZTON": 3, "ZTOFF": 3})
    db.execute(text("UPDATE campaign.zone_configs SET is_active = false WHERE code = 'ZTOFF'"))
    db.commit()
    rid = make_run(db, cid)
    generate_audience(db, rid)
    zones = db.execute(text("SELECT exclusion_breakdown->'zones' FROM campaign.audience_snapshots "
                            "WHERE campaign_run_id=:i"), {"i": rid}).scalar()
    assert zones["ZTOFF"]["skipped"] == "ZONE_INACTIVE" and zones["ZTOFF"]["selected"] == 0
    assert zones["ZTON"]["selected"] == 3
    with db.bind.begin() as c:
        c.execute(text("DELETE FROM campaign.zone_configs WHERE code LIKE 'ZT%' AND code NOT IN "
                       "(SELECT zone_code FROM campaign.campaign_zone_allocations)"))
