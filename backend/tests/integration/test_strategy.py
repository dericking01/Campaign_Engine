"""Campaign types against real Postgres: template version integrity, smart
rules with fallback, stable A/B with holdout, series steps, subscriber
targeting policy, lifecycle segments and approval invalidation."""

import pytest
from sqlalchemy import text

from app.models.campaigns import Campaign
from app.services import campaign_service as cs
from app.services import dispatch_service as ds
from app.services import eligibility_service as elig
from app.services import strategy_service as ss
from app.services import template_service as ts

from .factory import add_subscribed, approve, fresh_projection, make_base, make_campaign, make_run, msisdn


def _template(db, body, variables=None, channel="SMS", approve_it=True):
    tid = ts.create_template(db, {"name": f"t-{body[:12]}", "channel": channel, "body": body,
                                  "variables": variables or {}}, None)
    if approve_it:
        ts.approve_template(db, tid, None)
    db.commit()
    return tid


def _campaign(db, members, *, ctype, variants, quotas=None, ab=None, series=None, **kw):
    base_id, _ = make_base(db, members)
    cid = make_campaign(db, base_id, quotas or {z: len(m) for z, m in members.items()}, cooldown_days=0,
                        approved=False, **kw)
    db.execute(text("UPDATE campaign.campaigns SET campaign_type = :t, ab_config = CAST(:ab AS jsonb), "
                    "series_config = CAST(:se AS jsonb) WHERE id = :c"),
               {"t": ctype, "c": cid, "ab": __import__("json").dumps(ab) if ab else None,
                "se": __import__("json").dumps(series) if series else None})
    db.commit()
    c = db.get(Campaign, cid)
    db.refresh(c)
    ss.save_variants(db, c, variants)
    db.commit()
    approve(db, cid)
    fresh_projection(db)
    return cid


def _run(db, cid, day=0):
    rid = make_run(db, cid, day=day)
    cs.generate_audience(db, rid)
    ds.queue_run_messages(db, rid)
    db.rollback()
    return rid


def _msgs(db, rid):
    return {r.customer_msisdn: r for r in db.execute(text(
        "SELECT customer_msisdn, variant_key, template_version_id, message_body, status FROM campaign.messages "
        "WHERE campaign_run_id = :r"), {"r": rid}).all()}


def test_template_versions_are_immutable_and_edits_never_rewrite_history(db, published):
    tid = _template(db, "Habari {{zone}}, karibu AfyaCall", {"zone": "mteja"})
    v1 = ts.get_template(db, tid)["current_version"]["id"]
    cid = _campaign(db, {"Z1": [msisdn(1)]}, ctype="GENERAL",
                    variants=[{"key": "A", "channel": "SMS", "template_id": tid}])
    rid = _run(db, cid)
    assert _msgs(db, rid)[msisdn(1)].message_body == "Habari Z1, karibu AfyaCall"

    assert ts.update_template(db, tid, {"body": "Ujumbe mpya {{zone}}", "variables": {"zone": "mteja"}}, None)
    db.commit()
    t = ts.get_template(db, tid)
    assert t["status"] == "DRAFT" and t["current_version"]["id"] != v1
    # The historical message and the bound variant keep the approved v1 text.
    m = _msgs(db, rid)[msisdn(1)]
    assert m.template_version_id == v1 and m.message_body == "Habari Z1, karibu AfyaCall"
    assert ss.list_variants(db, cid)[0]["template_version_id"] == v1
    with pytest.raises(Exception, match="immutable"):
        db.execute(text("UPDATE campaign.message_template_versions SET body = 'x' WHERE id = :v"), {"v": v1})
    db.rollback()
    # Unapproved versions cannot be bound to a campaign.
    with pytest.raises(ss.StrategyError, match="not approved"):
        ss.save_variants(db, db.get(Campaign, cid), [{"key": "A", "channel": "SMS", "template_id": tid}])


