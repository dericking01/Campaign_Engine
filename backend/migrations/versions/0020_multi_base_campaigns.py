"""Campaigns that draw from several bases.

Each zone quota now names the base it draws from, so two bases that cover
the same zone (NORTH SP and NORTH NSP) can each have their own quota.
Existing quotas take their campaign's base. campaigns.base_id stays as the
campaign's primary base.

audience_members.base_id records which base a selected customer came from,
so a replayed audience job can tell, per base, which zones it already
processed. Nullable and without a default, so adding it rewrites nothing.
Campaign schema only.

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-30
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0020"
down_revision: Union[str, None] = "0019"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE campaign.campaign_zone_allocations
            ADD COLUMN base_id bigint REFERENCES campaign.bases (id)
    """)
    op.execute("""
        UPDATE campaign.campaign_zone_allocations a SET base_id = c.base_id
        FROM campaign.campaigns c WHERE c.id = a.campaign_id
    """)
    op.execute("ALTER TABLE campaign.campaign_zone_allocations ALTER COLUMN base_id SET NOT NULL")
    op.execute("""
        ALTER TABLE campaign.campaign_zone_allocations
            DROP CONSTRAINT campaign_zone_allocations_campaign_id_zone_code_key,
            ADD CONSTRAINT campaign_zone_allocations_campaign_base_zone_key UNIQUE (campaign_id, base_id, zone_code)
    """)
    op.execute("ALTER TABLE campaign.audience_members ADD COLUMN base_id bigint")


def downgrade() -> None:
    op.execute("ALTER TABLE campaign.audience_members DROP COLUMN base_id")
    # Keeps one quota per campaign and zone (the primary base's, else the lowest base id).
    op.execute("""
        DELETE FROM campaign.campaign_zone_allocations a
        USING campaign.campaign_zone_allocations b, campaign.campaigns c
        WHERE a.campaign_id = b.campaign_id AND a.zone_code = b.zone_code AND a.id <> b.id
          AND c.id = a.campaign_id
          AND (a.base_id <> c.base_id AND (b.base_id = c.base_id OR b.base_id < a.base_id))
    """)
    op.execute("""
        ALTER TABLE campaign.campaign_zone_allocations
            DROP CONSTRAINT campaign_zone_allocations_campaign_base_zone_key,
            ADD CONSTRAINT campaign_zone_allocations_campaign_id_zone_code_key UNIQUE (campaign_id, zone_code),
            DROP COLUMN base_id
    """)
