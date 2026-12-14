"""Durable dispatch claims, SUPPRESSED status, attempt detail, run lifecycle.

Phase 2 (D-1, D-4, D-6, D-7, D-8). All changes are additive:

* messages: claim_token/claimed_at/claimed_by record the SUBMITTING claim,
  which is now committed *before* the gateway call; last_outcome /
  last_error / suppression_reason explain the current status;
  'SUPPRESSED' joins the status CHECK (eligibility failed immediately
  before submission - terminal, never sent).
* partial indexes for the recovery reaper (expired SUBMITTING claims,
  stranded QUEUED messages) - both tiny (only rows in those states).
* message_attempts: claim_token, worker_id, outcome_detail, latency_ms.
* campaign_runs: dispatch_published_at (end of the last bulk publish of
  dispatch commands - used by stranded-QUEUED detection), finalized_at
  (rotation/stats finalisation done), status_reason.

Lock impact: ADD COLUMN without default and CREATE INDEX on partitioned
parents are metadata-only/fast on empty or small tables; the status CHECK
is re-added NOT VALID then VALIDATEd (VALIDATE only takes a SHARE UPDATE
EXCLUSIVE lock). See docs/decisions.md for production rollout notes.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-14
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0011"
down_revision: Union[str, None] = "0010"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

S = "campaign"

OLD_STATUSES = "'CREATED','QUEUED','SUBMITTING','SENT','FAILED','RETRYING','DEAD','FAILED_UNCONFIRMED','CANCELLED'"
NEW_STATUSES = OLD_STATUSES + ",'SUPPRESSED'"


def _status_check_name() -> str:
    return "messages_status_check"


def upgrade() -> None:
    op.execute(f"""
        ALTER TABLE {S}.messages
            ADD COLUMN IF NOT EXISTS claim_token UUID,
            ADD COLUMN IF NOT EXISTS claimed_at TIMESTAMPTZ,
            ADD COLUMN IF NOT EXISTS claimed_by TEXT,
            ADD COLUMN IF NOT EXISTS last_outcome TEXT,
            ADD COLUMN IF NOT EXISTS last_error TEXT,
            ADD COLUMN IF NOT EXISTS suppression_reason TEXT
    """)
    # Replace the status CHECK (whatever its generated name) with one that
    # also allows SUPPRESSED.
    op.execute(f"""
        DO $$
        DECLARE c text;
        BEGIN
          FOR c IN
            SELECT conname FROM pg_constraint
            WHERE conrelid = '{S}.messages'::regclass AND contype = 'c'
              AND pg_get_constraintdef(oid) LIKE '%FAILED_UNCONFIRMED%'
          LOOP
            EXECUTE format('ALTER TABLE {S}.messages DROP CONSTRAINT %I', c);
          END LOOP;
        END $$;
    """)
    op.execute(f"ALTER TABLE {S}.messages ADD CONSTRAINT {_status_check_name()} "
               f"CHECK (status IN ({NEW_STATUSES})) NOT VALID")
    op.execute(f"ALTER TABLE {S}.messages VALIDATE CONSTRAINT {_status_check_name()}")
    op.execute(f"""
        ALTER TABLE {S}.messages ADD CONSTRAINT messages_suppression_reason_check
        CHECK (suppression_reason IS NULL OR suppression_reason IN
               ('DND','ALREADY_SUBSCRIBED','COOLDOWN','INVALID'))
    """)
    op.execute(f"""
        CREATE INDEX IF NOT EXISTS ix_messages_submitting_claimed
        ON {S}.messages (claimed_at) WHERE status = 'SUBMITTING'
    """)
    op.execute(f"""
        CREATE INDEX IF NOT EXISTS ix_messages_queued_run_updated
        ON {S}.messages (campaign_run_id, updated_at) WHERE status = 'QUEUED'
    """)

    op.execute(f"""
        ALTER TABLE {S}.message_attempts
            ADD COLUMN IF NOT EXISTS claim_token UUID,
            ADD COLUMN IF NOT EXISTS worker_id TEXT,
            ADD COLUMN IF NOT EXISTS outcome_detail TEXT,
            ADD COLUMN IF NOT EXISTS latency_ms INTEGER
    """)

    op.execute(f"""
        ALTER TABLE {S}.campaign_runs
            ADD COLUMN IF NOT EXISTS dispatch_published_at TIMESTAMPTZ,
            ADD COLUMN IF NOT EXISTS finalized_at TIMESTAMPTZ,
            ADD COLUMN IF NOT EXISTS status_reason TEXT
    """)


def downgrade() -> None:
    op.execute(f"ALTER TABLE {S}.campaign_runs DROP COLUMN IF EXISTS status_reason, "
               "DROP COLUMN IF EXISTS finalized_at, DROP COLUMN IF EXISTS dispatch_published_at")
    op.execute(f"ALTER TABLE {S}.message_attempts DROP COLUMN IF EXISTS latency_ms, "
               "DROP COLUMN IF EXISTS outcome_detail, DROP COLUMN IF EXISTS worker_id, "
               "DROP COLUMN IF EXISTS claim_token")
    op.execute(f"DROP INDEX IF EXISTS {S}.ix_messages_queued_run_updated")
    op.execute(f"DROP INDEX IF EXISTS {S}.ix_messages_submitting_claimed")
    op.execute(f"ALTER TABLE {S}.messages DROP CONSTRAINT IF EXISTS messages_suppression_reason_check")
    # Only safe if no SUPPRESSED rows exist - map them to CANCELLED first.
    op.execute(f"UPDATE {S}.messages SET status = 'CANCELLED' WHERE status = 'SUPPRESSED'")
    op.execute(f"ALTER TABLE {S}.messages DROP CONSTRAINT IF EXISTS {_status_check_name()}")
    op.execute(f"ALTER TABLE {S}.messages ADD CONSTRAINT {_status_check_name()} CHECK (status IN ({OLD_STATUSES}))")
    op.execute(f"ALTER TABLE {S}.messages DROP COLUMN IF EXISTS suppression_reason, "
               "DROP COLUMN IF EXISTS last_error, DROP COLUMN IF EXISTS last_outcome, "
               "DROP COLUMN IF EXISTS claimed_by, DROP COLUMN IF EXISTS claimed_at, "
               "DROP COLUMN IF EXISTS claim_token")
