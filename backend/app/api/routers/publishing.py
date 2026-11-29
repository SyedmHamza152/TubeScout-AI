"""Product video publishing API.

Flow: projects (product details + images) -> optional auto-generated promo video or
user-uploaded video (stored in Cloudflare R2) -> schedule -> background publisher
uploads to the connected YouTube channel -> dashboard shows status + YouTube link.

Every query is scoped to the caller's workspace.
"""
from __future__ import annotations

import logging
import mimetypes
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from fastapi import (
    APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, Request, UploadFile,
)
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.db import get_db
from app.core.deps import get_current_user, get_workspace
from app.core.security import encrypt_secret
from app.models.identity import AuditLog, User, Workspace
from app.models.publishing import (
    ProjectImage, PublishingProject, ScheduledPost, VideoAsset, YouTubeChannel,
)
from app.publishing import slideshow
from app.publishing import youtube as yt
from app.publishing.storage import (
    LocalStorage, StorageError, get_storage, resolve_local_token, safe_filename,
)
from app.publishing.validation import (
    VIDEO_EXT, clean_category, clean_description, clean_privacy, clean_tags, clean_title,
    require_future, sniff_image, sniff_video_ok,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/publishing", tags=["publishing"])

STATUSES = ["scheduled", "processing", "published", "failed", "cancelled"]
MAX_IMAGES_PER_PROJECT = 20


# ------------------------------------------------------------------ helpers
def iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def _storage():
    try:
        return get_storage()
    except StorageError as exc:
        raise HTTPException(503, str(exc)) from exc


def _owned(db: Session, model, obj_id: str, ws: Workspace, label: str):
    obj = db.get(model, obj_id)
    if obj is None or obj.workspace_id != ws.id:
        raise HTTPException(404, f"{label} not found.")
    return obj


def _audit(db: Session, ws: Workspace, user: User, action: str, detail: dict) -> None:
    db.add(AuditLog(workspace_id=ws.id, user_id=user.id, action=action, detail=detail))


def _image_dict(img: ProjectImage, storage) -> dict:
    return {"id": img.id, "filename": img.filename, "angle": img.angle, "position": img.position,
            "size_bytes": img.size_bytes, "url": storage.presign_get(img.object_key)}


def _project_dict(db: Session, p: PublishingProject, storage, with_images: bool = True) -> dict:
    images = db.execute(
        select(ProjectImage).where(ProjectImage.project_id == p.id)
        .order_by(ProjectImage.position.asc(), ProjectImage.created_at.asc())
    ).scalars().all()
    video_count = db.execute(
        select(func.count()).select_from(VideoAsset).where(VideoAsset.project_id == p.id)).scalar_one()
    return {
        "id": p.id, "name": p.name, "product_name": p.product_name, "description": p.description,
        "category": p.category, "product_url": p.product_url, "tags": p.tags or [],
        "image_count": len(images), "video_count": video_count,
        "created_at": iso(p.created_at),
        "images": [_image_dict(i, storage) for i in images] if with_images else [],
    }


def _video_dict(v: VideoAsset, storage) -> dict:
    ready = v.status == "ready" and bool(v.object_key)
    return {
        "id": v.id, "project_id": v.project_id, "title": v.title, "description": v.description,
        "tags": v.tags or [], "privacy": v.privacy, "category_id": v.category_id,
        "source": v.source, "status": v.status, "error": v.error, "filename": v.filename,
        "size_bytes": v.size_bytes, "duration_seconds": v.duration_seconds,
        "preview_url": storage.presign_get(v.object_key) if ready else None,
        "thumbnail_url": storage.presign_get(v.thumb_key) if v.thumb_key else None,
        "created_at": iso(v.created_at),
    }


def _post_dict(p: ScheduledPost, video: VideoAsset | None = None) -> dict:
    return {
        "id": p.id, "video_id": p.video_id, "channel_id": p.channel_id,
        "channel_title": p.channel_title, "title": p.title, "description": p.description,
        "tags": p.tags or [], "privacy": p.privacy, "category_id": p.category_id,
        "scheduled_at": iso(p.scheduled_at), "run_at": iso(p.run_at), "status": p.status,
        "attempts": p.attempts, "error": p.error, "warning": p.warning,
        "published_at": iso(p.published_at), "youtube_video_id": p.youtube_video_id,
        "youtube_url": p.youtube_url, "video_filename": video.filename if video else None,
        "created_at": iso(p.created_at),
    }


def _channel_dict(c: YouTubeChannel) -> dict:
    return {"id": c.id, "channel_id": c.channel_id, "title": c.title,
            "thumbnail_url": c.thumbnail_url, "status": c.status, "connected_at": iso(c.connected_at)}


async def _read_limited(file: UploadFile, limit: int) -> bytes:
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"{file.filename or 'File'} is larger than {limit // (1024 * 1024)} MB.")
    return data