def test_variant_change_invalidates_approval(db, published):
    a = _template(db, "Ujumbe A")
    b = _template(db, "Ujumbe B")
    cid = _campaign(db, {"Z1": [msisdn(1)]}, ctype="GENERAL", variants=[{"key": "A", "channel": "SMS",
                                                                          "template_id": a}])
    c = db.get(Campaign, cid)
    assert cs.approval_state(db, c)["approved"]
    ss.save_variants(db, c, [{"key": "A", "channel": "SMS", "template_id": b}])
    db.commit()
    st = cs.approval_state(db, c)
    assert not st["approved"] and st["changed_since_approval"]
    with pytest.raises(cs.CampaignNotRunnable):
        cs.assert_runnable(db, c)


def test_smart_rules_follow_priority_with_fallback(db, published):
    z1 = [msisdn(i) for i in range(1, 4)]
    z2 = [msisdn(i) for i in range(10, 13)]
    lake = _template(db, "Lake {{zone}}", {"zone": "x"})
    sub = _template(db, "Former subscriber")
    fb = _template(db, "Kwa wote")
    add_subscribed(db, [z1[0]], subscribed=False)  # FORMER (projection row, not subscribed)
    db.commit()
    rules = [
        {"key": "FORMER", "channel": "SMS", "template_id": sub, "priority": 1,
         "rule": {"all": [{"attribute": "subscription_status", "op": "eq", "value": "FORMER"}]}},
        {"key": "LAKE", "channel": "SMS", "template_id": lake, "priority": 2,
         "rule": {"all": [{"attribute": "zone", "op": "eq", "value": "Z1"}]}},
        {"key": "FB", "channel": "SMS", "template_id": fb, "is_fallback": True},
    ]
    cid = _campaign(db, {"Z1": z1, "Z2": z2}, ctype="SMART", variants=rules)
    pv = ss.preview(db, db.get(Campaign, cid))
    db.rollback()
    assert {b["key"]: b["count"] for b in pv["by_variant"]} == {"FORMER": 1, "LAKE": 2, "FB": 3}
    assert pv["conflicts"] and pv["conflicts"][0]["keys"] == ["FORMER", "LAKE"]
    m = _msgs(db, _run(db, cid))
    assert m[z1[0]].variant_key == "FORMER"
    assert {m[x].variant_key for x in z1[1:]} == {"LAKE"} and m[z1[1]].message_body == "Lake Z1"
    assert {m[x].variant_key for x in z2} == {"FB"}


def test_smart_rules_reject_unavailable_attributes(db):
    fb = _template(db, "Kwa wote")
    base_id, _ = make_base(db, {"Z1": [msisdn(1)]})
    cid = make_campaign(db, base_id, {"Z1": 1}, approved=False)
    db.execute(text("UPDATE campaign.campaigns SET campaign_type = 'SMART' WHERE id = :c"), {"c": cid})
    db.commit()
    c = db.get(Campaign, cid)
    db.refresh(c)
    with pytest.raises(ss.StrategyError, match="unavailable"):
        ss.save_variants(db, c, [
            {"key": "W", "channel": "SMS", "template_id": fb, "priority": 1,
             "rule": {"all": [{"attribute": "gender", "op": "eq", "value": "F"}]}},
            {"key": "FB", "channel": "SMS", "template_id": fb, "is_fallback": True}])


def test_ab_assignment_is_stable_with_holdout(db, published):
    members = [msisdn(i) for i in range(400)]
    a, b = _template(db, "Toleo A"), _template(db, "Toleo B")
    cid = _campaign(db, {"Z1": members}, ctype="AB", ab={"holdout_pct": 10},
                    variants=[{"key": "A", "channel": "SMS", "template_id": a, "weight": 50},
                              {"key": "B", "channel": "SMS", "template_id": b, "weight": 50}])
    rid = _run(db, cid)
    assigned = dict(db.execute(text("SELECT customer_msisdn, variant_key FROM campaign.audience_members "
                                    "WHERE campaign_run_id = :r"), {"r": rid}).all())
    counts = {k: list(assigned.values()).count(k) for k in ("A", "B", "HOLDOUT")}
    assert sum(counts.values()) == 400
    assert 15 <= counts["HOLDOUT"] <= 70 and 130 <= counts["A"] <= 230 and 130 <= counts["B"] <= 230
    msgs = _msgs(db, rid)
    assert all(msgs[m].variant_key == assigned[m] for m in msgs)
    assert not any(assigned[m] == "HOLDOUT" for m in msgs)  # holdout is never contacted
    # Re-evaluating the assignment yields the same arm for every customer.
    again = ss.assign_run_variants(db, db.get(Campaign, cid), rid, series_step=None)
    db.rollback()
    assert again == {k: v for k, v in counts.items() if v}
    # The experiment report compares arms with the holdout, never on too little data.
    from app.services import intelligence_service as svc

    exp = svc.experiment(db, cid)
    db.rollback()
    assert {v["key"]: v["contacted"] for v in exp["variants"]} == {k: v for k, v in counts.items() if v}
    assert exp["conclusion"] == "INSUFFICIENT_DATA" and next(v for v in exp["variants"] if v["is_control"])["key"] \
        == "HOLDOUT"


