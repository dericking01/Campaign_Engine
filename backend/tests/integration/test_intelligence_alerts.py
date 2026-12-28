"""New alert conditions fire on real violations only."""

from datetime import datetime

from sqlalchemy import text

from app.services import alert_service as al
from app.services.campaign_hours import TZ

from .factory import make_base, make_campaign, make_run, msisdn


def _keys(db):
    db.rollback()
    return {k.split(":")[0]: k for k in al._conditions(db)}


def test_conditions_fire_and_clear(db):
    base_id, _ = make_base(db, {"Z1": [msisdn(1), msisdn(2)]})
    cid = make_campaign(db, base_id, {"Z1": 2})
    rid = make_run(db, cid)
    keys = _keys(db)
    for k in ("frequency_cap_violation", "scheduled_execution_missed", "variant_assignment_mismatch",
              "analytics_refresh_failing", "attribution_inconsistency"):
        assert k not in keys

    # 3 contacts in the window for one customer (bypassing the reservation): violation.
    db.execute(text("""INSERT INTO campaign.contact_frequency (customer_msisdn, contacted_at, state, weight,
                           campaign_run_id, channel, source)
                       SELECT :m, now() - make_interval(mins => g), 'CONTACTED', 1, :r, 'SMS', 'ENGINE'
                       FROM generate_series(1, 3) g"""), {"m": msisdn(1), "r": rid})
    sid = db.execute(text("""INSERT INTO campaign.schedules (campaign_id, schedule_type, weekdays, status)
                             VALUES (:c, 'RECURRING', '{1}', 'DISABLED') RETURNING id"""), {"c": cid}).scalar()
    db.execute(text("""INSERT INTO campaign.schedule_executions (schedule_id, campaign_id, planned_date, action, detail)
                       VALUES (:s, :c, :d, 'SKIPPED_MISSED', 'not prepared in time')"""),
               {"s": sid, "c": cid, "d": datetime.now(TZ).date()})
    db.execute(text("UPDATE campaign.campaign_runs SET started_at = now() WHERE id = :r"), {"r": rid})
    db.execute(text("""INSERT INTO campaign.audience_members (campaign_run_id, customer_msisdn, zone, eligible,
                           variant_key) VALUES (:r, :m, 'Z1', true, 'A')"""), {"r": rid, "m": msisdn(2)})
    db.execute(text("""INSERT INTO campaign.messages (campaign_run_id, customer_msisdn, channel, status, message_body,
                           variant_key) VALUES (:r, :m, 'SMS', 'CREATED', 'x', 'B')"""), {"r": rid, "m": msisdn(2)})
    db.execute(text("""INSERT INTO campaign.analytics_watermarks (source, consecutive_failures, last_error)
                       VALUES ('charges', 3, 'OperationalError: timeout')"""))
    db.execute(text("""INSERT INTO campaign.attributed_outcomes (outcome_type, source_id, customer_msisdn, event_at,
                           campaign_id, campaign_run_id, contacted_at, window_days, amount_tzs)
                       VALUES ('CHARGE', 99, :m, now(), :c, :r, now() - interval '1 hour', 7, 100)"""),
               {"m": msisdn(1), "c": cid, "r": rid})
    db.commit()
    keys = _keys(db)
    assert {"frequency_cap_violation", "scheduled_execution_missed", "variant_assignment_mismatch",
            "analytics_refresh_failing", "attribution_inconsistency"} <= set(keys)
    assert keys["frequency_cap_violation"] in al.SAFETY_KEYS

    db.execute(text("UPDATE campaign.contact_frequency SET state = 'RELEASED' WHERE customer_msisdn = :m "
                    "AND contacted_at < now() - interval '2 minutes'"), {"m": msisdn(1)})
    db.execute(text("UPDATE campaign.messages SET variant_key = 'A'"))
    db.execute(text("UPDATE campaign.analytics_watermarks SET consecutive_failures = 0"))
    db.execute(text("INSERT INTO campaign.src_charges (source_id, customer_msisdn, plan_code, amount_tzs, charged_at) "
                    "VALUES (99, :m, 'AC_P01', 100, now())"), {"m": msisdn(1)})
    db.commit()
    keys = _keys(db)
    assert not {"frequency_cap_violation", "variant_assignment_mismatch", "analytics_refresh_failing",
                "attribution_inconsistency"} & set(keys)
