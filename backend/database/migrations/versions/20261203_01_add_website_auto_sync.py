"""Add automatic weekly website content sync columns and website_pages table.

Revision ID: 20261203_01
Revises: 20261202_01
Create Date: 2026-12-03

Strictly additive and backward-compatible:
- Adds nullable/defaulted sync columns to websites (sync_enabled defaults to False).
- Creates website_pages table with unique constraint on (website_id, normalized_url).
- Enables weekly sync (168h) ONLY for the XylusThemes website UUID (43f3a581-ba90-4e9a-90ba-0298c97bf95f).
- Preserves all existing tables, rows, website IDs, and public_website_ids.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20261203_01"
down_revision = "20261202_01"
branch_labels = None
depends_on = None

XYLUSTHEMES_UUID = "43f3a581-ba90-4e9a-90ba-0298c97bf95f"


def upgrade() -> None:
    op.add_column("websites", sa.Column("sync_enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.add_column("websites", sa.Column("sync_interval_hours", sa.Integer(), nullable=False, server_default=sa.text("168")))
    op.add_column("websites", sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("websites", sa.Column("next_sync_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("websites", sa.Column("last_sync_summary", sa.JSON(), nullable=True))
    op.add_column("websites", sa.Column("sync_status", sa.String(32), nullable=False, server_default=sa.text("'idle'")))

    op.create_table(
        "website_pages",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("website_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("websites.id", ondelete="CASCADE"), nullable=False),
        sa.Column("normalized_url", sa.String(1024), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=True),
        sa.Column("etag", sa.String(255), nullable=True),
        sa.Column("last_modified", sa.String(255), nullable=True),
        sa.Column("last_http_status", sa.Integer(), nullable=True),
        sa.Column("consecutive_404_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("page_status", sa.String(32), nullable=False, server_default=sa.text("'active'")),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_website_pages_website_id", "website_pages", ["website_id"])
    op.create_index("uq_website_pages_website_url", "website_pages", ["website_id", "normalized_url"], unique=True)
    op.create_index("idx_website_pages_status", "website_pages", ["website_id", "page_status"])

    # Enable weekly sync (168h) ONLY for XylusThemes; all other websites remain disabled
    op.execute(
        sa.text(
            "UPDATE websites "
            "SET sync_enabled = true, sync_interval_hours = 168, sync_status = 'idle', "
            "next_sync_at = NOW() + INTERVAL '168 hours' "
            "WHERE id = CAST(:wid AS uuid)"
        ).bindparams(wid=XYLUSTHEMES_UUID)
    )


def downgrade() -> None:
    op.drop_index("idx_website_pages_status", table_name="website_pages")
    op.drop_index("uq_website_pages_website_url", table_name="website_pages")
    op.drop_index("ix_website_pages_website_id", table_name="website_pages")
    op.drop_table("website_pages")
    op.drop_column("websites", "sync_status")
    op.drop_column("websites", "last_sync_summary")
    op.drop_column("websites", "next_sync_at")
    op.drop_column("websites", "last_synced_at")
    op.drop_column("websites", "sync_interval_hours")
    op.drop_column("websites", "sync_enabled")
