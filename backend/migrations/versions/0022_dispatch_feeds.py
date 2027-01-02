"""Fair dispatch: per-run release cursors.

Until now a run's start published one dispatch command per message, so a
run started later on the same channel waited behind every command of the
runs before it (Kafka is first in, first out). The dispatch feeder now
releases each running run's messages in small windows, in message-id
order; dispatch_feeds keeps, per run and channel, how far it has released
(cursor_id) and recent (time, cursor) checkpoints used to find commands
that were lost after release.

The partial index finds a run's queued messages of one channel in id
order. It holds only QUEUED rows, so it stays small.

Existing runs that are running or paused get a feed that counts every
queued message as already released: their commands were published by the
old start path. A paused run's feed is reset on resume, as for new runs.
Campaign schema only.

Revision ID: 0022
Revises: 0021
Create Date: 2027-01-02
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0022"
down_revision: Union[str, None] = "0021"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '30s'")
    op.execute("""
        CREATE TABLE IF NOT EXISTS campaign.dispatch_feeds (
            campaign_run_id bigint NOT NULL REFERENCES campaign.campaign_runs(id) ON DELETE CASCADE,
            channel text NOT NULL,
            cursor_id bigint NOT NULL DEFAULT 0,
            released bigint NOT NULL DEFAULT 0,
            checkpoints jsonb NOT NULL DEFAULT '[]'::jsonb,
            exhausted_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (campaign_run_id, channel)
        )
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS ix_messages_queued_run_channel_id
            ON campaign.messages (campaign_run_id, channel, id) WHERE status = 'QUEUED'
    """)
    op.execute("""
        INSERT INTO campaign.dispatch_feeds (campaign_run_id, channel, cursor_id, released, exhausted_at,
                                            checkpoints)
        SELECT m.campaign_run_id, m.channel, max(m.id), count(*), now(),
               jsonb_build_array(jsonb_build_array(EXTRACT(EPOCH FROM now())::float8, max(m.id)))
        FROM campaign.messages m JOIN campaign.campaign_runs r ON r.id = m.campaign_run_id
        WHERE r.status IN ('RUNNING', 'PAUSED')
        GROUP BY 1, 2
        ON CONFLICT DO NOTHING
    """)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS campaign.ix_messages_queued_run_channel_id")
    op.execute("DROP TABLE IF EXISTS campaign.dispatch_feeds")
