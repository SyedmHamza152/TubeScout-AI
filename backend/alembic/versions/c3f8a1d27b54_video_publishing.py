"""video publishing: projects, images, videos, YouTube channels, scheduled posts

Revision ID: c3f8a1d27b54
Revises: b7e2c4a91d06
Create Date: 2026-11-28 00:00:00.000000
"""
from alembic import op
import sqlalchemy as sa


revision = 'c3f8a1d27b54'
down_revision = 'b7e2c4a91d06'
branch_labels = None
depends_on = None


def _ts(name, nullable=False, default=True):
    return sa.Column(name, sa.DateTime(timezone=True),
                     server_default=sa.func.now() if default else None, nullable=nullable)


def upgrade() -> None:
    op.create_table(
        'youtube_channels',
        sa.Column('id', sa.String(32), primary_key=True),
        sa.Column('workspace_id', sa.String(32), sa.ForeignKey('workspaces.id'), nullable=False),
        sa.Column('channel_id', sa.String(64), nullable=False),
        sa.Column('title', sa.String(300), nullable=False, server_default=''),
        sa.Column('thumbnail_url', sa.String(500), nullable=False, server_default=''),
        sa.Column('refresh_token_encrypted', sa.Text, nullable=False, server_default=''),
        sa.Column('scopes', sa.Text, nullable=False, server_default=''),
        sa.Column('status', sa.String(20), nullable=False, server_default='connected'),
        _ts('connected_at'),
        sa.UniqueConstraint('workspace_id', 'channel_id', name='uq_ws_yt_channel'),
    )
    op.create_index('ix_youtube_channels_workspace_id', 'youtube_channels', ['workspace_id'])

    op.create_table(
        'publishing_projects',
        sa.Column('id', sa.String(32), primary_key=True),
        sa.Column('workspace_id', sa.String(32), sa.ForeignKey('workspaces.id'), nullable=False),
        sa.Column('name', sa.String(200), nullable=False),
        sa.Column('product_name', sa.String(200), nullable=False, server_default=''),
        sa.Column('description', sa.Text, nullable=False, server_default=''),
        sa.Column('category', sa.String(120), nullable=False, server_default=''),
        sa.Column('product_url', sa.String(500), nullable=False, server_default=''),
        sa.Column('tags', sa.JSON, nullable=False),
        _ts('created_at'),
        _ts('updated_at'),
    )
    op.create_index('ix_publishing_projects_workspace_id', 'publishing_projects', ['workspace_id'])

    op.create_table(
        'project_images',
        sa.Column('id', sa.String(32), primary_key=True),
        sa.Column('project_id', sa.String(32), sa.ForeignKey('publishing_projects.id'), nullable=False),
        sa.Column('workspace_id', sa.String(32), nullable=False),
        sa.Column('object_key', sa.String(500), nullable=False),
        sa.Column('filename', sa.String(300), nullable=False, server_default=''),
        sa.Column('content_type', sa.String(60), nullable=False, server_default='image/jpeg'),
        sa.Column('size_bytes', sa.BigInteger, nullable=False, server_default='0'),
        sa.Column('angle', sa.String(60), nullable=False, server_default=''),
        sa.Column('position', sa.Integer, nullable=False, server_default='0'),
        _ts('created_at'),
    )
    op.create_index('ix_project_images_project_id', 'project_images', ['project_id'])
    op.create_index('ix_project_images_workspace_id', 'project_images', ['workspace_id'])

    op.create_table(
        'video_assets',
        sa.Column('id', sa.String(32), primary_key=True),
        sa.Column('workspace_id', sa.String(32), sa.ForeignKey('workspaces.id'), nullable=False),
        sa.Column('project_id', sa.String(32),
                  sa.ForeignKey('publishing_projects.id', ondelete='SET NULL'), nullable=True),
        sa.Column('title', sa.String(200), nullable=False, server_default=''),
        sa.Column('description', sa.Text, nullable=False, server_default=''),
        sa.Column('tags', sa.JSON, nullable=False),
        sa.Column('privacy', sa.String(12), nullable=False, server_default='public'),
        sa.Column('category_id', sa.String(4), nullable=False, server_default='22'),
        sa.Column('source', sa.String(12), nullable=False, server_default='upload'),
        sa.Column('status', sa.String(12), nullable=False, server_default='uploading'),
        sa.Column('error', sa.Text, nullable=False, server_default=''),
        sa.Column('object_key', sa.String(500), nullable=False, server_default=''),
        sa.Column('thumb_key', sa.String(500), nullable=False, server_default=''),
        sa.Column('filename', sa.String(300), nullable=False, server_default=''),
        sa.Column('content_type', sa.String(60), nullable=False, server_default='video/mp4'),
        sa.Column('size_bytes', sa.BigInteger, nullable=False, server_default='0'),
        sa.Column('duration_seconds', sa.Float, nullable=True),
        _ts('created_at'),
        _ts('updated_at'),
    )
    op.create_index('ix_video_assets_workspace_id', 'video_assets', ['workspace_id'])
    op.create_index('ix_video_assets_project_id', 'video_assets', ['project_id'])
    op.create_index('ix_video_assets_status', 'video_assets', ['status'])

    op.create_table(
        'scheduled_posts',
        sa.Column('id', sa.String(32), primary_key=True),
        sa.Column('workspace_id', sa.String(32), sa.ForeignKey('workspaces.id'), nullable=False),
        sa.Column('video_id', sa.String(32),
                  sa.ForeignKey('video_assets.id', ondelete='SET NULL'), nullable=True),
        sa.Column('channel_id', sa.String(32),
                  sa.ForeignKey('youtube_channels.id', ondelete='SET NULL'), nullable=True),
        sa.Column('channel_title', sa.String(300), nullable=False, server_default=''),
        sa.Column('title', sa.String(100), nullable=False),
        sa.Column('description', sa.Text, nullable=False, server_default=''),
        sa.Column('tags', sa.JSON, nullable=False),
        sa.Column('privacy', sa.String(12), nullable=False, server_default='public'),
        sa.Column('category_id', sa.String(4), nullable=False, server_default='22'),
        sa.Column('scheduled_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('run_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('status', sa.String(16), nullable=False, server_default='scheduled'),
        sa.Column('attempts', sa.Integer, nullable=False, server_default='0'),
        sa.Column('error', sa.Text, nullable=False, server_default=''),
        sa.Column('warning', sa.Text, nullable=False, server_default=''),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('published_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('youtube_video_id', sa.String(32), nullable=False, server_default=''),
        sa.Column('youtube_url', sa.String(200), nullable=False, server_default=''),
        _ts('created_at'),
        _ts('updated_at'),
    )
    op.create_index('ix_scheduled_posts_workspace_id', 'scheduled_posts', ['workspace_id'])
    op.create_index('ix_scheduled_posts_video_id', 'scheduled_posts', ['video_id'])
    op.create_index('ix_scheduled_posts_channel_id', 'scheduled_posts', ['channel_id'])
    op.create_index('ix_scheduled_posts_run_at', 'scheduled_posts', ['run_at'])
    op.create_index('ix_scheduled_posts_status', 'scheduled_posts', ['status'])


def downgrade() -> None:
    for t in ('scheduled_posts', 'video_assets', 'project_images', 'publishing_projects', 'youtube_channels'):
        op.drop_table(t)
