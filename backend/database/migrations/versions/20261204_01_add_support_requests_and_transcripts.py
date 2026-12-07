"""Add support_requests, email_outbox, and conversation transcript finalization fields.

Revision ID: 20261204_01
Revises: 20261203_01
Create Date: 2026-12-04
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20261204_01"
down_revision = "20261203_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. Additive transcript finalization columns on conversations (idempotent)
    op.execute("ALTER TABLE conversations ADD COLUMN IF NOT EXISTS customer_name VARCHAR(255)")
    op.execute("ALTER TABLE conversations ADD COLUMN IF NOT EXISTS customer_email VARCHAR(320)")
    op.execute("ALTER TABLE conversations ADD COLUMN IF NOT EXISTS transcript_status VARCHAR(32) NOT NULL DEFAULT 'active'")
    op.execute("ALTER TABLE conversations ADD COLUMN IF NOT EXISTS transcript_scheduled_at TIMESTAMPTZ")
    op.execute("ALTER TABLE conversations ADD COLUMN IF NOT EXISTS transcript_finalized_at TIMESTAMPTZ")
    op.execute("ALTER TABLE conversations ADD COLUMN IF NOT EXISTS last_activity_at TIMESTAMPTZ DEFAULT now()")
    op.execute("CREATE INDEX IF NOT EXISTS idx_conv_transcript_status_sched ON conversations (transcript_status, transcript_scheduled_at)")

    # 2. Additive support_requests table (idempotent if init_db_sync created it)
    op.execute("""
        CREATE TABLE IF NOT EXISTS support_requests (
            id UUID PRIMARY KEY,
            reference_id VARCHAR(32) NOT NULL UNIQUE,
            website_id UUID NOT NULL REFERENCES websites(id) ON DELETE CASCADE,
            conversation_id UUID REFERENCES conversations(id) ON DELETE SET NULL,
            session_id VARCHAR(128) NOT NULL,
            visitor_id VARCHAR(128),
            customer_name VARCHAR(255) NOT NULL,
            customer_email VARCHAR(320) NOT NULL,
            plugin_name VARCHAR(255) NOT NULL,
            subject VARCHAR(255) NOT NULL,
            description TEXT NOT NULL,
            status VARCHAR(32) NOT NULL DEFAULT 'open',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS ix_support_requests_reference_id ON support_requests (reference_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_support_requests_website_id ON support_requests (website_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_support_requests_session_id ON support_requests (session_id)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_support_requests_tenant_status ON support_requests (website_id, status)")

    # 3. Additive email_outbox table (idempotent)
    op.execute("""
        CREATE TABLE IF NOT EXISTS email_outbox (
            id UUID PRIMARY KEY,
            idempotency_key VARCHAR(255) NOT NULL UNIQUE,
            website_id UUID NOT NULL REFERENCES websites(id) ON DELETE CASCADE,
            conversation_id UUID,
            support_request_id UUID,
            email_type VARCHAR(64) NOT NULL,
            recipient_email VARCHAR(320) NOT NULL,
            subject VARCHAR(500) NOT NULL,
            html_body TEXT NOT NULL,
            text_body TEXT NOT NULL,
            status VARCHAR(32) NOT NULL DEFAULT 'pending',
            attempts INTEGER NOT NULL DEFAULT 0,
            max_attempts INTEGER NOT NULL DEFAULT 5,
            next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            last_error TEXT,
            sent_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS ix_email_outbox_idempotency_key ON email_outbox (idempotency_key)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_email_outbox_website_id ON email_outbox (website_id)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_email_outbox_status_next ON email_outbox (status, next_attempt_at)")


def downgrade() -> None:
    op.drop_table("email_outbox")
    op.drop_table("support_requests")
    op.drop_index("idx_conv_transcript_status_sched", table_name="conversations")
    op.drop_column("conversations", "last_activity_at")
    op.drop_column("conversations", "transcript_finalized_at")
    op.drop_column("conversations", "transcript_scheduled_at")
    op.drop_column("conversations", "transcript_status")
    op.drop_column("conversations", "customer_email")
    op.drop_column("conversations", "customer_name")