# ------------------------------------------------------------------ overview
@router.get("/overview")
def overview(user: User = Depends(get_current_user), ws: Workspace = Depends(get_workspace),
             db: Session = Depends(get_db)):
    rows = db.execute(
        select(ScheduledPost.status, func.count()).where(ScheduledPost.workspace_id == ws.id)
        .group_by(ScheduledPost.status)).all()
    counts = {s: 0 for s in STATUSES}
    counts.update({s: n for s, n in rows})
    n_videos = db.execute(select(func.count()).select_from(VideoAsset)
                          .where(VideoAsset.workspace_id == ws.id)).scalar_one()
    n_projects = db.execute(select(func.count()).select_from(PublishingProject)
                            .where(PublishingProject.workspace_id == ws.id)).scalar_one()
    n_channels = db.execute(select(func.count()).select_from(YouTubeChannel)
                            .where(YouTubeChannel.workspace_id == ws.id)).scalar_one()
    try:
        storage_name = get_storage().name
    except StorageError:
        storage_name = "unconfigured"
    return {
        "counts": counts, "videos": n_videos, "projects": n_projects, "channels": n_channels,
        "storage": storage_name, "ffmpeg": slideshow.ffmpeg_available(),
        "youtube_configured": yt.is_configured(), "publisher_enabled": settings.PUBLISHER_ENABLED,
        "max_video_mb": settings.MAX_VIDEO_MB,
    }


# ------------------------------------------------------------------ projects
class ProjectBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    product_name: str = Field(default="", max_length=200)
    description: str = Field(default="", max_length=5000)
    category: str = Field(default="", max_length=120)
    product_url: str = Field(default="", max_length=500)
    tags: list[str] = Field(default_factory=list)


def _apply_project(p: PublishingProject, b: ProjectBody) -> None:
    p.name = b.name.strip()
    p.product_name = b.product_name.strip()
    p.description = clean_description(b.description)
    p.category = b.category.strip()
    p.product_url = b.product_url.strip()
    p.tags = clean_tags(b.tags)


@router.get("/projects")
def list_projects(user: User = Depends(get_current_user), ws: Workspace = Depends(get_workspace),
                  db: Session = Depends(get_db)):
    storage = _storage()
    rows = db.execute(select(PublishingProject).where(PublishingProject.workspace_id == ws.id)
                      .order_by(PublishingProject.created_at.desc())).scalars().all()
    return {"items": [_project_dict(db, p, storage) for p in rows]}


@router.post("/projects", status_code=201)
def create_project(body: ProjectBody, user: User = Depends(get_current_user),
                   ws: Workspace = Depends(get_workspace), db: Session = Depends(get_db)):
    p = PublishingProject(workspace_id=ws.id, name="")
    _apply_project(p, body)
    db.add(p)
    _audit(db, ws, user, "publishing.project.create", {"name": p.name})
    db.commit()
    db.refresh(p)
    return _project_dict(db, p, _storage())


