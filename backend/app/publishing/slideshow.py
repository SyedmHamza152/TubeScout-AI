"""Image processing + automatic promo-video generation (flow steps 2 and 3).

Turns the product images of a project into a simple promotional slideshow MP4
using ffmpeg: every image is scaled/letterboxed to one frame size, then the
images are joined with cross-fades and a silent audio track (so every platform
accepts the file). This is a template-based slideshow, not an AI video model;
videos made in any external tool can be uploaded instead.
"""
from __future__ import annotations

import logging
import shutil
import subprocess
import tempfile
from pathlib import Path

from app.core.config import settings

logger = logging.getLogger(__name__)


def _ffmpeg_bin() -> str:
    if shutil.which(settings.FFMPEG_BIN):
        return settings.FFMPEG_BIN
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return settings.FFMPEG_BIN


ASPECTS = {"16:9": (1280, 720), "9:16": (720, 1280), "1:1": (1080, 1080)}
MAX_IMAGES = 20


class SlideshowError(Exception):
    pass


def ffmpeg_available() -> bool:
    return shutil.which(_ffmpeg_bin()) is not None


def _run(cmd: list[str], timeout: int = 900) -> None:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as exc:
        raise SlideshowError("ffmpeg is not installed on the server.") from exc
    except subprocess.TimeoutExpired as exc:
        raise SlideshowError("Video generation timed out.") from exc
    if proc.returncode != 0:
        tail = (proc.stderr or "").strip().splitlines()[-3:]
        raise SlideshowError("ffmpeg failed: " + " | ".join(tail))


def expected_duration(count: int, seconds_per_image: float, fade: float) -> float:
    return count * seconds_per_image - max(0, count - 1) * fade


def build_slideshow(image_paths: list[str], out_path: str, seconds_per_image: float = 3.0,
                    aspect: str = "16:9") -> float:
    """Render the slideshow. Returns the video duration in seconds."""
    if not image_paths:
        raise SlideshowError("The project has no images.")
    if len(image_paths) > MAX_IMAGES:
        raise SlideshowError(f"At most {MAX_IMAGES} images can be used in one video.")
    if aspect not in ASPECTS:
        raise SlideshowError("Unsupported aspect ratio.")
    w, h = ASPECTS[aspect]
    d = min(max(float(seconds_per_image), 1.5), 10.0)
    fade = min(0.6, d / 3)
    n = len(image_paths)

    cmd = [_ffmpeg_bin(), "-nostdin", "-y", "-loglevel", "error"]
    for p in image_paths:
        cmd += ["-loop", "1", "-framerate", "30", "-t", f"{d:.3f}", "-i", p]
    cmd += ["-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo"]

    parts = [
        f"[{i}:v]scale={w}:{h}:force_original_aspect_ratio=decrease,"
        f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,fps=30,format=yuv420p[v{i}]"
        for i in range(n)
    ]
    last = "v0"
    for i in range(1, n):
        offset = i * (d - fade)
        out = f"x{i}"
        parts.append(f"[{last}][v{i}]xfade=transition=fade:duration={fade:.3f}:offset={offset:.3f}[{out}]")
        last = out
    duration = expected_duration(n, d, fade)

    cmd += ["-filter_complex", ";".join(parts), "-map", f"[{last}]", "-map", f"{n}:a",
            "-t", f"{duration:.3f}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "64k", "-shortest",
            "-movflags", "+faststart", out_path]
    _run(cmd)
    return duration


def make_thumbnail(src_image: str, out_jpg: str) -> None:
    """1280x720 JPEG thumbnail (YouTube limit: 2 MB)."""
    _run([_ffmpeg_bin(), "-nostdin", "-y", "-loglevel", "error", "-i", src_image,
          "-vf", "scale=1280:720:force_original_aspect_ratio=decrease,"
                 "pad=1280:720:(ow-iw)/2:(oh-ih)/2:color=black",
          "-frames:v", "1", "-q:v", "4", out_jpg], timeout=60)


def run_generation(video_id: str, seconds_per_image: float, aspect: str) -> None:
    """Background task: build the video for a VideoAsset row and store it."""
    from sqlalchemy import select

    from app.core.db import SessionLocal
    from app.models.publishing import ProjectImage, VideoAsset
    from app.publishing.storage import get_storage, safe_filename

    with SessionLocal() as db:
        video = db.get(VideoAsset, video_id)
        if video is None or not video.project_id:
            return
        try:
            storage = get_storage()
            images = db.execute(
                select(ProjectImage).where(ProjectImage.project_id == video.project_id)
                .order_by(ProjectImage.position.asc(), ProjectImage.created_at.asc())
            ).scalars().all()
            with tempfile.TemporaryDirectory(prefix="tubescout_gen_") as tmp:
                local: list[str] = []
                for i, img in enumerate(images):
                    dest = str(Path(tmp) / f"img{i:02d}.{img.object_key.rsplit('.', 1)[-1]}")
                    storage.download_to(img.object_key, dest)
                    local.append(dest)
                out = str(Path(tmp) / "promo.mp4")
                duration = build_slideshow(local, out, seconds_per_image, aspect)
                thumb = str(Path(tmp) / "thumb.jpg")
                thumb_key = ""
                try:
                    make_thumbnail(local[0], thumb)
                    thumb_key = f"ws/{video.workspace_id}/videos/{video.id}/thumbnail.jpg"
                    storage.put_file(thumb_key, thumb, "image/jpeg")
                except Exception:
                    logger.warning("thumbnail generation failed for %s", video_id, exc_info=True)
                key = f"ws/{video.workspace_id}/videos/{video.id}/{safe_filename(video.filename, 'promo.mp4')}"
                storage.put_file(key, out, "video/mp4")
                video.object_key = key
                video.thumb_key = thumb_key
                video.size_bytes = Path(out).stat().st_size
                video.duration_seconds = duration
                video.status = "ready"
                video.error = ""
        except Exception as exc:  # noqa: BLE001 - surface any failure to the user
            logger.exception("video generation failed for %s", video_id)
            video.status = "failed"
            video.error = str(exc)[:500]
        db.commit()
