"""Campaign Intelligence: campaign-owned projections of verified AfyaCall
outcome sources, deterministic attribution, run metrics. Additive,
campaign schema only. External schemas are only ever READ by the refresh
job (bounded, id/partition cursors) - never altered.

Sources (verified 2026-12-28, see docs/architecture.md "Campaign Intelligence"):
- activations  subscription.opt_in_logs (status SUCCESS), cursor id
- churn        subscription.churn_logs (status SUCCESS, unnest plan_codes), cursor id
- charges      billing.icg_payments (status SUCCESS; amount = whole TZS), per day partition + id
- engagement   chat.incoming_sms_logs (+255 normalised), cursor id; subscription.subscription_usages
- consent      customer.customers.dnd_enabled / customer.blacklists -> a system DND list

Attribution (last confirmed touch): an outcome event is attributed to the
customer's most recent gateway-ACCEPTED campaign contact (frequency ledger
state CONTACTED; ambiguous contacts only once reconciled) within the
attribution window BEFORE the event. One event -> at most one contact
(primary key on the event), so overlapping campaigns never double count.
This is observed post-contact activity, not causal impact (only A/B
holdouts support causal comparison).

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-29
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0018"
down_revision: Union[str, None] = "0017"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

S = "campaign"


def upgrade() -> None:
    op.execute(f"""
        CREATE TABLE IF NOT EXISTS {S}.analytics_watermarks (
            source TEXT PRIMARY KEY,
            last_id BIGINT NOT NULL DEFAULT 0,
            last_day DATE,
            last_success_at TIMESTAMPTZ,
            last_attempt_at TIMESTAMPTZ,
            last_error TEXT,
            consecutive_failures INT NOT NULL DEFAULT 0,
            rows_total BIGINT NOT NULL DEFAULT 0,
            coverage_from TIMESTAMPTZ
        )
    """)
    op.execute(f"""
        CREATE TABLE IF NOT EXISTS {S}.src_activations (
            source_id BIGINT PRIMARY KEY,
            customer_msisdn VARCHAR(12) NOT NULL,
            plan_code TEXT NOT NULL,
            activated_at TIMESTAMPTZ NOT NULL
        )
    """)
    op.execute(f"CREATE INDEX IF NOT EXISTS ix_src_activations_at ON {S}.src_activations (activated_at)")
    op.execute(f"""
        CREATE TABLE IF NOT EXISTS {S}.src_churn (
            source_id BIGINT NOT NULL,
            plan_code TEXT NOT NULL,
            customer_msisdn VARCHAR(12) NOT NULL,
            churn_type TEXT,
            channel TEXT,
            churned_at TIMESTAMPTZ NOT NULL,
            PRIMARY KEY (source_id, plan_code)
        )
    """)
    op.execute(f"CREATE INDEX IF NOT EXISTS ix_src_churn_at ON {S}.src_churn (churned_at)")
    op.execute(f"""
        CREATE TABLE IF NOT EXISTS {S}.src_charges (
            source_id BIGINT PRIMARY KEY,
            customer_msisdn VARCHAR(12) NOT NULL,
            plan_code TEXT,
            amount_tzs NUMERIC(14,2) NOT NULL,
            is_fallback BOOLEAN NOT NULL DEFAULT false,
            payment_channel TEXT,
            charged_at TIMESTAMPTZ NOT NULL
        )
    """)
    op.execute(f"CREATE INDEX IF NOT EXISTS ix_src_charges_at ON {S}.src_charges (charged_at)")
    op.execute(f"""
        CREATE TABLE IF NOT EXISTS {S}.src_engagement_daily (
            customer_msisdn VARCHAR(12) NOT NULL,
            day DATE NOT NULL,
            chat_messages INT NOT NULL DEFAULT 0,
            doctor_seconds INT NOT NULL DEFAULT 0,
            first_at TIMESTAMPTZ NOT NULL,
            PRIMARY KEY (customer_msisdn, day)
        )
    """)
    op.execute(f"CREATE INDEX IF NOT EXISTS ix_src_engagement_day ON {S}.src_engagement_daily (day)")
    # Per-customer lifecycle facts (per source plan code); the stage is
    # derived at query time (it depends on now()) by campaign.lifecycle_stage.
    op.execute(f"""
        CREATE TABLE IF NOT EXISTS {S}.customer_lifecycle (
            customer_msisdn VARCHAR(12) NOT NULL,
            plan_code TEXT NOT NULL,
            first_activated_at TIMESTAMPTZ,
            last_activated_at TIMESTAMPTZ,
            last_churned_at TIMESTAMPTZ,
            last_churn_type TEXT,
            last_charge_at TIMESTAMPTZ,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (customer_msisdn, plan_code)
        )
    """)
    op.execute(f"""
        CREATE OR REPLACE FUNCTION {S}.lifecycle_stage(first_act TIMESTAMPTZ, last_act TIMESTAMPTZ,
                                                     last_churn TIMESTAMPTZ, churn_type TEXT, last_charge TIMESTAMPTZ)
        RETURNS TEXT LANGUAGE sql STABLE AS $$
            SELECT CASE
                WHEN last_act IS NOT NULL AND (last_churn IS NULL OR last_act > last_churn) THEN
                    CASE WHEN first_act > now() - interval '7 days' THEN 'NEW'
                         WHEN last_act > now() - interval '30 days' THEN 'RECENTLY_ACTIVATED'
                         WHEN last_charge > now() - interval '7 days' THEN 'ACTIVE'
                         ELSE 'INACTIVE' END
                WHEN last_churn IS NOT NULL THEN 'FORMER'
                ELSE 'NONE' END
        $$
    """)
    op.execute(f"""
        CREATE OR REPLACE VIEW {S}.customer_lifecycle_stage AS
        SELECT customer_msisdn, plan_code, last_churn_type,
               {S}.lifecycle_stage(first_activated_at, last_activated_at, last_churned_at, last_churn_type,
                                   last_charge_at) AS stage
        FROM {S}.customer_lifecycle
    """)
    op.execute(f"""
        CREATE TABLE IF NOT EXISTS {S}.customer_engagement (
            customer_msisdn VARCHAR(12) PRIMARY KEY,
            last_engaged_at TIMESTAMPTZ NOT NULL
        )
    """)
    op.execute(f"""
        CREATE TABLE IF NOT EXISTS {S}.attributed_outcomes (
            outcome_type TEXT NOT NULL CHECK (outcome_type IN ('ACTIVATION','CHARGE','CHURN','ENGAGEMENT')),
            source_id BIGINT NOT NULL,
            customer_msisdn VARCHAR(12) NOT NULL,
            event_at TIMESTAMPTZ NOT NULL,
            plan_code TEXT,
            amount_tzs NUMERIC(14,2),
            campaign_id BIGINT,
            campaign_run_id BIGINT NOT NULL,
            message_id BIGINT,
            channel TEXT,
            variant_key TEXT,
            template_version_id BIGINT,
            contacted_at TIMESTAMPTZ NOT NULL,
            window_days INT NOT NULL,
            attributed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (outcome_type, source_id)
        )
    """)
    op.execute(f"CREATE INDEX IF NOT EXISTS ix_attr_campaign ON {S}.attributed_outcomes (campaign_id, outcome_type)")
    op.execute(f"CREATE INDEX IF NOT EXISTS ix_attr_run ON {S}.attributed_outcomes (campaign_run_id)")
    op.execute(f"CREATE INDEX IF NOT EXISTS ix_attr_event_at ON {S}.attributed_outcomes (event_at)")
    op.execute(f"""
        CREATE TABLE IF NOT EXISTS {S}.run_metrics (
            campaign_run_id BIGINT PRIMARY KEY,
            campaign_id BIGINT NOT NULL,
            run_date DATE NOT NULL,
            status TEXT,
            eligible BIGINT NOT NULL DEFAULT 0,
            messages BIGINT NOT NULL DEFAULT 0,
            unique_recipients BIGINT NOT NULL DEFAULT 0,
            contacted BIGINT NOT NULL DEFAULT 0,
            sent BIGINT NOT NULL DEFAULT 0,
            dead BIGINT NOT NULL DEFAULT 0,
            ambiguous BIGINT NOT NULL DEFAULT 0,
            suppressed BIGINT NOT NULL DEFAULT 0,
            retried BIGINT NOT NULL DEFAULT 0,
            exclusions JSONB NOT NULL DEFAULT '{{}}',
            by_variant JSONB NOT NULL DEFAULT '{{}}',
            by_zone JSONB NOT NULL DEFAULT '{{}}',
            by_channel JSONB NOT NULL DEFAULT '{{}}',
            first_attempt_at TIMESTAMPTZ,
            last_attempt_at TIMESTAMPTZ,
            duration_s NUMERIC,
            actual_tps NUMERIC,
            refreshed_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    op.execute(f"CREATE INDEX IF NOT EXISTS ix_run_metrics_campaign ON {S}.run_metrics (campaign_id, run_date)")
    op.execute(f"""
        INSERT INTO {S}.system_settings (key, value) VALUES ('attribution_window_days', '7')
        ON CONFLICT (key) DO NOTHING
    """)


def downgrade() -> None:
    op.execute(f"DELETE FROM {S}.system_settings WHERE key = 'attribution_window_days'")
    for t in ("run_metrics", "attributed_outcomes", "customer_engagement"):
        op.execute(f"DROP TABLE IF EXISTS {S}.{t}")
    op.execute(f"DROP VIEW IF EXISTS {S}.customer_lifecycle_stage")
    op.execute(f"DROP FUNCTION IF EXISTS {S}.lifecycle_stage(TIMESTAMPTZ, TIMESTAMPTZ, TIMESTAMPTZ, TEXT, TIMESTAMPTZ)")
    for t in ("customer_lifecycle", "src_engagement_daily", "src_charges", "src_churn", "src_activations",
              "analytics_watermarks"):
        op.execute(f"DROP TABLE IF EXISTS {S}.{t}")
