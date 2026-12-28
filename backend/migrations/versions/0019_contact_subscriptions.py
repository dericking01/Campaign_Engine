"""Subscription status at send time for churn intelligence; remove the
rc1 system consent DND list.

contact_subscriptions records, when a run starts dispatching, the
products each about-to-be-messaged customer is subscribed to (from the
customer_subscription_state projection, at most 2 h old). Post-campaign
churn is measured against this cohort only, never the whole audience.

The release candidate copied customer.customers.dnd_enabled and
customer.blacklists into a system DND list. That list (never deployed to
production) is removed; operator-managed DND lists are untouched.
Campaign schema only.

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-29
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0019"
down_revision: Union[str, None] = "0018"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

S = "campaign"
SYSTEM_DND_LIST = "AfyaCall customer consent (system: customer.customers / customer.blacklists)"


def upgrade() -> None:
    op.execute(f"""
        CREATE TABLE IF NOT EXISTS {S}.contact_subscriptions (
            campaign_run_id BIGINT NOT NULL,
            customer_msisdn VARCHAR(12) NOT NULL,
            product_code TEXT NOT NULL,
            captured_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (campaign_run_id, customer_msisdn, product_code)
        )
    """)
    op.execute(f"""
        DELETE FROM {S}.dnd_records WHERE dnd_list_id IN (
            SELECT id FROM {S}.dnd_lists WHERE name = '{SYSTEM_DND_LIST}')
    """)
    op.execute(f"DELETE FROM {S}.dnd_lists WHERE name = '{SYSTEM_DND_LIST}'")
    op.execute(f"DELETE FROM {S}.analytics_watermarks WHERE source = 'consent'")


def downgrade() -> None:
    op.execute(f"DROP TABLE IF EXISTS {S}.contact_subscriptions")