@router.put("/projects/{project_id}")
def update_project(project_id: str, body: ProjectBody, user: User = Depends(get_current_user),
                   ws: Workspace = Depends(get_workspace), db: Session = Depends(get_db)):
    p = _owned(db, PublishingProject, project_id, ws, "Project")
    _apply_project(p, body)
    db.commit()
    return _project_dict(db, p, _storage())


@router.delete("/projects/{project_id}")
def delete_project(project_id: str, user: User = Depends(get_current_user),
                   ws: Workspace = Depends(get_workspace), db: Session = Depends(get_db)):
    p = _owned(db, PublishingProject, project_id, ws, "Project")
    storage = _storage()
    for img in db.execute(select(ProjectImage).where(ProjectImage.project_id == p.id)).scalars():
        storage.delete(img.object_key)
        db.delete(img)
    for v in db.execute(select(VideoAsset).where(VideoAsset.project_id == p.id)).scalars():
        v.project_id = None
    _audit(db, ws, user, "publishing.project.delete", {"name": p.name})
    db.delete(p)
    db.commit()
    return {"ok": True}


@router.post("/projects/{project_id}/images", status_code=201)
async def upload_images(project_id: str, files: list[UploadFile] = File(...),
                        angles: list[str] = Form(default_factory=list),
                        user: User = Depends(get_current_user),
                        ws: Workspace = Depends(get_workspace), db: Session = Depends(get_db)):
    p = _owned(db, PublishingProject, project_id, ws, "Project")
    storage = _storage()
    existing = db.execute(select(func.count()).select_from(ProjectImage)
                          .where(ProjectImage.project_id == p.id)).scalar_one()
    if existing + len(files) > MAX_IMAGES_PER_PROJECT:
        raise HTTPException(422, f"A project can have at most {MAX_IMAGES_PER_PROJECT} images.")
    limit = settings.MAX_IMAGE_MB * 1024 * 1024
    saved: list[ProjectImage] = []
    for i, f in enumerate(files):
        data = await _read_limited(f, limit)
        kind = sniff_image(data[:16])
        if kind is None:
            raise HTTPException(422, f"{f.filename or 'File'} is not a JPG, PNG or WebP image.")
        ctype, ext = kind
        img = ProjectImage(project_id=p.id, workspace_id=ws.id, object_key="",
                           filename=safe_filename(f.filename or "", f"image.{ext}"),
                           content_type=ctype, size_bytes=len(data),
                           angle=(angles[i].strip()[:60] if i < len(angles) else ""),
                           position=existing + i)
        db.add(img)
        db.flush()
        img.object_key = f"ws/{ws.id}/projects/{p.id}/images/{img.id}.{ext}"
        storage.put_bytes(img.object_key, data, ctype)
        saved.append(img)
    db.commit()
    return {"items": [_image_dict(i, storage) for i in saved]}


@router.delete("/projects/{project_id}/images/{image_id}")
def delete_image(project_id: str, image_id: str, user: User = Depends(get_current_user),
                 ws: Workspace = Depends(get_workspace), db: Session = Depends(get_db)):
    img = _owned(db, ProjectImage, image_id, ws, "Image")
    if img.project_id != project_id:
        raise HTTPException(404, "Image not found.")
    _storage().delete(img.object_key)
    db.delete(img)
    db.commit()
    return {"ok": True}


class GenerateBody(BaseModel):
    title: str = Field(default="", max_length=100)
    seconds_per_image: float = Field(default=3.0, ge=1.5, le=10)
    aspect: str = Field(default="16:9")


