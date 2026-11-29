"""Input validation and sanitising for uploads and YouTube metadata."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import HTTPException

PRIVACY = {"public", "unlisted", "private"}

VIDEO_EXT = {
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".m4v": "video/x-m4v",
    ".webm": "video/webm",
    ".mkv": "video/x-matroska",
    ".avi": "video/x-msvideo",
}


def sniff_image(head: bytes) -> tuple[str, str] | None:
    """Return (content_type, extension) from magic bytes, or None."""
    if head[:3] == b"\xff\xd8\xff":
        return "image/jpeg", "jpg"
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png", "png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp", "webp"
    return None


def sniff_video_ok(head: bytes, ext: str) -> bool:
    """Check container magic bytes against the claimed extension."""
    if ext in (".mp4", ".mov", ".m4v"):
        return head[4:8] == b"ftyp" or head[4:8] in (b"moov", b"mdat", b"free", b"wide")
    if ext in (".webm", ".mkv"):
        return head[:4] == b"\x1a\x45\xdf\xa3"
    if ext == ".avi":
        return head[:4] == b"RIFF" and head[8:12] == b"AVI "
    return False


def clean_title(value: str, field: str = "Title") -> str:
    t = (value or "").replace("<", "").replace(">", "").strip()
    if not t:
        raise HTTPException(422, f"{field} is required.")
    return t[:100]


def clean_description(value: str) -> str:
    d = (value or "").replace("<", "").replace(">", "")
    # YouTube limit is 5000 bytes
    raw = d.encode("utf-8")[:5000]
    return raw.decode("utf-8", errors="ignore")


def clean_tags(tags: list[str] | None) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    total = 0
    for t in tags or []:
        t = str(t).replace("<", "").replace(">", "").replace(",", " ").strip().lstrip("#")
        if not t or t.lower() in seen:
            continue
        if total + len(t) + 1 > 480 or len(out) >= 30:
            break
        seen.add(t.lower())
        out.append(t[:100])
        total += len(t) + 1
    return out


def clean_privacy(value: str) -> str:
    v = (value or "public").lower()
    if v not in PRIVACY:
        raise HTTPException(422, "Visibility must be public, unlisted or private.")
    return v


def clean_category(value: str) -> str:
    v = str(value or "22").strip()
    if not v.isdigit() or len(v) > 3:
        raise HTTPException(422, "Invalid YouTube category id.")
    return v


def require_future(dt: datetime, min_seconds: int = 30) -> datetime:
    """Schedules must be timezone-aware and in the future; stored as UTC."""
    if dt.tzinfo is None:
        raise HTTPException(422, "scheduled_at must include a timezone (e.g. 2026-12-01T18:00:00+05:00).")
    dt = dt.astimezone(timezone.utc)
    if dt < datetime.now(timezone.utc) + timedelta(seconds=min_seconds):
        raise HTTPException(422, "Choose a publishing time in the future.")
    return dt
