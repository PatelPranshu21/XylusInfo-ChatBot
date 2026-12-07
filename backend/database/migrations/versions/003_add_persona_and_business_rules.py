"""add persona and business_rules to websites table

Revision ID: 003_add_persona_and_business_rules
Revises: 002_add_website_url_and_crawl_jobs
Create Date: 2026-11-27 10:00:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = '003_add_persona_and_business_rules'
down_revision: Union[str, None] = '002_add_website_url_and_crawl_jobs'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('websites', sa.Column('industry', sa.String(128), server_default='General', nullable=True))
    op.add_column('websites', sa.Column('chatbot_purpose', sa.String(255), server_default='Customer Support & Product Guidance', nullable=True))
    op.add_column('websites', sa.Column('response_tone', sa.String(64), server_default='Professional, friendly, and helpful', nullable=True))
    op.add_column('websites', sa.Column('escalation_contact', sa.String(255), nullable=True))
    op.add_column('websites', sa.Column('business_rules', sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column('websites', 'business_rules')
    op.drop_column('websites', 'escalation_contact')
    op.drop_column('websites', 'response_tone')
    op.drop_column('websites', 'chatbot_purpose')
    op.drop_column('websites', 'industry')
