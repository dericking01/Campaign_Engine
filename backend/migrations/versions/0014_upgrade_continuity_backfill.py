"""Upgrade continuity: back-fill cooldown and rotation history (Phase 2).

Found on the staging upgrade from Phase 1: the pre-Phase-2 engine never
wrote campaign.cooldown_state (Phase 0 defect), and 0013 started rotation
membership empty. The first post-upgrade run on an existing base therefore
re-selected - and re-messaged - customers that a run had contacted the day
before. This data-only migration derives both from the message history
already in the campaign schema:

1. cooldown_state: every non-staff recipient whose message reached SENT or
   FAILED_UNCONFIRMED (treated as contacted - conservative) gets
   cooldown_until = time of that outcome + the campaign's cooldown_days,
   under the campaign's category (GENERAL when unset), only where that is
   still in the future. Merged with GREATEST, so existing rows never move
   backwards.
2. rotation_members: for each (base, zone) still on the positional
   algorithm in cycle 1, every customer selected (eligible) by a run of a
   campaign on that base becomes CONTACTED (any SENT), AMBIGUOUS (any
   FAILED_UNCONFIRMED) or FAILED (DEAD after a permanent reject) in cycle 1.
   Customers who were never reached are left out (= available), matching
   the v2 release rules. Zones already past cycle 1 cannot be attributed to
   a cycle reliably and are skipped (documented; none exist at the time of
   writing).

Idempotent (ON CONFLICT / GREATEST) and additive; campaign schema only.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-15
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0014"
down_revision: Union[str, None] = "0013"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

S = "campaign"


def upgrade() -> None:
    op.execute(f"""
        INSERT INTO {S}.cooldown_state
            (customer_msisdn, campaign_category, cooldown_until, last_campaign_run_id, last_channel,
             last_outcome, updated_at)
        SELECT DISTINCT ON (m.customer_msisdn, COALESCE(NULLIF(c.cooldown_category, ''), 'GENERAL'))
               m.customer_msisdn,
               COALESCE(NULLIF(c.cooldown_category, ''), 'GENERAL'),
               m.updated_at + make_interval(days => c.cooldown_days),
               m.campaign_run_id, m.channel, m.status, now()
        FROM {S}.messages m
        JOIN {S}.campaign_runs r ON r.id = m.campaign_run_id
        JOIN {S}.campaigns c ON c.id = r.campaign_id
        WHERE m.status IN ('SENT', 'FAILED_UNCONFIRMED')
          AND c.cooldown_days > 0
          AND m.updated_at + make_interval(days => c.cooldown_days) > now()
          AND NOT EXISTS (SELECT 1 FROM {S}.staff_contacts sc
                          WHERE sc.msisdn = m.customer_msisdn AND sc.is_active)
        ORDER BY m.customer_msisdn, COALESCE(NULLIF(c.cooldown_category, ''), 'GENERAL'),
                 m.updated_at + make_interval(days => c.cooldown_days) DESC
        ON CONFLICT (customer_msisdn, campaign_category) DO UPDATE
        SET cooldown_until = GREATEST({S}.cooldown_state.cooldown_until, EXCLUDED.cooldown_until)
    """)

    op.execute(f"""
        WITH positional AS (
            SELECT base_id, zone FROM {S}.rotation_state
            WHERE algorithm = 'positional' AND cycle_number = 1
        ),
        selected AS (
            SELECT c.base_id, am.zone, am.customer_msisdn, am.campaign_run_id
            FROM {S}.audience_members am
            JOIN {S}.campaign_runs r ON r.id = am.campaign_run_id
            JOIN {S}.campaigns c ON c.id = r.campaign_id
            JOIN positional p ON p.base_id = c.base_id AND p.zone = am.zone
            WHERE am.eligible
        ),
        outcome AS (
            SELECT s.base_id, s.zone, s.customer_msisdn,
                   max(s.campaign_run_id) AS campaign_run_id,
                   CASE
                     WHEN bool_or(m.status = 'SENT') THEN 'CONTACTED'
                     WHEN bool_or(m.status = 'FAILED_UNCONFIRMED') THEN 'AMBIGUOUS'
                     WHEN bool_or(m.status = 'DEAD' AND m.last_outcome = 'REJECTED_PERMANENT') THEN 'FAILED'
                   END AS state
            FROM selected s
            JOIN {S}.messages m
              ON m.campaign_run_id = s.campaign_run_id AND m.customer_msisdn = s.customer_msisdn
            GROUP BY s.base_id, s.zone, s.customer_msisdn
        )
        INSERT INTO {S}.rotation_members (base_id, customer_msisdn, zone, cycle_number, state, campaign_run_id)
        SELECT base_id, customer_msisdn, zone, 1, state, campaign_run_id FROM outcome
        WHERE state IS NOT NULL
        ON CONFLICT (base_id, customer_msisdn) DO NOTHING
    """)


def downgrade() -> None:
    # Data back-fill only; the rows are indistinguishable from live history
    # and harmless to keep.
    pass
