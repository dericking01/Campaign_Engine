"""Index churn history by customer and plan.

Campaign intelligence counts reactivations: activations of a plan the
customer had churned before. That looks up src_churn by (customer, plan,
earlier churn time) once per attributed activation; with only the
churned_at index each lookup scanned most of the table, and the campaign
detail page hit its 60 s timeout (HTTP 500). About 190k rows: building the
index takes about a second. Campaign schema only.

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-30
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0021"
down_revision: Union[str, None] = "0020"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("""
        CREATE INDEX IF NOT EXISTS ix_src_churn_customer_plan
            ON campaign.src_churn (customer_msisdn, plan_code, churned_at)
    """)
    op.execute("ANALYZE campaign.src_churn")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS campaign.ix_src_churn_customer_plan")