def test_series_steps_advance_per_run_and_stop_when_exhausted(db, published):
    s1, s2 = _template(db, "Hatua 1"), _template(db, "Hatua 2")
    cid = _campaign(db, {"Z1": [msisdn(1), msisdn(2)]}, ctype="SERIES", series={"step_gap_days": 1},
                    variants=[{"key": "S1", "channel": "SMS", "template_id": s1, "series_step": 1},
                              {"key": "S2", "channel": "SMS", "template_id": s2, "series_step": 2}])
    bodies = []
    for day in range(3):
        rid = _run(db, cid, day=day)
        bodies.append({m.message_body for m in _msgs(db, rid).values()})
        db.execute(text("UPDATE campaign.campaign_runs SET status = 'COMPLETED' WHERE id = :r"), {"r": rid})
        db.execute(text("UPDATE campaign.rotation_members SET state = 'RELEASED'"))
        db.commit()
    assert bodies == [{"Hatua 1"}, {"Hatua 2"}, set()]


def test_target_policy_only_reaches_current_subscribers(db, published):
    subs = [msisdn(1), msisdn(2)]
    others = [msisdn(3), msisdn(4)]
    add_subscribed(db, subs)
    db.commit()
    t = _template(db, "Kwa wanachama")
    base_id, _ = make_base(db, {"Z1": subs + others})
    cid = make_campaign(db, base_id, {"Z1": 4}, cooldown_days=0, approved=False)
    db.execute(text("UPDATE campaign.campaigns SET subscriber_policy = 'TARGET_ACTIVE_SUBSCRIBERS', "
                    "intent = 'RETENTION' WHERE id = :c"), {"c": cid})
    db.commit()
    c = db.get(Campaign, cid)
    db.refresh(c)
    ss.save_variants(db, c, [{"key": "A", "channel": "SMS", "template_id": t}])
    db.commit()
    approve(db, cid)
    fresh_projection(db)
    rid = make_run(db, cid)
    cs.generate_audience(db, rid)
    snap = db.execute(text("SELECT exclusion_breakdown FROM campaign.audience_snapshots WHERE campaign_run_id = :r"),
                      {"r": rid}).scalar()
    assert snap["totals"]["not_subscribed"] == 2 and snap["totals"]["already_subscribed"] == 0
    # One subscriber unsubscribes before the run starts: never contacted.
    add_subscribed(db, [subs[1]], subscribed=False)
    db.commit()
    ds.queue_run_messages(db, rid)
    db.rollback()
    m = _msgs(db, rid)
    assert set(m) == set(subs)
    assert m[subs[0]].status == "QUEUED"
    assert db.execute(text("SELECT suppression_reason FROM campaign.messages WHERE customer_msisdn = :m"),
                      {"m": subs[1]}).scalar() == elig.REASON_NOT_SUBSCRIBED


