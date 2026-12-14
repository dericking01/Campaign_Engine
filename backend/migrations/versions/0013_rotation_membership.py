"""Persistent rotation cycle membership (Phase 2 §7, D-2).

Replaces positional offsets (rotation_state.last_offset into a re-ranked
eligible list - which shifted whenever the base or eligibility changed,
silently skipping or repeating customers) with one membership row per
(base, customer): which zone and cycle the customer was last selected in,
and what became of that selection.

    state      meaning                                           consumes cycle?
    RESERVED   selected for an unfinished run (blocks reselection)  yes (until finalised)
    CONTACTED  at least one channel accepted by the gateway          yes
    AMBIGUOUS  outcome unknown (FAILED_UNCONFIRMED) - conservative   yes
    FAILED     permanently rejected (e.g. invalid number)             yes
    RELEASED   suppressed / cancelled / never submitted / transient
               failures exhausted - customer was not contacted      no

The table is bounded by the base size (one row per customer, updated each
cycle). Per-run selection history stays in audience_members, which now
also records the rotation cycle (rotation_cycle).

rotation_state keeps one row per (base, zone) with the current
cycle_number; last_offset is no longer used (kept for history).

Upgrade continuity: existing positional rotation_state keeps its cycle
number; customers selected under the old model are not back-filled (no
production runs existed at the time of this migration - see
docs/decisions.md).

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-14
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0013"
down_revision: Union[str, None] = "0012"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

S = "campaign"


def upgrade() -> None:
    op.execute(f"""
        CREATE TABLE IF NOT EXISTS {S}.rotation_members (
            base_id BIGINT NOT NULL REFERENCES {S}.bases(id),
            customer_msisdn VARCHAR(12) NOT NULL CHECK (customer_msisdn ~ '^255[0-9]{{9}}$'),
            zone TEXT NOT NULL,
            cycle_number INTEGER NOT NULL,
            state TEXT NOT NULL CHECK (state IN ('RESERVED','CONTACTED','AMBIGUOUS','FAILED','RELEASED')),
            campaign_run_id BIGINT REFERENCES {S}.campaign_runs(id),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (base_id, customer_msisdn)
        )
    """)
    op.execute(f"""
        CREATE INDEX IF NOT EXISTS ix_rotation_members_zone_cycle
        ON {S}.rotation_members (base_id, zone, cycle_number, state)
    """)
    op.execute(f"""
        CREATE INDEX IF NOT EXISTS ix_rotation_members_run_reserved
        ON {S}.rotation_members (campaign_run_id) WHERE state = 'RESERVED'
    """)
    op.execute(f"""
        ALTER TABLE {S}.rotation_state
            ADD COLUMN IF NOT EXISTS cycle_started_at TIMESTAMPTZ,
            ADD COLUMN IF NOT EXISTS algorithm TEXT NOT NULL DEFAULT 'positional'
    """)
    op.execute(f"ALTER TABLE {S}.audience_members ADD COLUMN IF NOT EXISTS rotation_cycle INTEGER")


def downgrade() -> None:
    op.execute(f"ALTER TABLE {S}.audience_members DROP COLUMN IF EXISTS rotation_cycle")
    op.execute(f"ALTER TABLE {S}.rotation_state DROP COLUMN IF EXISTS algorithm, DROP COLUMN IF EXISTS cycle_started_at")
    op.execute(f"DROP TABLE IF EXISTS {S}.rotation_members")
