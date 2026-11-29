"""Video publishing models: projects, images, videos, YouTube channels, scheduled posts."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON, BigInteger, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.models.identity import uid, utcnow


class YouTubeChannel(Base):
    """A YouTube channel connected through Google OAuth. Refresh token is encrypted."""

    __tablename__ = "youtube_channels"
    __table_args__ = (UniqueConstraint("workspace_id", "channel_id", name="uq_ws_yt_channel"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    workspace_id: Mapped[str] = mapped_column(String(32), ForeignKey("workspaces.id"), index=True)
    channel_id: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(300), default="")
    thumbnail_url: Mapped[str] = mapped_column(String(500), default="")
    refresh_token_encrypted: Mapped[str] = mapped_column(Text, default="")
    scopes: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="connected")  # connected | reauth_required
    connected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=utcnow())


class PublishingProject(Base):
    """A product project: product details + images from different angles."""

    __tablename__ = "publishing_projects"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    workspace_id: Mapped[str] = mapped_column(String(32), ForeignKey("workspaces.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    product_name: Mapped[str] = mapped_column(String(200), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    category: Mapped[str] = mapped_column(String(120), default="")
    product_url: Mapped[str] = mapped_column(String(500), default="")
    tags: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=utcnow())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=utcnow(), onupdate=utcnow())


class ProjectImage(Base):
    __tablename__ = "project_images"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    project_id: Mapped[str] = mapped_column(String(32), ForeignKey("publishing_projects.id"), index=True)
    workspace_id: Mapped[str] = mapped_column(String(32), index=True)
    object_key: Mapped[str] = mapped_column(String(500))
    filename: Mapped[str] = mapped_column(String(300), default="")
    content_type: Mapped[str] = mapped_column(String(60), default="image/jpeg")
    size_bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    angle: Mapped[str] = mapped_column(String(60), default="")
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=utcnow())


class VideoAsset(Base):
    """A video file stored in R2 (uploaded by the user or generated from project images)."""

    __tablename__ = "video_assets"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    workspace_id: Mapped[str] = mapped_column(String(32), ForeignKey("workspaces.id"), index=True)
    project_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("publishing_projects.id", ondelete="SET NULL"), nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(200), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    tags: Mapped[list] = mapped_column(JSON, default=list)
    privacy: Mapped[str] = mapped_column(String(12), default="public")
    category_id: Mapped[str] = mapped_column(String(4), default="22")
    source: Mapped[str] = mapped_column(String(12), default="upload")  # upload | generated
    status: Mapped[str] = mapped_column(String(12), default="uploading", index=True)
    error: Mapped[str] = mapped_column(Text, default="")
    object_key: Mapped[str] = mapped_column(String(500), default="")
    thumb_key: Mapped[str] = mapped_column(String(500), default="")
    filename: Mapped[str] = mapped_column(String(300), default="")
    content_type: Mapped[str] = mapped_column(String(60), default="video/mp4")
    size_bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=utcnow())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=utcnow(), onupdate=utcnow())


class ScheduledPost(Base):
    """One scheduled YouTube publication.

    status: scheduled -> processing -> published | failed | (cancelled)
    scheduled_at is what the user chose; run_at is the effective trigger time
    (pushed forward on automatic retries).
    """

    __tablename__ = "scheduled_posts"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    workspace_id: Mapped[str] = mapped_column(String(32), ForeignKey("workspaces.id"), index=True)
    video_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("video_assets.id", ondelete="SET NULL"), nullable=True, index=True)
    channel_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("youtube_channels.id", ondelete="SET NULL"), nullable=True, index=True)
    channel_title: Mapped[str] = mapped_column(String(300), default="")
    title: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(Text, default="")
    tags: Mapped[list] = mapped_column(JSON, default=list)
    privacy: Mapped[str] = mapped_column(String(12), default="public")
    category_id: Mapped[str] = mapped_column(String(4), default="22")
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    status: Mapped[str] = mapped_column(String(16), default="scheduled", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str] = mapped_column(Text, default="")
    warning: Mapped[str] = mapped_column(Text, default="")
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    youtube_video_id: Mapped[str] = mapped_column(String(32), default="")
    youtube_url: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=utcnow())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=utcnow(), onupdate=utcnow())
