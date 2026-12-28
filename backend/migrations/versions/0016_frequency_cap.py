"""Global contact frequency ledger: at most 2 campaign contacts per MSISDN
in any rolling 168 hours, across every campaign, product, channel and
category. Additive, campaign schema only.

contact_frequency is the authoritative ledger (PostgreSQL, not Redis):

- one row per contact attempt episode, created by the dispatcher in the
  same transaction as the message claim, under a per-MSISDN advisory lock
  (app.services.frequency_service);
- state RESERVED (claimed, about to submit) -> CONTACTED (gateway accepted)
  | AMBIGUOUS (outcome unknown: counted until reconciled) | RELEASED
  (non-submission reliably established: never sent, gateway rejected, or
  reconciled as not sent). RELEASED rows never count;
- weight: contacts the row stands for. Legacy rows carry weight 2: the
  legacy runner's history (imported into cooldown_state) kept only the last
  send per number, so how many legacy contacts a number received inside the
  window is unknown. Conservatively, such a number is held at the cap until
  168 h after its last legacy send date (23:59 EAT), which is exactly when
  its legacy cooldown ends. No contacts are invented: the row is marked
  source LEGACY_IMPORT / state LEGACY.

Backfill: engine messages accepted or ambiguous in the last 168 h (non-staff),
and legacy cooldown rows still in force.

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-29
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0016"
down_revision: Union[str, None] = "0015"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

S = "campaign"


REASONS_BEFORE = "'DND','ALREADY_SUBSCRIBED','COOLDOWN','INVALID'"
REASONS_AFTER = REASONS_BEFORE + ",'FREQUENCY_CAP'"


def _reason_check(reasons: str) -> None:
    op.execute(f"ALTER TABLE {S}.messages DROP CONSTRAINT IF EXISTS messages_suppression_reason_check")
    op.execute(f"ALTER TABLE {S}.messages ADD CONSTRAINT messages_suppression_reason_check "
               f"CHECK (suppression_reason IS NULL OR suppression_reason IN ({reasons})) NOT VALID")
    op.execute(f"ALTER TABLE {S}.messages VALIDATE CONSTRAINT messages_suppression_reason_check")


def upgrade() -> None:
    _reason_check(REASONS_AFTER)
    op.execute(f"""
        CREATE TABLE IF NOT EXISTS {S}.contact_frequency (
            id BIGSERIAL PRIMARY KEY,
            customer_msisdn VARCHAR(12) NOT NULL,
            contacted_at TIMESTAMPTZ NOT NULL,
            state TEXT NOT NULL CHECK (state IN ('RESERVED','CONTACTED','AMBIGUOUS','RELEASED','LEGACY')),
            weight SMALLINT NOT NULL DEFAULT 1 CHECK (weight BETWEEN 1 AND 2),
            campaign_run_id BIGINT,
            message_id BIGINT,
            channel TEXT,
            claim_token UUID,
            source TEXT NOT NULL DEFAULT 'ENGINE' CHECK (source IN ('ENGINE','BACKFILL','LEGACY_IMPORT')),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    # Engine history still inside the window (accepted or ambiguous).
    op.execute(f"""
        INSERT INTO {S}.contact_frequency
            (customer_msisdn, contacted_at, state, weight, campaign_run_id, message_id, channel, source)
        SELECT m.customer_msisdn, COALESCE(a.at, m.updated_at),
               CASE WHEN m.status = 'SENT' THEN 'CONTACTED' ELSE 'AMBIGUOUS' END, 1,
               m.campaign_run_id, m.id, m.channel, 'BACKFILL'
        FROM {S}.messages m
        LEFT JOIN LATERAL (SELECT max(attempted_at) AS at FROM {S}.message_attempts x
                           WHERE x.campaign_run_id = m.campaign_run_id AND x.message_id = m.id
                             AND x.outcome IN ('SENT','AMBIGUOUS')) a ON true
        WHERE m.status IN ('SENT','FAILED_UNCONFIRMED')
          AND COALESCE(a.at, m.updated_at) > now() - interval '168 hours'
          AND NOT EXISTS (SELECT 1 FROM {S}.staff_contacts sc WHERE sc.msisdn = m.customer_msisdn AND sc.is_active)
          AND NOT EXISTS (SELECT 1 FROM {S}.contact_frequency f
                          WHERE f.campaign_run_id = m.campaign_run_id AND f.message_id = m.id)
    """)
    # Legacy runner history: incomplete multiplicity -> conservative hold.
    op.execute(f"""
        INSERT INTO {S}.contact_frequency (customer_msisdn, contacted_at, state, weight, channel, source)
        SELECT customer_msisdn, max(cooldown_until) - interval '168 hours', 'LEGACY', 2,
               min(last_channel), 'LEGACY_IMPORT'
        FROM {S}.cooldown_state
        WHERE last_campaign_run_id IS NULL AND last_outcome LIKE 'LEGACY%'
          AND cooldown_until > now()
          AND NOT EXISTS (SELECT 1 FROM {S}.contact_frequency f
                          WHERE f.source = 'LEGACY_IMPORT' AND f.customer_msisdn = cooldown_state.customer_msisdn)
        GROUP BY customer_msisdn
    """)
    op.execute(f"CREATE INDEX IF NOT EXISTS ix_contact_frequency_active ON {S}.contact_frequency "
               f"(customer_msisdn, contacted_at) INCLUDE (weight) WHERE state <> 'RELEASED'")
    op.execute(f"CREATE INDEX IF NOT EXISTS ix_contact_frequency_contacted_at ON {S}.contact_frequency (contacted_at)")
    op.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS uq_contact_frequency_claim ON {S}.contact_frequency (claim_token) "
               f"WHERE claim_token IS NOT NULL")
    op.execute(f"CREATE INDEX IF NOT EXISTS ix_contact_frequency_message ON {S}.contact_frequency "
               f"(campaign_run_id, message_id) WHERE message_id IS NOT NULL")
    op.execute(f"ANALYZE {S}.contact_frequency")


def downgrade() -> None:
    op.execute(f"UPDATE {S}.messages SET suppression_reason = 'COOLDOWN' WHERE suppression_reason = 'FREQUENCY_CAP'")
    _reason_check(REASONS_BEFORE)
    op.execute(f"DROP TABLE IF EXISTS {S}.contact_frequency")
