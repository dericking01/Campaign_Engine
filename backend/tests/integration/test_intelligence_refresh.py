"""Campaign Intelligence projections: incremental source reads, lifecycle
stage and last-touch attribution with no double counting."""

import os

import pytest
from sqlalchemy import create_engine, text

from app.analytics import intelligence_refresh as ir
from app.core.db import engine

from .factory import make_base, make_campaign, make_run, msisdn

A, B, C = msisdn(1), msisdn(2), msisdn(3)
EAT_NOW = "(now() AT TIME ZONE 'Africa/Dar_es_Salaam')"


@pytest.fixture
def src():
    """Superuser connection: the source tables are read-only to the app."""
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


def _contact(db, rid, number, hours_ago):
    db.execute(text("""INSERT INTO campaign.contact_frequency (customer_msisdn, contacted_at, state, weight,
                           campaign_run_id, channel, source)
                       VALUES (:m, now() - make_interval(hours => :h), 'CONTACTED', 1, :r, 'SMS', 'ENGINE')"""),
               {"m": number, "h": hours_ago, "r": rid})


def test_refresh_projects_sources_and_attributes_once(db, src):
    base_id, _ = make_base(db, {"Z1": [A, B, C]})
    rid1 = make_run(db, make_campaign(db, base_id, {"Z1": 3}, name="c1"), day=0)
    rid2 = make_run(db, make_campaign(db, base_id, {"Z1": 3}, name="c2"), day=1)
    _contact(db, rid1, A, 48)
    _contact(db, rid2, A, 24)      # the later touch wins for A
    _contact(db, rid1, B, 24 * 20)  # outside the 7-day window: not attributed
    db.commit()
    src(f"""
        INSERT INTO subscription.opt_in_logs (msisdn, plan_code, status, created_at) VALUES
            (:a, 'AC_P01', 'SUCCESS', now() - interval '2 hours'),
            (:b, 'AC_P01', 'SUCCESS', now() - interval '2 hours'),
            (:c, 'AC_P01', 'FAILED', now() - interval '2 hours');
        INSERT INTO billing.icg_payments (msisdn, plan_code, amount, status, created_at) VALUES
            (:a, 'AC_P01', 150, 'SUCCESS', {EAT_NOW} - interval '1 hour'),
            (:a, 'AC_P01', 150, 'FAILED', {EAT_NOW} - interval '1 hour');
        INSERT INTO subscription.churn_logs (customer_msisdn, churn_type, plan_codes, status, created_at) VALUES
            (:b, 'SELF', ARRAY['AC_P01','AC_P02'], 'SUCCESS', {EAT_NOW} - interval '1 hour');
        INSERT INTO chat.incoming_sms_logs (msisdn, created_at) VALUES ('+' || :a, now() - interval '30 minutes');
        INSERT INTO customer.customers (msisdn, dnd_enabled) VALUES (:c, true), (:b, false);
    """, {"a": A, "b": B, "c": C})

    out = ir.refresh(engine)
    assert "failed" not in out.values(), out
    db.rollback()
    assert db.execute(text("SELECT count(*) FROM campaign.src_activations")).scalar() == 2
    assert db.execute(text("SELECT count(*) FROM campaign.src_charges")).scalar() == 1
    assert db.execute(text("SELECT count(*) FROM campaign.src_churn")).scalar() == 2  # one per plan code
    stages = dict(db.execute(text("SELECT customer_msisdn || ':' || plan_code, stage "
                                  "FROM campaign.customer_lifecycle_stage")).all())
    assert stages[f"{A}:AC_P01"] == "NEW" and stages[f"{B}:AC_P02"] == "FORMER"
    # Churn and external customer flags never become DND.
    assert db.execute(text("SELECT count(*) FROM campaign.dnd_records")).scalar() == 0

    rows = db.execute(text("SELECT outcome_type, customer_msisdn, campaign_run_id, amount_tzs "
                           "FROM campaign.attributed_outcomes ORDER BY 1")).all()
    by = {(r.outcome_type, r.customer_msisdn): r for r in rows}
    assert by[("ACTIVATION", A)].campaign_run_id == rid2
    assert by[("CHARGE", A)].campaign_run_id == rid2 and float(by[("CHARGE", A)].amount_tzs) == 150
    assert by[("ENGAGEMENT", A)].campaign_run_id == rid2
    assert not any(r.customer_msisdn == B for r in rows)  # last touch 20 days ago
    n = len(rows)

    # A second pass (and re-read late window) never duplicates or re-attributes.
    ir.refresh(engine)
    db.rollback()
    assert db.execute(text("SELECT count(*) FROM campaign.attributed_outcomes")).scalar() == n
    assert db.execute(text("SELECT count(*) FROM campaign.src_charges")).scalar() == 1
    wm = dict(db.execute(text("SELECT source, consecutive_failures FROM campaign.analytics_watermarks")).all())
    assert wm and not any(wm.values())


def test_churn_and_customer_flags_never_become_dnd(db, src):
    """Product churn, dnd_enabled and blacklists stay out of DND; the
    operator-managed DND list keeps working unchanged."""
    lid = db.execute(text("INSERT INTO campaign.dnd_lists (name, version, is_active, effective_from) "
                          "VALUES ('operator list', 1, true, now()) RETURNING id")).scalar()
    db.execute(text("INSERT INTO campaign.dnd_records (dnd_list_id, customer_msisdn, is_active) VALUES (:l, :a, true)"),
               {"l": lid, "a": A})
    db.commit()
    src(f"""
        INSERT INTO subscription.churn_logs (customer_msisdn, churn_type, plan_codes, status, created_at) VALUES
            (:b, 'SELF', ARRAY['AC_P01'], 'SUCCESS', {EAT_NOW} - interval '1 hour'),
            (:c, 'MNO', ARRAY['AC_P02'], 'SUCCESS', {EAT_NOW} - interval '1 hour');
        INSERT INTO customer.customers (msisdn, dnd_enabled) VALUES (:b, true);
        INSERT INTO customer.blacklists (msisdn, reason, active) VALUES (:c, 'test', true);
    """, {"b": B, "c": C})
    out = ir.refresh(engine)
    assert "failed" not in out.values(), out
    db.rollback()
    assert db.execute(text("SELECT count(*) FROM campaign.src_churn")).scalar() == 2
    rows = db.execute(text("SELECT customer_msisdn, is_active FROM campaign.dnd_records")).all()
    assert [(r.customer_msisdn, r.is_active) for r in rows] == [(A, True)]
    assert db.execute(text("SELECT count(*) FROM campaign.dnd_lists")).scalar() == 1