@router.post("/projects/{project_id}/generate-video", status_code=202)
def generate_video(project_id: str, body: GenerateBody, background: BackgroundTasks,
                   user: User = Depends(get_current_user), ws: Workspace = Depends(get_workspace),
                   db: Session = Depends(get_db)):
    p = _owned(db, PublishingProject, project_id, ws, "Project")
    if body.aspect not in slideshow.ASPECTS:
        raise HTTPException(422, "aspect must be 16:9, 9:16 or 1:1.")
    if not slideshow.ffmpeg_available():
        raise HTTPException(503, "ffmpeg is not installed on the server. Upload a video instead.")
    n = db.execute(select(func.count()).select_from(ProjectImage)
                   .where(ProjectImage.project_id == p.id)).scalar_one()
    if n == 0:
        raise HTTPException(422, "Add at least one product image first.")
    if n > slideshow.MAX_IMAGES:
        raise HTTPException(422, f"Use at most {slideshow.MAX_IMAGES} images per video.")
    _storage()
    title = clean_title(body.title or p.product_name or p.name)
    v = VideoAsset(workspace_id=ws.id, project_id=p.id, title=title, description=p.description,
                   tags=p.tags or [], source="generated", status="generating",
                   filename="promo.mp4", content_type="video/mp4")
    db.add(v)
    _audit(db, ws, user, "publishing.video.generate", {"project": p.id, "images": n})
    db.commit()
    db.refresh(v)
    background.add_task(slideshow.run_generation, v.id, body.seconds_per_image, body.aspect)
    return _video_dict(v, _storage())


# ------------------------------------------------------------------ videos
class UploadInit(BaseModel):
    filename: str = Field(min_length=1, max_length=300)
    size_bytes: int = Field(gt=0)
    title: str = Field(default="", max_length=100)
    description: str = Field(default="", max_length=5000)
    tags: list[str] = Field(default_factory=list)
    privacy: str = "public"
    category_id: str = "22"
    project_id: str | None = None


@router.post("/videos/upload-init", status_code=201)
def video_upload_init(body: UploadInit, user: User = Depends(get_current_user),
                      ws: Workspace = Depends(get_workspace), db: Session = Depends(get_db)):
    ext = Path(body.filename).suffix.lower()
    if ext not in VIDEO_EXT:
        raise HTTPException(422, "Unsupported video type. Use MP4, MOV, M4V, WebM, MKV or AVI.")
    if body.size_bytes > settings.MAX_VIDEO_MB * 1024 * 1024:
        raise HTTPException(413, f"Video is larger than {settings.MAX_VIDEO_MB} MB.")
    if body.project_id:
        _owned(db, PublishingProject, body.project_id, ws, "Project")
    storage = _storage()
    fname = safe_filename(body.filename, f"video{ext}")
    v = VideoAsset(workspace_id=ws.id, project_id=body.project_id,
                   title=clean_title(body.title or Path(fname).stem),
                   description=clean_description(body.description), tags=clean_tags(body.tags),
                   privacy=clean_privacy(body.privacy), category_id=clean_category(body.category_id),
                   source="upload", status="uploading", filename=fname,
                   content_type=VIDEO_EXT[ext], size_bytes=body.size_bytes)
    db.add(v)
    db.flush()
    v.object_key = f"ws/{ws.id}/videos/{v.id}/{fname}"
    db.commit()
    upload = storage.presign_put(v.object_key, v.content_type)
    return {"video": _video_dict(v, storage), "upload": upload}


@router.post("/videos/{video_id}/complete")
def video_upload_complete(video_id: str, user: User = Depends(get_current_user),
                          ws: Workspace = Depends(get_workspace), db: Session = Depends(get_db)):
    v = _owned(db, VideoAsset, video_id, ws, "Video")
    storage = _storage()
    if v.status == "ready":
        return _video_dict(v, storage)
    if v.status != "uploading":
        raise HTTPException(409, "This video is not waiting for an upload.")
    size = storage.size(v.object_key)
    if size is None or size == 0:
        raise HTTPException(400, "The file was not found in storage. The upload did not finish.")
    ext = Path(v.filename).suffix.lower()
    problem = None
    if size > settings.MAX_VIDEO_MB * 1024 * 1024:
        problem = f"Video is larger than {settings.MAX_VIDEO_MB} MB."
    elif not sniff_video_ok(storage.read_head(v.object_key, 16), ext):
        problem = "The file does not look like a valid video."
    if problem:
        storage.delete(v.object_key)
        v.status = "failed"
        v.error = problem
        db.commit()
        raise HTTPException(422, problem)
    v.size_bytes = size
    v.status = "ready"
    v.error = ""
    _audit(db, ws, user, "publishing.video.upload", {"video": v.id, "bytes": size})
    db.commit()
    return _video_dict(v, storage)


