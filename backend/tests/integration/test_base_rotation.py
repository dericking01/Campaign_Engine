"""Base rotation summary: rotations = completed cycles + progress through the
current one, and the cross-base contact check."""

from sqlalchemy import text

from app.rotation import engine as rotation
from app.services import base_rotation as br
from app.services import campaign_service as cs

from .factory import fresh_projection, make_base, make_campaign, make_run, msisdn


def _finish(db, rid):
    for (m,) in db.execute(text("SELECT customer_msisdn FROM campaign.audience_members WHERE campaign_run_id = :r"),
                           {"r": rid}).all():
        db.execute(text("INSERT INTO campaign.messages (campaign_run_id, customer_msisdn, channel, status) "
                        "VALUES (:r, :m, 'SMS', 'SENT')"), {"r": rid, "m": m})
    db.execute(text("UPDATE campaign.campaign_runs SET status = 'COMPLETED' WHERE id = :r"), {"r": rid})
    rotation.finalize_run(db, rid)
    db.commit()


def test_rotations_progress_and_overlap(db):
    fresh_projection(db)
    a, _ = make_base(db, {"Z1": [msisdn(i) for i in range(10)]}, name="a")
    b, _ = make_base(db, {"Z1": [msisdn(i) for i in range(5, 15)]}, name="b")  # 5 shared with a
    cid = make_campaign(db, a, {"Z1": 4}, cooldown_days=0, excluded=())

    s = {x["base_id"]: x for x in br.summary(db, use_cache=False)["bases"]}
    assert s[a]["status"] == "FRESH" and s[a]["rotations"] == 0

    for day in range(3):  # 12 selections over 10 eligible: one full rotation and 2 into the next
        rid = make_run(db, cid, day=day)
        cs.generate_audience(db, rid)
        _finish(db, rid)
    s = {x["base_id"]: x for x in br.summary(db, use_cache=False)["bases"]}
    assert s[a]["completed_rotations"] == 1
    assert 1.0 < s[a]["rotations"] < 2.0 and s[a]["status"] == "PARTIAL"
    assert s[a]["last_used_at"] is not None and s[a]["runs"] >= 1
    assert s[b]["status"] == "FRESH" and s[b]["suggested_next"] is True

    d = br.detail(db, b)
    assert d["members"] == 10 and d["contacted_any_base"] == 5 and d["contacted_via_other_bases"] == 5
    assert d["untouched"] == 5 and d["cooldown_category"] == "GENERAL"


def test_fully_used_rotation_counts_as_complete(db):
    fresh_projection(db)
    a, _ = make_base(db, {"Z1": [msisdn(i) for i in range(6)]}, name="a")
    cid = make_campaign(db, a, {"Z1": 6}, cooldown_days=0, excluded=())
    rid = make_run(db, cid)
    cs.generate_audience(db, rid)
    _finish(db, rid)
    s = {x["base_id"]: x for x in br.summary(db, use_cache=False)["bases"]}[a]
    assert s["completed_rotations"] == 1 and s["rotations"] == 1.0
    assert s["cycle_progress"] == 0 and s["status"] == "ROTATION_COMPLETE"
