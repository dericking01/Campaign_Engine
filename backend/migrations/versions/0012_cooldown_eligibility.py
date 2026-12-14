"""Cooldown provenance, per-product subscriber projection, sync freshness.

Phase 2 (E-1..E-5). Additive only:

* cooldown_state: last_campaign_run_id / last_channel / last_outcome /
  updated_at - which accepted (or ambiguous) submission set the cooldown;
  lets a run's own later channels skip its own cooldown.
* customer_products.plan_code_pattern: which subscription.subscribers
  plan codes a product's projection covers. AFYACALL_SUBSCRIBER keeps
  matching every plan (unchanged default behaviour); three per-product
  rows are added (P01 = IVR, P02 = SMS Tips, P03 = Doctor) but no campaign
  uses them unless an operator selects them explicitly.
* subscription_sync_status: last successful/attempted sync per product -
  the freshness source for fail-closed eligibility.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-14
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0012"
down_revision: Union[str, None] = "0011"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

S = "campaign"


def upgrade() -> None:
    op.execute(f"""
        ALTER TABLE {S}.cooldown_state
            ADD COLUMN IF NOT EXISTS last_campaign_run_id BIGINT,
            ADD COLUMN IF NOT EXISTS last_channel TEXT,
            ADD COLUMN IF NOT EXISTS last_outcome TEXT,
            ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ
    """)
    op.execute(f"ALTER TABLE {S}.customer_products ADD COLUMN IF NOT EXISTS plan_code_pattern TEXT")
    op.execute(f"""
        UPDATE {S}.customer_products SET plan_code_pattern = '%'
        WHERE code = 'AFYACALL_SUBSCRIBER' AND plan_code_pattern IS NULL
    """)
    op.execute(f"""
        INSERT INTO {S}.customer_products (code, label, is_active, plan_code_pattern) VALUES
            ('AFYACALL_SUBSCRIBER', 'Any AfyaCall subscription (generic)', true, '%'),
            ('AFYACALL_IVR', 'AfyaCall IVR subscription (P01)', true, '%\\_P01'),
            ('AFYACALL_SMS_TIPS', 'AfyaCall SMS Tips subscription (P02)', true, '%\\_P02'),
            ('AFYACALL_DOCTOR', 'AfyaCall Doctor subscription (P03)', true, '%\\_P03')
        ON CONFLICT (code) DO NOTHING
    """)
    op.execute(f"""
        CREATE TABLE IF NOT EXISTS {S}.subscription_sync_status (
            product_code TEXT PRIMARY KEY REFERENCES {S}.customer_products(code),
            last_success_at TIMESTAMPTZ,
            last_attempt_at TIMESTAMPTZ,
            last_error TEXT,
            last_duration_ms INTEGER,
            subscribed_count BIGINT,
            last_upserted BIGINT,
            last_unsubscribed BIGINT
        )
    """)
    # Existing projections (synced before this migration) are recorded with
    # their real last sync time so freshness is judged honestly, not reset.
    op.execute(f"""
        INSERT INTO {S}.subscription_sync_status (product_code, last_success_at, last_attempt_at, subscribed_count)
        SELECT product_code, max(synced_at), max(synced_at), count(*) FILTER (WHERE is_subscribed)
        FROM {S}.customer_subscription_state WHERE source = 'BATCH_SYNC'
        GROUP BY product_code
        ON CONFLICT (product_code) DO NOTHING
    """)


def downgrade() -> None:
    op.execute(f"DROP TABLE IF EXISTS {S}.subscription_sync_status")
    op.execute(f"DELETE FROM {S}.customer_products WHERE code IN ('AFYACALL_IVR','AFYACALL_SMS_TIPS','AFYACALL_DOCTOR') "
               f"AND NOT EXISTS (SELECT 1 FROM {S}.customer_subscription_state s WHERE s.product_code = code)")
    op.execute(f"ALTER TABLE {S}.customer_products DROP COLUMN IF EXISTS plan_code_pattern")
    op.execute(f"ALTER TABLE {S}.cooldown_state DROP COLUMN IF EXISTS updated_at, DROP COLUMN IF EXISTS last_outcome, "
               "DROP COLUMN IF EXISTS last_channel, DROP COLUMN IF EXISTS last_campaign_run_id")