@router.get("/videos")
def list_videos(user: User = Depends(get_current_user), ws: Workspace = Depends(get_workspace),
                db: Session = Depends(get_db)):
    storage = _storage()
    rows = db.execute(select(VideoAsset).where(VideoAsset.workspace_id == ws.id)
                      .order_by(VideoAsset.created_at.desc())).scalars().all()
    return {"items": [_video_dict(v, storage) for v in rows]}


@router.get("/videos/{video_id}")
def get_video(video_id: str, user: User = Depends(get_current_user),
              ws: Workspace = Depends(get_workspace), db: Session = Depends(get_db)):
    return _video_dict(_owned(db, VideoAsset, video_id, ws, "Video"), _storage())


class VideoUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=100)
    description: str | None = Field(default=None, max_length=5000)
    tags: list[str] | None = None
    privacy: str | None = None
    category_id: str | None = None


@router.put("/videos/{video_id}")
def update_video(video_id: str, body: VideoUpdate, user: User = Depends(get_current_user),
                 ws: Workspace = Depends(get_workspace), db: Session = Depends(get_db)):
    v = _owned(db, VideoAsset, video_id, ws, "Video")
    if body.title is not None:
        v.title = clean_title(body.title)
    if body.description is not None:
        v.description = clean_description(body.description)
    if body.tags is not None:
        v.tags = clean_tags(body.tags)
    if body.privacy is not None:
        v.privacy = clean_privacy(body.privacy)
    if body.category_id is not None:
        v.category_id = clean_category(body.category_id)
    db.commit()
    return _video_dict(v, _storage())


@router.post("/videos/{video_id}/thumbnail")
async def upload_thumbnail(video_id: str, file: UploadFile = File(...),
                           user: User = Depends(get_current_user),
                           ws: Workspace = Depends(get_workspace), db: Session = Depends(get_db)):
    v = _owned(db, VideoAsset, video_id, ws, "Video")
    storage = _storage()
    data = await _read_limited(file, 2 * 1024 * 1024)  # YouTube thumbnail limit
    kind = sniff_image(data[:16])
    if kind is None or kind[0] == "image/webp":
        raise HTTPException(422, "Thumbnail must be a JPG or PNG image up to 2 MB.")
    ctype, ext = kind
    if v.thumb_key:
        storage.delete(v.thumb_key)
    v.thumb_key = f"ws/{ws.id}/videos/{v.id}/thumbnail.{ext}"
    storage.put_bytes(v.thumb_key, data, ctype)
    db.commit()
    return _video_dict(v, storage)


@router.delete("/videos/{video_id}")
def delete_video(video_id: str, user: User = Depends(get_current_user),
                 ws: Workspace = Depends(get_workspace), db: Session = Depends(get_db)):
    v = _owned(db, VideoAsset, video_id, ws, "Video")
    active = db.execute(select(func.count()).select_from(ScheduledPost).where(
        ScheduledPost.video_id == v.id, ScheduledPost.status.in_(["scheduled", "processing"]))).scalar_one()
    if active:
        raise HTTPException(409, "This video has scheduled posts. Delete or cancel them first.")
    storage = _storage()
    for key in (v.object_key, v.thumb_key):
        if key:
            storage.delete(key)
    for p in db.execute(select(ScheduledPost).where(ScheduledPost.video_id == v.id)).scalars():
        p.video_id = None
    _audit(db, ws, user, "publishing.video.delete", {"video": v.id})
    db.delete(v)
    db.commit()
    return {"ok": True}


