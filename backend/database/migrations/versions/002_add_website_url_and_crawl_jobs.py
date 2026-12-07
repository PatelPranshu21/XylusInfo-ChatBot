"""add website_url and crawl_jobs table

Revision ID: 002_add_website_url_and_crawl_jobs
Revises: 001_initial_tables
Create Date: 2026-11-25 18:10:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = '002_add_website_url_and_crawl_jobs'
down_revision: Union[str, None] = '001_initial_tables'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Add website_url column to websites table
    op.add_column('websites', sa.Column('website_url', sa.String(1024), nullable=True))

    # 2. Create crawl_jobs table
    op.create_table(
        'crawl_jobs',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('website_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('websites.id', ondelete='CASCADE'), nullable=False),
        sa.Column('website_url', sa.String(1024), nullable=False),
        sa.Column('status', sa.String(32), server_default='pending', nullable=False),
        sa.Column('pages_discovered', sa.Integer(), server_default='0', nullable=False),
        sa.Column('pages_crawled', sa.Integer(), server_default='0', nullable=False),
        sa.Column('pages_failed', sa.Integer(), server_default='0', nullable=False),
        sa.Column('total_chunks', sa.Integer(), server_default='0', nullable=False),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index('ix_crawl_jobs_website_id', 'crawl_jobs', ['website_id'])
    op.create_index('idx_crawl_jobs_website_status', 'crawl_jobs', ['website_id', 'status'])


def downgrade() -> None:
    op.drop_table('crawl_jobs')
    op.drop_column('websites', 'website_url')
