"""Add customers table, ai_token_usage table, and nullable websites.customer_id FK.

Revision ID: 20261202_01
Revises: None
Create Date: 2026-12-02

Strictly additive and backward-compatible:
- Preserves all existing websites, public_website_ids, conversations, and messages.
- websites.customer_id is nullable (existing legacy websites remain unassigned until explicitly associated).
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20261202_01"
down_revision = "003_add_persona_and_business_rules"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "customers",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("email", sa.String(255), nullable=False, unique=True),
        sa.Column("password_hash", sa.String(512), nullable=False),
        sa.Column("full_name", sa.String(255), nullable=False, server_default=""),
        sa.Column("company_name", sa.String(255), nullable=False, server_default=""),
        sa.Column("status", sa.String(32), nullable=False, server_default="active"),
        sa.Column("email_verified", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("verification_token", sa.String(128), nullable=True),
        sa.Column("password_reset_token", sa.String(128), nullable=True),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_customers_email", "customers", ["email"], unique=True)

    op.add_column(
        "websites",
        sa.Column("customer_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_websites_customer_id",
        "websites",
        "customers",
        ["customer_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_websites_customer_id", "websites", ["customer_id"])

    op.create_table(
        "ai_token_usage",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("request_id", sa.String(128), nullable=True, unique=True),
        sa.Column("customer_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("customers.id", ondelete="SET NULL"), nullable=True),
        sa.Column("website_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("websites.id", ondelete="CASCADE"), nullable=False),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("conversations.id", ondelete="SET NULL"), nullable=True),
        sa.Column("model_name", sa.String(128), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("total_tokens", sa.Integer(), nullable=True),
        sa.Column("usage_available", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("request_status", sa.String(32), nullable=False, server_default="success"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("idx_ai_token_usage_website_created", "ai_token_usage", ["website_id", "created_at"])
    op.create_index("idx_ai_token_usage_customer_created", "ai_token_usage", ["customer_id", "created_at"])


def downgrade() -> None:
    op.drop_index("idx_ai_token_usage_customer_created", table_name="ai_token_usage")
    op.drop_index("idx_ai_token_usage_website_created", table_name="ai_token_usage")
    op.drop_table("ai_token_usage")
    op.drop_index("ix_websites_customer_id", table_name="websites")
    op.drop_constraint("fk_websites_customer_id", "websites", type_="foreignkey")
    op.drop_column("websites", "customer_id")
    op.drop_index("ix_customers_email", table_name="customers")
    op.drop_table("customers")