# ------------------------------------------------------------------ local storage (dev fallback)
@router.put("/local-upload/{token}")
async def local_upload(token: str, request: Request):
    storage = get_storage()
    if not isinstance(storage, LocalStorage):
        raise HTTPException(404, "Not found.")
    try:
        key = resolve_local_token(token, "put")
        dest = storage.local_path(key)
    except StorageError as exc:
        raise HTTPException(403, str(exc)) from exc
    limit = settings.MAX_VIDEO_MB * 1024 * 1024
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=dest.parent, suffix=".part")
    total = 0
    try:
        with os.fdopen(fd, "wb") as out:
            async for chunk in request.stream():
                total += len(chunk)
                if total > limit:
                    raise HTTPException(413, f"Video is larger than {settings.MAX_VIDEO_MB} MB.")
                out.write(chunk)
        os.replace(tmp_name, dest)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
    return {"ok": True, "bytes": total}


@router.get("/media/{token}")
def local_media(token: str):
    storage = get_storage()
    if not isinstance(storage, LocalStorage):
        raise HTTPException(404, "Not found.")
    try:
        path = storage.local_path(resolve_local_token(token, "get"))
    except StorageError as exc:
        raise HTTPException(403, str(exc)) from exc
    if not path.exists():
        raise HTTPException(404, "Not found.")
    return FileResponse(path, media_type=mimetypes.guess_type(path.name)[0] or "application/octet-stream")


# ------------------------------------------------------------------ YouTube connection
@router.get("/youtube/status")
def youtube_status(user: User = Depends(get_current_user), ws: Workspace = Depends(get_workspace),
                   db: Session = Depends(get_db)):
    channels = db.execute(select(YouTubeChannel).where(YouTubeChannel.workspace_id == ws.id)
                          .order_by(YouTubeChannel.connected_at.desc())).scalars().all()
    return {"configured": yt.is_configured(), "missing": yt.missing_settings(),
            "redirect_uri": settings.YOUTUBE_OAUTH_REDIRECT_URI, "scopes": yt.SCOPES,
            "channels": [_channel_dict(c) for c in channels]}


@router.get("/youtube/start")
def youtube_start(user: User = Depends(get_current_user), ws: Workspace = Depends(get_workspace)):
    if not yt.is_configured():
        raise HTTPException(503, "Google OAuth is not configured on the server. Missing: "
                            + ", ".join(yt.missing_settings()))
    return {"authorization_url": yt.build_authorization_url(ws.id, user.id)}


def _back(result: str) -> RedirectResponse:
    return RedirectResponse(f"{settings.FRONTEND_URL.rstrip('/')}/?youtube={result}", status_code=302)


@router.get("/youtube/callback")
def youtube_callback(code: str | None = Query(default=None), state: str = Query(default=""),
                     error: str | None = Query(default=None), db: Session = Depends(get_db)):
    parsed = yt.read_state(state)
    if parsed is None:
        raise HTTPException(400, "Invalid or expired OAuth state. Start the connection again.")
    ws_id, user_id = parsed
    if error or not code:
        return _back("denied")
    try:
        tokens = yt.exchange_code(code)
        access = tokens.get("access_token", "")
        info = yt.fetch_my_channel(access)
    except Exception:
        logger.exception("YouTube OAuth callback failed")
        return _back("error")
    if info is None:
        return _back("no_channel")
    granted = tokens.get("scope", "")
    if "youtube.upload" not in granted:
        return _back("missing_scope")

    ch = db.execute(select(YouTubeChannel).where(
        YouTubeChannel.workspace_id == ws_id, YouTubeChannel.channel_id == info["channel_id"])
    ).scalar_one_or_none()
    if ch is None:
        ch = YouTubeChannel(workspace_id=ws_id, channel_id=info["channel_id"])
        db.add(ch)
    if tokens.get("refresh_token"):
        ch.refresh_token_encrypted = encrypt_secret(tokens["refresh_token"])
    elif not ch.refresh_token_encrypted:
        return _back("error")
    ch.title = info["title"]
    ch.thumbnail_url = info["thumbnail_url"]
    ch.scopes = granted
    ch.status = "connected"
    ch.connected_at = datetime.now(timezone.utc)
    db.add(AuditLog(workspace_id=ws_id, user_id=user_id, action="publishing.youtube.connect",
                    detail={"channel": info["channel_id"]}))
    db.commit()
    return _back("connected")