def test_lifecycle_segment_selects_only_matching_customers(db, published):
    members = [msisdn(i) for i in range(1, 5)]
    add_subscribed(db, members)
    db.execute(text("""INSERT INTO campaign.customer_lifecycle
                           (customer_msisdn, plan_code, first_activated_at, last_activated_at, last_charge_at)
                       VALUES (:a, 'AC_P01', now() - interval '200 days', now() - interval '200 days', now()),
                              (:b, 'AC_P01', now() - interval '200 days', now() - interval '200 days',
                               now() - interval '90 days')"""), {"a": members[0], "b": members[1]})
    db.commit()
    stages = dict(db.execute(text("SELECT customer_msisdn, stage FROM campaign.customer_lifecycle_stage")).all())
    assert stages[members[0]] != stages[members[1]]
    t = _template(db, "Karibu tena")
    base_id, _ = make_base(db, {"Z1": members})
    cid = make_campaign(db, base_id, {"Z1": 4}, cooldown_days=0, approved=False)
    db.execute(text("UPDATE campaign.campaigns SET campaign_type = 'LIFECYCLE', intent = 'RETENTION', "
                    "subscriber_policy = 'TARGET_ACTIVE_SUBSCRIBERS', lifecycle_segment = :s WHERE id = :c"),
               {"c": cid, "s": stages[members[0]]})
    db.commit()
    c = db.get(Campaign, cid)
    db.refresh(c)
    ss.save_variants(db, c, [{"key": "A", "channel": "SMS", "template_id": t}])
    db.commit()
    approve(db, cid)
    fresh_projection(db)
    rid = _run(db, cid)
    assert set(_msgs(db, rid)) == {members[0]}


def test_general_campaign_switches_between_template_and_text(db, published):
    """The campaign form saves a chosen template as variant A, one row per
    channel; switching back to free text clears it so the text is sent."""
    tid = _template(db, "Habari {{zone}}, karibu AfyaCall", {"zone": "mteja"})
    cid = _campaign(db, {"Z1": [msisdn(2)]}, ctype="GENERAL",
                    variants=[{"key": "A", "channel": "SMS", "template_id": tid, "priority": 100, "weight": 100}])
    assert [v["template_id"] for v in ss.list_variants(db, cid)] == [tid]
    ss.save_variants(db, db.get(Campaign, cid), [])
    db.commit()
    assert ss.list_variants(db, cid) == []


def test_detail_reports_template_content_not_missing(db):
    """A campaign whose content comes from an approved template is not
    reported as missing content (regression: 'IVR: message content is required')."""
    from fastapi.testclient import TestClient

    from app.core.deps import get_current_user
    from app.main import app
    from app.models.user import User
    from .factory import make_base, make_campaign, msisdn

    base_id, _ = make_base(db, {"Z1": [msisdn(1)]})
    cid = make_campaign(db, base_id, {"Z1": 1}, channels=("IVR",))
    db.execute(text("UPDATE campaign.campaigns SET message_template = NULL WHERE id = :c"), {"c": cid})
    tid = db.execute(text("INSERT INTO campaign.message_templates (name, channel, status) "
                          "VALUES ('ivr t', 'IVR', 'APPROVED') RETURNING id")).scalar()
    vid = db.execute(text("INSERT INTO campaign.message_template_versions (template_id, version, body, encoding, "
                          "characters, segments, approved_at) VALUES (:t, 1, 'Habari IVR', 'GSM-7', 10, 1, now()) "
                          "RETURNING id"), {"t": tid}).scalar()
    db.execute(text("INSERT INTO campaign.campaign_variants (campaign_id, variant_key, channel, template_version_id, "
                    "body, priority, weight) VALUES (:c, 'A', 'IVR', :v, 'Habari IVR', 100, 100)"), {"c": cid, "v": vid})
    db.execute(text("INSERT INTO campaign.users (email, password_hash, role) VALUES ('tpl@itest.example', 'x', "
                    "'SUPER_ADMIN') ON CONFLICT (email) DO NOTHING"))
    db.commit()
    user = db.query(User).filter(User.email == "tpl@itest.example").one()
    app.dependency_overrides[get_current_user] = lambda: user
    try:
        d = TestClient(app).get(f"/api/v1/campaigns/{cid}/detail").json()
    finally:
        app.dependency_overrides.clear()
    assert d["content_errors"] == [] and d["content_source"] == "TEMPLATE"
    assert d["effective_messages"] == {"IVR": "Habari IVR"}
