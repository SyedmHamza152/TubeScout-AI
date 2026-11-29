"""Background publisher (flow steps 5-6).

An APScheduler job polls for due posts every PUBLISHER_POLL_SECONDS. Posts are
claimed with SELECT ... FOR UPDATE SKIP LOCKED, so several API workers can run
the scheduler at once without publishing the same video twice.

Failure handling: temporary errors (network, YouTube 5xx) are retried with
exponential back-off up to PUBLISH_MAX_ATTEMPTS; permanent errors (quota,
revoked access, missing file) fail immediately and show the reason on the dashboard.
Posts that were due while the server was offline are published on the next poll.
"""
from __future__ import annotations

import logging
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select

from app.core.config import settings
from app.core.db import SessionLocal
from app.models.publishing import ScheduledPost, VideoAsset, YouTubeChannel
from app.publishing import youtube as yt
from app.publishing.storage import get_storage

logger = logging.getLogger(__name__)

STUCK_AFTER = timedelta(minutes=90)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _claim(db, limit: int = 3) -> list[str]:
    now = _now()
    rows = db.execute(
        select(ScheduledPost)
        .where(ScheduledPost.status == "scheduled", ScheduledPost.run_at <= now)
        .order_by(ScheduledPost.run_at.asc())
        .limit(limit)
        .with_for_update(skip_locked=True)
    ).scalars().all()
    for r in rows:
        r.status = "processing"
        r.started_at = now
        r.attempts = (r.attempts or 0) + 1
    db.commit()
    return [r.id for r in rows]


def _recover_stuck(db) -> None:
    """A worker that died mid-upload leaves posts in 'processing'; retry or fail them."""
    cutoff = _now() - STUCK_AFTER
    stuck = db.execute(
        select(ScheduledPost).where(ScheduledPost.status == "processing",
                                    ScheduledPost.started_at < cutoff)
        .with_for_update(skip_locked=True)
    ).scalars().all()
    for p in stuck:
        _fail(p, "The publisher stopped while uploading this video.", retryable=True)
    if stuck:
        db.commit()


def _fail(post: ScheduledPost, message: str, retryable: bool) -> None:
    if retryable and (post.attempts or 0) < settings.PUBLISH_MAX_ATTEMPTS:
        delay = timedelta(minutes=5 * 2 ** max(0, (post.attempts or 1) - 1))
        post.status = "scheduled"
        post.run_at = _now() + delay
        post.error = f"{message} Retry {post.attempts}/{settings.PUBLISH_MAX_ATTEMPTS - 1} scheduled."
    else:
        post.status = "failed"
        post.error = message
    logger.warning("post %s: %s -> %s", post.id, message, post.status)


def _recover_generating(db) -> None:
    """A worker that died mid-render leaves videos in 'generating'; fail them so users can retry."""
    cutoff = _now() - timedelta(minutes=30)
    stuck = db.execute(
        select(VideoAsset).where(VideoAsset.status == "generating",
                                 VideoAsset.created_at < cutoff)
    ).scalars().all()
    for v in stuck:
        v.status = "failed"
        v.error = "Video generation was interrupted (server restarted or timed out). Try again."
    if stuck:
        db.commit()


def _publish(db, post: ScheduledPost) -> None:
    video = db.get(VideoAsset, post.video_id) if post.video_id else None
    if video is None or video.status != "ready" or not video.object_key:
        raise yt.PublishError("The video file is no longer available.", retryable=False)
    channel = db.get(YouTubeChannel, post.channel_id) if post.channel_id else None
    if channel is None:
        raise yt.PublishError("The YouTube channel was disconnected.", retryable=False)
    if channel.status != "connected":
        raise yt.ReauthRequired("The YouTube channel needs to be reconnected.")

    storage = get_storage()
    ext = Path(video.filename or "video.mp4").suffix or ".mp4"
    with tempfile.TemporaryDirectory(prefix="tubescout_pub_") as tmp:
        video_path = str(Path(tmp) / f"video{ext}")
        storage.download_to(video.object_key, video_path)
        thumb_path = None
        if video.thumb_key:
            try:
                thumb_path = str(Path(tmp) / ("thumb" + (Path(video.thumb_key).suffix or ".jpg")))
                storage.download_to(video.thumb_key, thumb_path)
            except Exception:
                thumb_path = None
        token = yt.access_token_for(channel)
        video_id, warning = yt.upload_video(
            token, file_path=video_path, content_type=video.content_type,
            title=post.title, description=post.description, tags=post.tags or [],
            privacy=post.privacy, category_id=post.category_id, thumb_path=thumb_path)

    post.status = "published"
    post.youtube_video_id = video_id
    post.youtube_url = f"https://www.youtube.com/watch?v={video_id}"
    post.published_at = _now()
    post.warning = warning
    post.error = ""


def publish_post(post_id: str) -> None:
    with SessionLocal() as db:
        post = db.get(ScheduledPost, post_id)
        if post is None or post.status != "processing":
            return
        try:
            _publish(db, post)
        except yt.ReauthRequired as exc:
            ch = db.get(YouTubeChannel, post.channel_id) if post.channel_id else None
            if ch is not None:
                ch.status = "reauth_required"
            _fail(post, str(exc), retryable=False)
        except yt.PublishError as exc:
            _fail(post, str(exc), retryable=exc.retryable)
        except Exception as exc:  # noqa: BLE001
            logger.exception("unexpected publish failure for %s", post_id)
            _fail(post, f"Unexpected error: {str(exc)[:200]}", retryable=True)
        db.commit()


def poll_due_posts() -> None:
    try:
        with SessionLocal() as db:
            _recover_stuck(db)
            _recover_generating(db)
            ids = _claim(db)
        for pid in ids:
            publish_post(pid)
    except Exception:
        logger.exception("publisher poll failed")