@router.delete("/youtube/channels/{channel_id}")
def youtube_disconnect(channel_id: str, user: User = Depends(get_current_user),
                       ws: Workspace = Depends(get_workspace), db: Session = Depends(get_db)):
    ch = _owned(db, YouTubeChannel, channel_id, ws, "Channel")
    from app.core.security import decrypt_secret

    cancelled = 0
    for p in db.execute(select(ScheduledPost).where(ScheduledPost.channel_id == ch.id)).scalars():
        if p.status in ("scheduled", "processing"):
            p.status = "cancelled"
            p.error = "The YouTube channel was disconnected."
            cancelled += 1
        p.channel_title = p.channel_title or ch.title
        p.channel_id = None
    token = decrypt_secret(ch.refresh_token_encrypted)
    if token:
        yt.revoke_token(token)
    _audit(db, ws, user, "publishing.youtube.disconnect", {"channel": ch.channel_id})
    db.delete(ch)
    db.commit()
    return {"ok": True, "cancelled_posts": cancelled}


# ------------------------------------------------------------------ scheduled posts
class PostCreate(BaseModel):
    video_id: str
    channel_id: str
    scheduled_at: datetime
    title: str | None = Field(default=None, max_length=100)
    description: str | None = Field(default=None, max_length=5000)
    tags: list[str] | None = None
    privacy: str | None = None
    category_id: str | None = None


class PostUpdate(BaseModel):
    channel_id: str | None = None
    scheduled_at: datetime | None = None
    title: str | None = Field(default=None, max_length=100)
    description: str | None = Field(default=None, max_length=5000)
    tags: list[str] | None = None
    privacy: str | None = None
    category_id: str | None = None


def _usable_channel(db: Session, ws: Workspace, channel_id: str) -> YouTubeChannel:
    ch = _owned(db, YouTubeChannel, channel_id, ws, "Channel")
    if ch.status != "connected":
        raise HTTPException(409, "This channel needs to be reconnected before scheduling.")
    return ch


@router.get("/posts")
def list_posts(status: str | None = Query(default=None),
               user: User = Depends(get_current_user), ws: Workspace = Depends(get_workspace),
               db: Session = Depends(get_db)):
    q = select(ScheduledPost).where(ScheduledPost.workspace_id == ws.id)
    if status:
        if status not in STATUSES:
            raise HTTPException(422, "Unknown status.")
        q = q.where(ScheduledPost.status == status)
    rows = db.execute(q.order_by(ScheduledPost.scheduled_at.desc()).limit(500)).scalars().all()
    videos = {v.id: v for v in db.execute(select(VideoAsset).where(
        VideoAsset.id.in_([r.video_id for r in rows if r.video_id]))).scalars()} if rows else {}
    return {"items": [_post_dict(r, videos.get(r.video_id)) for r in rows]}


