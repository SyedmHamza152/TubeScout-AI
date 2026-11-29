"""YouTube integration: Google OAuth 2.0 (offline access) + YouTube Data API v3 uploads.

Scopes are the minimum needed: youtube.upload (videos.insert, thumbnails.set) and
youtube.readonly (read the connected channel's name). Refresh tokens are stored
encrypted and never sent to the browser. Access tokens are minted on demand.
"""
from __future__ import annotations

import logging
import secrets
import time
from urllib.parse import urlencode

import jwt
import requests

from app.core.config import settings
from app.core.security import decrypt_secret

logger = logging.getLogger(__name__)

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
]
AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
REVOKE_ENDPOINT = "https://oauth2.googleapis.com/revoke"
CHANNELS_ENDPOINT = "https://www.googleapis.com/youtube/v3/channels"
CHUNK_SIZE = 8 * 1024 * 1024  # must be a multiple of 256 KB


class OAuthNotConfigured(Exception):
    pass


class ReauthRequired(Exception):
    """The refresh token was revoked/expired; the user must reconnect the channel."""


class PublishError(Exception):
    def __init__(self, message: str, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


def is_configured() -> bool:
    return bool(settings.GOOGLE_CLIENT_ID and settings.GOOGLE_CLIENT_SECRET)


def missing_settings() -> list[str]:
    return [k for k, v in {"GOOGLE_CLIENT_ID": settings.GOOGLE_CLIENT_ID,
                           "GOOGLE_CLIENT_SECRET": settings.GOOGLE_CLIENT_SECRET}.items() if not v]


# ---------------------------------------------------------------- OAuth
def make_state(workspace_id: str, user_id: str) -> str:
    """Stateless, signed OAuth state (works across processes/restarts)."""
    return jwt.encode(
        {"typ": "yt_oauth", "ws": workspace_id, "uid": user_id,
         "n": secrets.token_hex(8), "exp": int(time.time()) + 600},
        settings.SECRET_KEY, algorithm="HS256")


def read_state(state: str) -> tuple[str, str] | None:
    try:
        d = jwt.decode(state, settings.SECRET_KEY, algorithms=["HS256"])
    except jwt.PyJWTError:
        return None
    if d.get("typ") != "yt_oauth":
        return None
    return d["ws"], d["uid"]


def build_authorization_url(workspace_id: str, user_id: str) -> str:
    if not is_configured():
        raise OAuthNotConfigured("GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET are not configured.")
    params = {
        "client_id": settings.GOOGLE_CLIENT_ID,
        "redirect_uri": settings.YOUTUBE_OAUTH_REDIRECT_URI,
        "response_type": "code",
        "scope": " ".join(SCOPES),
        "access_type": "offline",
        "prompt": "consent select_account",
        "include_granted_scopes": "true",
        "state": make_state(workspace_id, user_id),
    }
    return f"{AUTH_ENDPOINT}?{urlencode(params)}"


def exchange_code(code: str) -> dict:
    resp = requests.post(TOKEN_ENDPOINT, data={
        "code": code,
        "client_id": settings.GOOGLE_CLIENT_ID,
        "client_secret": settings.GOOGLE_CLIENT_SECRET,
        "redirect_uri": settings.YOUTUBE_OAUTH_REDIRECT_URI,
        "grant_type": "authorization_code",
    }, timeout=20)
    if resp.status_code != 200:
        raise OAuthNotConfigured(f"Google rejected the authorization code ({resp.status_code}).")
    return resp.json()


def refresh_access_token(refresh_token: str) -> str:
    resp = requests.post(TOKEN_ENDPOINT, data={
        "client_id": settings.GOOGLE_CLIENT_ID,
        "client_secret": settings.GOOGLE_CLIENT_SECRET,
        "refresh_token": refresh_token,
        "grant_type": "refresh_token",
    }, timeout=20)
    if resp.status_code == 400 and "invalid_grant" in resp.text:
        raise ReauthRequired("Google access was revoked or expired. Reconnect the YouTube channel.")
    if resp.status_code >= 500:
        raise PublishError("Google token service is unavailable.", retryable=True)
    if resp.status_code != 200:
        raise PublishError(f"Could not refresh the Google access token ({resp.status_code}).")
    return resp.json()["access_token"]


def access_token_for(channel) -> str:
    rt = decrypt_secret(channel.refresh_token_encrypted)
    if not rt:
        raise ReauthRequired("No stored Google token. Reconnect the YouTube channel.")
    return refresh_access_token(rt)


def revoke_token(refresh_token: str) -> None:
    try:
        requests.post(REVOKE_ENDPOINT, data={"token": refresh_token}, timeout=10)
    except Exception:
        logger.warning("token revoke failed", exc_info=True)


def fetch_my_channel(access_token: str) -> dict | None:
    resp = requests.get(CHANNELS_ENDPOINT, params={"part": "snippet", "mine": "true"},
                        headers={"Authorization": f"Bearer {access_token}"}, timeout=20)
    resp.raise_for_status()
    items = resp.json().get("items") or []
    if not items:
        return None
    it = items[0]
    sn = it.get("snippet", {})
    thumbs = sn.get("thumbnails", {})
    thumb = (thumbs.get("default") or thumbs.get("medium") or {}).get("url", "")
    return {"channel_id": it["id"], "title": sn.get("title", ""), "thumbnail_url": thumb}


# ---------------------------------------------------------------- Upload
def _http_error_reason(exc) -> tuple[int, str]:
    status = int(getattr(exc.resp, "status", 0) or 0)
    reason = ""
    try:
        import json

        data = json.loads(exc.content.decode("utf-8", errors="ignore"))
        errs = data.get("error", {}).get("errors") or []
        reason = errs[0].get("reason", "") if errs else str(data.get("error", {}).get("status", ""))
    except Exception:
        pass
    return status, reason


def _map_http_error(exc) -> Exception:
    status, reason = _http_error_reason(exc)
    if status == 401 or reason in ("authError", "invalidCredentials"):
        return ReauthRequired("YouTube rejected the credentials. Reconnect the channel.")
    if reason in ("quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded"):
        return PublishError("YouTube API daily quota exceeded. It resets at midnight Pacific Time.", False)
    if reason == "uploadLimitExceeded":
        return PublishError("This channel reached its YouTube upload limit. Try again later.", False)
    if reason == "youtubeSignupRequired":
        return PublishError("The Google account has no YouTube channel.", False)
    if reason in ("forbidden", "insufficientPermissions"):
        return PublishError("Permission denied by YouTube. Reconnect the channel and grant upload access.", False)
    if status >= 500 or status == 429:
        return PublishError(f"YouTube temporary error ({status}).", True)
    return PublishError(f"YouTube rejected the upload ({status} {reason or 'error'}).", False)


def upload_video(access_token: str, *, file_path: str, content_type: str, title: str,
                 description: str, tags: list[str], privacy: str, category_id: str,
                 thumb_path: str | None = None) -> tuple[str, str]:
    """Resumable upload. Returns (youtube_video_id, warning)."""
    import httplib2
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    from googleapiclient.errors import HttpError
    from googleapiclient.http import MediaFileUpload

    creds = Credentials(token=access_token)
    yt = build("youtube", "v3", credentials=creds, cache_discovery=False)
    body = {
        "snippet": {"title": title, "description": description, "tags": tags, "categoryId": category_id},
        "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False},
    }
    media = MediaFileUpload(file_path, mimetype=content_type or "video/*",
                            chunksize=CHUNK_SIZE, resumable=True)
    request = yt.videos().insert(part="snippet,status", body=body, media_body=media)

    response, retries = None, 0
    while response is None:
        try:
            _, response = request.next_chunk()
        except HttpError as exc:
            mapped = _map_http_error(exc)
            if isinstance(mapped, PublishError) and mapped.retryable and retries < 5:
                retries += 1
                time.sleep(min(2 ** retries, 30))
                continue
            raise mapped from exc
        except (httplib2.HttpLib2Error, ConnectionError, TimeoutError, OSError) as exc:
            if retries < 5:
                retries += 1
                time.sleep(min(2 ** retries, 30))
                continue
            raise PublishError(f"Network error during upload: {exc}", True) from exc

    video_id = response.get("id")
    if not video_id:
        raise PublishError("YouTube did not return a video id.", True)

    warning = ""
    if thumb_path:
        try:
            mime = "image/png" if thumb_path.lower().endswith(".png") else "image/jpeg"
            yt.thumbnails().set(videoId=video_id,
                                media_body=MediaFileUpload(thumb_path, mimetype=mime)).execute()
        except HttpError as exc:
            _, reason = _http_error_reason(exc)
            warning = ("Video uploaded, but the thumbnail was not set"
                       + (f" ({reason})" if reason else "")
                       + ". Custom thumbnails require a verified YouTube channel.")
        except Exception:  # noqa: BLE001
            warning = "Video uploaded, but the thumbnail could not be set."
    return video_id, warning
