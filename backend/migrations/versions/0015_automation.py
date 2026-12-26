"""Autonomous scheduling, approvals, kill switches, alerts, reconciliation
(Phase 3/4). Additive, campaign schema only.

- system_settings: key/value operational switches. automation_enabled and
  dispatch_enabled are created FALSE - nothing is sent or scheduled after an
  upgrade until an operator turns them on (production rollout starts with
  both off).
- campaigns: per-channel content, approval (status, approver, hash of the
  approved configuration), archive, automation authorisation. Existing
  campaigns start PENDING_APPROVAL: no campaign becomes authorised for
  automatic execution by this migration.
- schedules: calendar (one-time date / weekdays + date range), execution
  window in Africa/Dar_es_Salaam, preparation lead time, continuation and
  missed-run policy, lifecycle status. At most one live schedule per campaign.
- campaign_runs: schedule link + trigger; at most one active run per
  campaign (DB-enforced overlap guard).
- schedule_executions: persisted, idempotent scheduler decisions.
- alerts: deduplicated alert state with recovery tracking.
- message_reconciliations: evidence-backed decisions on FAILED_UNCONFIRMED.
- role_permissions: new actions for the seeded roles.

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-26
"""

from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

revision: str = "0015"
down_revision: Union[str, None] = "0014"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

S = "campaign"
ACTIVE_RUN_STATUSES = "'PENDING','AUDIENCE_GENERATING','READY','SCHEDULED','RUNNING','PAUSED'"

NEW_GRANTS = {
    "SUPER_ADMIN": ["campaign:approve", "customer:pii_view", "message:reconcile"],
    "OPERATIONS": ["message:reconcile"],
}


def upgrade() -> None:
    op.execute(f"""
        CREATE TABLE IF NOT EXISTS {S}.system_settings (
            key TEXT PRIMARY KEY,
            value JSONB NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_by BIGINT REFERENCES {S}.users(id)
        )
    """)
    op.execute(f"""
        INSERT INTO {S}.system_settings (key, value) VALUES
            ('automation_enabled', 'false'),
            ('dispatch_enabled', 'false'),
            ('retention', '{{"enabled": false, "messages_days": 400, "events_days": 180}}')
        ON CONFLICT (key) DO NOTHING
    """)

    op.execute(f"""
        ALTER TABLE {S}.campaigns
            ADD COLUMN IF NOT EXISTS channel_messages JSONB,
            ADD COLUMN IF NOT EXISTS approval_status TEXT NOT NULL DEFAULT 'PENDING_APPROVAL'
                CHECK (approval_status IN ('PENDING_APPROVAL','APPROVED','REJECTED')),
            ADD COLUMN IF NOT EXISTS approved_by BIGINT REFERENCES {S}.users(id),
            ADD COLUMN IF NOT EXISTS approved_at TIMESTAMPTZ,
            ADD COLUMN IF NOT EXISTS approved_config_hash TEXT,
            ADD COLUMN IF NOT EXISTS approval_note TEXT,
            ADD COLUMN IF NOT EXISTS automation_enabled BOOLEAN NOT NULL DEFAULT false,
            ADD COLUMN IF NOT EXISTS archived_at TIMESTAMPTZ
    """)

    op.execute(f"""
        ALTER TABLE {S}.schedules
            ADD COLUMN IF NOT EXISTS timezone TEXT NOT NULL DEFAULT 'Africa/Dar_es_Salaam',
            ADD COLUMN IF NOT EXISTS run_date DATE,
            ADD COLUMN IF NOT EXISTS weekdays SMALLINT[],
            ADD COLUMN IF NOT EXISTS start_date DATE,
            ADD COLUMN IF NOT EXISTS end_date DATE,
            ADD COLUMN IF NOT EXISTS window_start TIME NOT NULL DEFAULT '08:00',
            ADD COLUMN IF NOT EXISTS window_end TIME NOT NULL DEFAULT '20:00',
            ADD COLUMN IF NOT EXISTS prepare_minutes_before INTEGER NOT NULL DEFAULT 30
                CHECK (prepare_minutes_before BETWEEN 0 AND 720),
            ADD COLUMN IF NOT EXISTS continue_next_window BOOLEAN NOT NULL DEFAULT false,
            ADD COLUMN IF NOT EXISTS catch_up_missed BOOLEAN NOT NULL DEFAULT false,
            ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'ACTIVE'
                CHECK (status IN ('ACTIVE','DISABLED','CANCELLED','COMPLETED')),
            ADD COLUMN IF NOT EXISTS created_by BIGINT REFERENCES {S}.users(id)
    """)
    op.execute(f"""
        UPDATE {S}.schedules SET status = CASE WHEN is_active THEN 'ACTIVE' ELSE 'DISABLED' END
    """)
    op.execute(f"""
        DO $$ BEGIN
            ALTER TABLE {S}.schedules ADD CONSTRAINT ck_schedules_window CHECK (window_end > window_start);
        EXCEPTION WHEN duplicate_object THEN NULL; END $$
    """)
    op.execute(f"""
        CREATE UNIQUE INDEX IF NOT EXISTS uq_schedules_one_live_per_campaign
        ON {S}.schedules (campaign_id) WHERE status IN ('ACTIVE','DISABLED')
    """)

    op.execute(f"""
        ALTER TABLE {S}.campaign_runs
            ADD COLUMN IF NOT EXISTS schedule_id BIGINT REFERENCES {S}.schedules(id),
            ADD COLUMN IF NOT EXISTS trigger TEXT NOT NULL DEFAULT 'MANUAL'
                CHECK (trigger IN ('MANUAL','SCHEDULE'))
    """)
    conn = op.get_bind()
    overlapping = conn.execute(text(f"""
        SELECT campaign_id FROM {S}.campaign_runs WHERE status IN ({ACTIVE_RUN_STATUSES})
        GROUP BY campaign_id HAVING count(*) > 1 LIMIT 5
    """)).scalars().all()
    if overlapping:
        raise RuntimeError(
            f"campaigns {overlapping} have more than one active run; stop the extra runs, then re-run the migration")
    op.execute(f"""
        CREATE UNIQUE INDEX IF NOT EXISTS uq_campaign_runs_one_active_per_campaign
        ON {S}.campaign_runs (campaign_id) WHERE status IN ({ACTIVE_RUN_STATUSES})
    """)

    op.execute(f"""
        CREATE TABLE IF NOT EXISTS {S}.schedule_executions (
            id BIGSERIAL PRIMARY KEY,
            schedule_id BIGINT NOT NULL REFERENCES {S}.schedules(id),
            campaign_id BIGINT NOT NULL REFERENCES {S}.campaigns(id),
            planned_date DATE NOT NULL,
            action TEXT NOT NULL,
            campaign_run_id BIGINT REFERENCES {S}.campaign_runs(id),
            detail TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (schedule_id, planned_date, action)
        )
    """)

    op.execute(f"""
        CREATE TABLE IF NOT EXISTS {S}.alerts (
            id BIGSERIAL PRIMARY KEY,
            alert_key TEXT NOT NULL,
            severity TEXT NOT NULL CHECK (severity IN ('WARNING','CRITICAL')),
            summary TEXT NOT NULL,
            detail JSONB,
            first_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            last_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            resolved_at TIMESTAMPTZ,
            notified_at TIMESTAMPTZ,
            recovery_notified_at TIMESTAMPTZ
        )
    """)
    op.execute(f"""
        CREATE UNIQUE INDEX IF NOT EXISTS uq_alerts_open_key ON {S}.alerts (alert_key) WHERE resolved_at IS NULL
    """)

    op.execute(f"""
        CREATE TABLE IF NOT EXISTS {S}.message_reconciliations (
            id BIGSERIAL PRIMARY KEY,
            message_id BIGINT NOT NULL,
            campaign_run_id BIGINT NOT NULL REFERENCES {S}.campaign_runs(id),
            decision TEXT NOT NULL CHECK (decision IN
                ('GATEWAY_CONFIRMED_SENT','GATEWAY_CONFIRMED_NOT_SENT','UNRESOLVABLE')),
            evidence TEXT NOT NULL CHECK (length(evidence) >= 10),
            reason TEXT NOT NULL CHECK (length(reason) >= 10),
            resend_requested BOOLEAN NOT NULL DEFAULT false,
            resend_outcome TEXT,
            actor_id BIGINT NOT NULL REFERENCES {S}.users(id),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (message_id, campaign_run_id)
        )
    """)

    for role, actions in NEW_GRANTS.items():
        for a in actions:
            op.execute(f"""
                INSERT INTO {S}.role_permissions (role_code, action)
                SELECT '{role}', '{a}' WHERE EXISTS (SELECT 1 FROM {S}.roles WHERE code = '{role}')
                ON CONFLICT DO NOTHING
            """)