@router.post("/posts", status_code=201)
def create_post(body: PostCreate, user: User = Depends(get_current_user),
                ws: Workspace = Depends(get_workspace), db: Session = Depends(get_db)):
    v = _owned(db, VideoAsset, body.video_id, ws, "Video")
    if v.status != "ready":
        raise HTTPException(409, "The video is not ready yet.")
    ch = _usable_channel(db, ws, body.channel_id)
    when = require_future(body.scheduled_at)
    post = ScheduledPost(
        workspace_id=ws.id, video_id=v.id, channel_id=ch.id, channel_title=ch.title,
        title=clean_title(body.title if body.title is not None else v.title),
        description=clean_description(body.description if body.description is not None else v.description),
        tags=clean_tags(body.tags if body.tags is not None else v.tags),
        privacy=clean_privacy(body.privacy or v.privacy),
        category_id=clean_category(body.category_id or v.category_id),
        scheduled_at=when, run_at=when, status="scheduled")
    db.add(post)
    _audit(db, ws, user, "publishing.post.schedule", {"video": v.id, "at": when.isoformat()})
    db.commit()
    db.refresh(post)
    return _post_dict(post, v)


@router.put("/posts/{post_id}")
def update_post(post_id: str, body: PostUpdate, user: User = Depends(get_current_user),
                ws: Workspace = Depends(get_workspace), db: Session = Depends(get_db)):
    p = _owned(db, ScheduledPost, post_id, ws, "Scheduled post")
    if p.status not in ("scheduled", "failed", "cancelled"):
        raise HTTPException(409, f"A {p.status} post cannot be edited.")
    if body.channel_id is not None:
        ch = _usable_channel(db, ws, body.channel_id)
        p.channel_id, p.channel_title = ch.id, ch.title
    if body.title is not None:
        p.title = clean_title(body.title)
    if body.description is not None:
        p.description = clean_description(body.description)
    if body.tags is not None:
        p.tags = clean_tags(body.tags)
    if body.privacy is not None:
        p.privacy = clean_privacy(body.privacy)
    if body.category_id is not None:
        p.category_id = clean_category(body.category_id)
    if body.scheduled_at is not None:
        when = require_future(body.scheduled_at)
        p.scheduled_at = p.run_at = when
        if p.status in ("failed", "cancelled"):  # rescheduling revives the post
            if not p.channel_id or not p.video_id:
                raise HTTPException(409, "The video or channel no longer exists.")
            p.status, p.attempts, p.error = "scheduled", 0, ""
    db.commit()
    video = db.get(VideoAsset, p.video_id) if p.video_id else None
    return _post_dict(p, video)


@router.post("/posts/{post_id}/retry")
def retry_post(post_id: str, user: User = Depends(get_current_user),
               ws: Workspace = Depends(get_workspace), db: Session = Depends(get_db)):
    p = _owned(db, ScheduledPost, post_id, ws, "Scheduled post")
    if p.status != "failed":
        raise HTTPException(409, "Only failed posts can be retried.")
    if not p.channel_id or not p.video_id:
        raise HTTPException(409, "The video or channel no longer exists.")
    _usable_channel(db, ws, p.channel_id)
    p.status, p.attempts, p.error = "scheduled", 0, ""
    p.run_at = datetime.now(timezone.utc)
    db.commit()
    return _post_dict(p)


@router.post("/posts/{post_id}/publish-now")
def publish_now(post_id: str, user: User = Depends(get_current_user),
                ws: Workspace = Depends(get_workspace), db: Session = Depends(get_db)):
    p = _owned(db, ScheduledPost, post_id, ws, "Scheduled post")
    if p.status != "scheduled":
        raise HTTPException(409, "Only scheduled posts can be published now.")
    p.run_at = datetime.now(timezone.utc)
    db.commit()
    return _post_dict(p)


@router.delete("/posts/{post_id}")
def delete_post(post_id: str, user: User = Depends(get_current_user),
                ws: Workspace = Depends(get_workspace), db: Session = Depends(get_db)):
    p = _owned(db, ScheduledPost, post_id, ws, "Scheduled post")
    if p.status == "processing":
        raise HTTPException(409, "This post is uploading right now. Try again in a minute.")
    db.delete(p)
    db.commit()
    return {"ok": True, "note": "Only the record was removed; a published YouTube video stays on YouTube."}
