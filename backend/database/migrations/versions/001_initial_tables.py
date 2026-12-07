"""initial tables

Revision ID: 001_initial_tables
Revises: 
Create Date: 2026-11-25 12:00:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = '001_initial_tables'
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'websites',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('website_name', sa.String(255), nullable=False),
        sa.Column('domain', sa.String(255), nullable=False),
        sa.Column('public_website_id', sa.String(64), nullable=False),
        sa.Column('widget_title', sa.String(255), server_default='AI Assistant', nullable=False),
        sa.Column('welcome_message', sa.Text(), server_default='Hello! How can I help you today?', nullable=False),
        sa.Column('primary_color', sa.String(32), server_default='#4F46E5', nullable=False),
        sa.Column('position', sa.String(16), server_default='right', nullable=False),
        sa.Column('status', sa.String(32), server_default='active', nullable=False),
        sa.Column('system_prompt_override', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index('ix_websites_public_website_id', 'websites', ['public_website_id'], unique=True)

    op.create_table(
        'website_sources',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('website_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('websites.id', ondelete='CASCADE'), nullable=False),
        sa.Column('source_type', sa.String(32), nullable=False),
        sa.Column('source_reference', sa.String(1024), nullable=False),
        sa.Column('document_name', sa.String(255), nullable=True),
        sa.Column('content_hash', sa.String(64), nullable=True),
        sa.Column('total_chunks', sa.Integer(), server_default='0', nullable=False),
        sa.Column('status', sa.String(32), server_default='pending', nullable=False),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.Column('meta_info', sa.JSON(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index('ix_website_sources_website_id', 'website_sources', ['website_id'])
    op.create_index('ix_website_sources_content_hash', 'website_sources', ['content_hash'])
    op.create_index('idx_website_sources_tenant', 'website_sources', ['website_id', 'status'])

    op.create_table(
        'conversations',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('website_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('websites.id', ondelete='CASCADE'), nullable=False),
        sa.Column('session_id', sa.String(128), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index('ix_conversations_website_id', 'conversations', ['website_id'])
    op.create_index('ix_conversations_session_id', 'conversations', ['session_id'])
    op.create_index('idx_conv_website_session', 'conversations', ['website_id', 'session_id'], unique=True)

    op.create_table(
        'messages',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('conversation_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('conversations.id', ondelete='CASCADE'), nullable=False),
        sa.Column('role', sa.String(32), nullable=False),
        sa.Column('content', sa.Text(), nullable=False),
        sa.Column('sources', sa.JSON(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index('ix_messages_conversation_id', 'messages', ['conversation_id'])


def downgrade() -> None:
    op.drop_table('messages')
    op.drop_table('conversations')
    op.drop_table('website_sources')
    op.drop_table('websites')
