"""Message library, campaign strategy/variants and the campaign planner.
Additive, campaign schema only.

- message_templates / message_template_versions: reusable content. A
  version is immutable once written (body, variables, encoding analysis);
  editing a template creates a new version, so historical campaigns and
  messages keep the exact text they used.
- campaigns: campaign_type (GENERAL/SMART/AB/LIFECYCLE/SERIES), business
  intent, subscriber policy (EXCLUDE_SUBSCRIBED = the existing acquisition
  default; TARGET_ACTIVE_SUBSCRIBERS only by explicit approved choice),
  lifecycle segment, A/B and series configuration.
- campaign_variants: approved message variants bound to a template version
  (with a body snapshot), with rule/priority/weight/fallback/control/step.
- messages / audience_members: the variant and template version used.
- plans: a period plan approved once; each entry is a campaign schedule
  (schedules.plan_id) executed by the existing automation engine. Plan
  approval binds the plan, its schedules and each campaign's configuration
  (hash); any material edit invalidates it.
- schedules: MONTHLY recurrence (month_days), per-entry priority and daily
  target. A campaign may appear in several plan entries (different days);
  outside plans the one-live-schedule-per-campaign rule is unchanged, and
  one active run per campaign stays DB-enforced.

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-29
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0017"
down_revision: Union[str, None] = "0016"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

S = "campaign"
REASONS_BEFORE = "'DND','ALREADY_SUBSCRIBED','COOLDOWN','INVALID','FREQUENCY_CAP'"
REASONS_AFTER = REASONS_BEFORE + ",'NOT_SUBSCRIBED','LIFECYCLE_NOT_MATCHED','NO_VARIANT'"


def _reason_check(reasons: str) -> None:
    op.execute(f"ALTER TABLE {S}.messages DROP CONSTRAINT IF EXISTS messages_suppression_reason_check")
    op.execute(f"ALTER TABLE {S}.messages ADD CONSTRAINT messages_suppression_reason_check "
               f"CHECK (suppression_reason IS NULL OR suppression_reason IN ({reasons})) NOT VALID")
    op.execute(f"ALTER TABLE {S}.messages VALIDATE CONSTRAINT messages_suppression_reason_check")


def upgrade() -> None:
    op.execute(f"""
        CREATE TABLE IF NOT EXISTS {S}.message_templates (
            id BIGSERIAL PRIMARY KEY,
            name TEXT NOT NULL,
            channel TEXT NOT NULL CHECK (channel IN ('SMS','IVR','DOCTOR')),
            category TEXT,
            product_code TEXT,
            campaign_type TEXT CHECK (campaign_type IN ('GENERAL','SMART','AB','LIFECYCLE','SERIES')),
            language TEXT NOT NULL DEFAULT 'sw' CHECK (language IN ('sw','en')),
            status TEXT NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT','APPROVED','ARCHIVED')),
            current_version_id BIGINT,
            created_by BIGINT REFERENCES {S}.users(id),
            approved_by BIGINT REFERENCES {S}.users(id),
            approved_at TIMESTAMPTZ,
            archived_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    op.execute(f"""
        CREATE TABLE IF NOT EXISTS {S}.message_template_versions (
            id BIGSERIAL PRIMARY KEY,
            template_id BIGINT NOT NULL REFERENCES {S}.message_templates(id),
            version INT NOT NULL,
            body TEXT NOT NULL,
            variables JSONB NOT NULL DEFAULT '{{}}',
            encoding TEXT NOT NULL CHECK (encoding IN ('GSM7','UCS2')),
            characters INT NOT NULL,
            segments INT NOT NULL,
            approved_at TIMESTAMPTZ,
            approved_by BIGINT REFERENCES {S}.users(id),
            created_by BIGINT REFERENCES {S}.users(id),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (template_id, version)
        )
    """)
    # Versions are immutable: content can never be rewritten under a campaign.
    op.execute(f"""
        CREATE OR REPLACE FUNCTION {S}.tg_template_version_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.body IS DISTINCT FROM OLD.body OR NEW.variables IS DISTINCT FROM OLD.variables
               OR NEW.template_id IS DISTINCT FROM OLD.template_id OR NEW.version IS DISTINCT FROM OLD.version THEN
                RAISE EXCEPTION 'message template versions are immutable';
            END IF;
            RETURN NEW;
        END $$
    """)
    op.execute(f"DROP TRIGGER IF EXISTS template_version_immutable ON {S}.message_template_versions")
    op.execute(f"""CREATE TRIGGER template_version_immutable BEFORE UPDATE ON {S}.message_template_versions
                   FOR EACH ROW EXECUTE FUNCTION {S}.tg_template_version_immutable()""")
    op.execute(f"""ALTER TABLE {S}.message_templates DROP CONSTRAINT IF EXISTS fk_template_current_version;
                   ALTER TABLE {S}.message_templates ADD CONSTRAINT fk_template_current_version
                   FOREIGN KEY (current_version_id) REFERENCES {S}.message_template_versions(id)""")

    op.execute(f"""
        ALTER TABLE {S}.campaigns
            ADD COLUMN IF NOT EXISTS campaign_type TEXT NOT NULL DEFAULT 'GENERAL'
                CHECK (campaign_type IN ('GENERAL','SMART','AB','LIFECYCLE','SERIES')),
            ADD COLUMN IF NOT EXISTS intent TEXT NOT NULL DEFAULT 'ACQUISITION'
                CHECK (intent IN ('ACQUISITION','ENGAGEMENT','RETENTION','REACTIVATION','PROMOTION','AWARENESS')),
            ADD COLUMN IF NOT EXISTS subscriber_policy TEXT NOT NULL DEFAULT 'EXCLUDE_SUBSCRIBED'
                CHECK (subscriber_policy IN ('EXCLUDE_SUBSCRIBED','TARGET_ACTIVE_SUBSCRIBERS')),
            ADD COLUMN IF NOT EXISTS lifecycle_segment TEXT
                CHECK (lifecycle_segment IN ('NEW','ACTIVE','INACTIVE','FORMER','RECENTLY_ACTIVATED')),
            ADD COLUMN IF NOT EXISTS ab_config JSONB,
            ADD COLUMN IF NOT EXISTS series_config JSONB
    """)
    op.execute(f"""
        CREATE TABLE IF NOT EXISTS {S}.campaign_variants (
            id BIGSERIAL PRIMARY KEY,
            campaign_id BIGINT NOT NULL REFERENCES {S}.campaigns(id) ON DELETE CASCADE,
            variant_key TEXT NOT NULL CHECK (variant_key ~ '^[A-Z][A-Z0-9_]{{0,15}}$'),
            channel TEXT NOT NULL CHECK (channel IN ('SMS','IVR','DOCTOR')),
            template_version_id BIGINT REFERENCES {S}.message_template_versions(id),
            body TEXT,
            variables JSONB NOT NULL DEFAULT '{{}}',
            priority INT NOT NULL DEFAULT 100,
            weight INT NOT NULL DEFAULT 0 CHECK (weight BETWEEN 0 AND 100),
            is_fallback BOOLEAN NOT NULL DEFAULT false,
            is_control BOOLEAN NOT NULL DEFAULT false,
            series_step INT CHECK (series_step >= 1),
            rule JSONB,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (campaign_id, variant_key, channel)
        )
    """)
    op.execute(f"""ALTER TABLE {S}.messages ADD COLUMN IF NOT EXISTS variant_key TEXT,
                                          ADD COLUMN IF NOT EXISTS template_version_id BIGINT""")
    op.execute(f"ALTER TABLE {S}.audience_members ADD COLUMN IF NOT EXISTS variant_key TEXT")
    op.execute(f"ALTER TABLE {S}.campaign_runs ADD COLUMN IF NOT EXISTS series_step INT")

    op.execute(f"""
        CREATE TABLE IF NOT EXISTS {S}.plans (
            id BIGSERIAL PRIMARY KEY,
            name TEXT NOT NULL,
            description TEXT,
            start_date DATE NOT NULL,
            end_date DATE,
            recurrence TEXT NOT NULL DEFAULT 'WEEKLY' CHECK (recurrence IN ('NONE','WEEKLY','MONTHLY')),
            status TEXT NOT NULL DEFAULT 'DRAFT'
                CHECK (status IN ('DRAFT','APPROVED','ACTIVE','PAUSED','CANCELLED','COMPLETED')),
            approval_status TEXT NOT NULL DEFAULT 'NONE' CHECK (approval_status IN ('NONE','APPROVED','INVALIDATED')),
            approved_config_hash TEXT,
            approved_by BIGINT REFERENCES {S}.users(id),
            approved_at TIMESTAMPTZ,
            invalidated_reason TEXT,
            created_by BIGINT REFERENCES {S}.users(id),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CHECK (end_date IS NULL OR end_date >= start_date)
        )
    """)
    op.execute(f"""
        ALTER TABLE {S}.schedules
            ADD COLUMN IF NOT EXISTS plan_id BIGINT REFERENCES {S}.plans(id),
            ADD COLUMN IF NOT EXISTS month_days SMALLINT[],
            ADD COLUMN IF NOT EXISTS priority INT NOT NULL DEFAULT 100,
            ADD COLUMN IF NOT EXISTS daily_target BIGINT CHECK (daily_target IS NULL OR daily_target > 0)
    """)
    op.execute(f"ALTER TABLE {S}.schedules DROP CONSTRAINT IF EXISTS schedules_schedule_type_check")
    op.execute(f"""ALTER TABLE {S}.schedules ADD CONSTRAINT schedules_schedule_type_check CHECK (schedule_type IN
                   ('IMMEDIATE','ONE_TIME','DAILY_ROTATION','RECURRING','MONTHLY'))""")
    op.execute(f"DROP INDEX IF EXISTS {S}.uq_schedules_one_live_per_campaign")
    op.execute(f"""CREATE UNIQUE INDEX IF NOT EXISTS uq_schedules_one_live_per_campaign
                   ON {S}.schedules (campaign_id) WHERE status IN ('ACTIVE','DISABLED') AND plan_id IS NULL""")
    op.execute(f"CREATE INDEX IF NOT EXISTS ix_schedules_plan ON {S}.schedules (plan_id) WHERE plan_id IS NOT NULL")
    _reason_check(REASONS_AFTER)


def downgrade() -> None:
    op.execute(f"UPDATE {S}.messages SET suppression_reason = 'INVALID' "
               f"WHERE suppression_reason IN ('NOT_SUBSCRIBED','LIFECYCLE_NOT_MATCHED','NO_VARIANT')")
    _reason_check(REASONS_BEFORE)
    op.execute(f"DROP INDEX IF EXISTS {S}.ix_schedules_plan")
    op.execute(f"DROP INDEX IF EXISTS {S}.uq_schedules_one_live_per_campaign")
    op.execute(f"""CREATE UNIQUE INDEX IF NOT EXISTS uq_schedules_one_live_per_campaign
                   ON {S}.schedules (campaign_id) WHERE status IN ('ACTIVE','DISABLED')""")
    op.execute(f"ALTER TABLE {S}.schedules DROP CONSTRAINT IF EXISTS schedules_schedule_type_check")
    op.execute(f"""ALTER TABLE {S}.schedules ADD CONSTRAINT schedules_schedule_type_check CHECK (schedule_type IN
                   ('IMMEDIATE','ONE_TIME','DAILY_ROTATION','RECURRING'))""")
    op.execute(f"""ALTER TABLE {S}.schedules DROP COLUMN IF EXISTS plan_id, DROP COLUMN IF EXISTS month_days,
                   DROP COLUMN IF EXISTS priority, DROP COLUMN IF EXISTS daily_target""")
    op.execute(f"DROP TABLE IF EXISTS {S}.plans")
    op.execute(f"ALTER TABLE {S}.campaign_runs DROP COLUMN IF EXISTS series_step")
    op.execute(f"ALTER TABLE {S}.audience_members DROP COLUMN IF EXISTS variant_key")
    op.execute(f"ALTER TABLE {S}.messages DROP COLUMN IF EXISTS variant_key, DROP COLUMN IF EXISTS template_version_id")
    op.execute(f"DROP TABLE IF EXISTS {S}.campaign_variants")
    op.execute(f"""ALTER TABLE {S}.campaigns DROP COLUMN IF EXISTS campaign_type, DROP COLUMN IF EXISTS intent,
                   DROP COLUMN IF EXISTS subscriber_policy, DROP COLUMN IF EXISTS lifecycle_segment,
                   DROP COLUMN IF EXISTS ab_config, DROP COLUMN IF EXISTS series_config""")
    op.execute(f"ALTER TABLE {S}.message_templates DROP CONSTRAINT IF EXISTS fk_template_current_version")
    op.execute(f"DROP TABLE IF EXISTS {S}.message_template_versions")
    op.execute(f"DROP TABLE IF EXISTS {S}.message_templates")
    op.execute(f"DROP FUNCTION IF EXISTS {S}.tg_template_version_immutable()")