def downgrade() -> None:
    op.execute(f"DELETE FROM {S}.role_permissions WHERE action IN ('campaign:approve','customer:pii_view',"
               "'message:reconcile')")
    op.execute(f"DROP TABLE IF EXISTS {S}.message_reconciliations")
    op.execute(f"DROP TABLE IF EXISTS {S}.alerts")
    op.execute(f"DROP TABLE IF EXISTS {S}.schedule_executions")
    op.execute(f"DROP INDEX IF EXISTS {S}.uq_campaign_runs_one_active_per_campaign")
    op.execute(f"ALTER TABLE {S}.campaign_runs DROP COLUMN IF EXISTS trigger, DROP COLUMN IF EXISTS schedule_id")
    op.execute(f"DROP INDEX IF EXISTS {S}.uq_schedules_one_live_per_campaign")
    op.execute(f"ALTER TABLE {S}.schedules DROP CONSTRAINT IF EXISTS ck_schedules_window")
    op.execute(f"""ALTER TABLE {S}.schedules DROP COLUMN IF EXISTS created_by, DROP COLUMN IF EXISTS status,
        DROP COLUMN IF EXISTS catch_up_missed, DROP COLUMN IF EXISTS continue_next_window,
        DROP COLUMN IF EXISTS prepare_minutes_before, DROP COLUMN IF EXISTS window_end,
        DROP COLUMN IF EXISTS window_start, DROP COLUMN IF EXISTS end_date, DROP COLUMN IF EXISTS start_date,
        DROP COLUMN IF EXISTS weekdays, DROP COLUMN IF EXISTS run_date, DROP COLUMN IF EXISTS timezone""")
    op.execute(f"""ALTER TABLE {S}.campaigns DROP COLUMN IF EXISTS archived_at,
        DROP COLUMN IF EXISTS automation_enabled, DROP COLUMN IF EXISTS approval_note,
        DROP COLUMN IF EXISTS approved_config_hash, DROP COLUMN IF EXISTS approved_at,
        DROP COLUMN IF EXISTS approved_by, DROP COLUMN IF EXISTS approval_status,
        DROP COLUMN IF EXISTS channel_messages""")
    op.execute(f"DROP TABLE IF EXISTS {S}.system_settings")
