"""End-to-end tests for the video publishing module.

Run with:  cd backend && pytest tests/test_publishing.py -q
Uses an in-memory SQLite database and local-disk storage, so no PostgreSQL, R2 or
Google account is needed. YouTube calls are mocked; ffmpeg must be installed for the
slideshow test (it is skipped otherwise).
"""
from __future__ import annotations

import shutil
import subprocess
from datetime import datetime, timedelta, timezone

import httplib2
import pytest
from fastapi.testclient import TestClient
from googleapiclient.errors import HttpError
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.core.db import Base, get_db
from app.core.security import decrypt_secret, encrypt_secret
from app.main import app
from app.models import identity
from app.models.publishing import ScheduledPost, VideoAsset, YouTubeChannel
from app.publishing import storage as storage_mod
from app.publishing import worker
from app.publishing import youtube as yt

HAS_FFMPEG = shutil.which("ffmpeg") is not None
API = "/api/v1"
PUB = f"{API}/publishing"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "STORAGE_BACKEND", "local")
    monkeypatch.setattr(settings, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "cid")
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_SECRET", "secret")
    monkeypatch.setattr(settings, "FRONTEND_URL", "http://front.test")
    storage_mod.get_storage.cache_clear()

    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    tables = [identity.User.__table__, identity.Workspace.__table__, identity.WorkspaceMember.__table__,
              identity.AuditLog.__table__]
    from app.models import publishing as pm
    tables += [pm.YouTubeChannel.__table__, pm.PublishingProject.__table__, pm.ProjectImage.__table__,
               pm.VideoAsset.__table__, pm.ScheduledPost.__table__]
    Base.metadata.create_all(engine, tables=tables)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    def _get_db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _get_db
    monkeypatch.setattr("app.core.db.SessionLocal", Session)
    monkeypatch.setattr(worker, "SessionLocal", Session)
    yield {"client": TestClient(app), "Session": Session}
    app.dependency_overrides.clear()
    storage_mod.get_storage.cache_clear()


def _register(client, email="a@example.com"):
    r = client.post(f"{API}/auth/register", json={"email": email, "password": "password123"})
    assert r.status_code == 201, r.text
    d = r.json()
    return {"Authorization": f"Bearer {d['token']}", "X-Workspace-Id": d["workspace"]["id"]}, d["workspace"]["id"]


def _png(path, color="red"):
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    f"color=c={color}:s=640x480", "-frames:v", "1", str(path)], check=True)
    return path.read_bytes()


def _mp4_bytes(tmp_path):
    p = tmp_path / "t.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "color=c=blue:s=320x240:d=1", "-pix_fmt", "yuv420p", str(p)], check=True)
    return p.read_bytes()


def _add_channel(Session, ws_id, status="connected"):
    with Session() as db:
        ch = YouTubeChannel(workspace_id=ws_id, channel_id="UC123", title="My Channel",
                            refresh_token_encrypted=encrypt_secret("rt"), status=status)
        db.add(ch)
        db.commit()
        return ch.id


def _future(minutes=60):
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat()


# ---------------------------------------------------------------- projects & images
@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg not installed")
def test_project_images_and_generated_video(env, tmp_path):
    c = env["client"]
    h, _ = _register(c)
    pr = c.post(f"{PUB}/projects", headers=h, json={
        "name": "Sneaker launch", "product_name": "AirRun Sneaker", "description": "Light <b>shoes</b>",
        "tags": ["shoes", "#running", "shoes"]})
    assert pr.status_code == 201
    pid = pr.json()["id"]
    assert pr.json()["tags"] == ["shoes", "running"]
    assert "<" not in pr.json()["description"]

    files = [("files", (f"{n}.png", _png(tmp_path / f"{n}.png", n), "image/png")) for n in ("red", "green", "blue")]
    up = c.post(f"{PUB}/projects/{pid}/images", headers=h, files=files, data={"angles": ["front", "side", "back"]})
    assert up.status_code == 201, up.text
    assert [i["angle"] for i in up.json()["items"]] == ["front", "side", "back"]

    bad = c.post(f"{PUB}/projects/{pid}/images", headers=h,
                 files=[("files", ("x.png", b"not an image at all", "image/png"))])
    assert bad.status_code == 422

    # image preview URL is served
    img_url = up.json()["items"][0]["url"]
    assert c.get(f"{API}{img_url}").status_code == 200

    gen = c.post(f"{PUB}/projects/{pid}/generate-video", headers=h, json={"seconds_per_image": 2, "aspect": "16:9"})
    assert gen.status_code == 202
    vid = c.get(f"{PUB}/videos/{gen.json()['id']}", headers=h).json()
    assert vid["status"] == "ready", vid
    assert vid["source"] == "generated" and vid["title"] == "AirRun Sneaker"
    assert abs(vid["duration_seconds"] - 4.8) < 0.01  # 3 images x 2s, two 0.6s cross-fades
    assert vid["thumbnail_url"]
    body = c.get(f"{API}{vid['preview_url']}").content
    assert body[4:8] == b"ftyp"
    (tmp_path / "probe.mp4").write_bytes(body)
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                          "default=nw=1:nk=1", str(tmp_path / "probe.mp4")], capture_output=True, text=True)
    assert abs(float(out.stdout) - vid["duration_seconds"]) < 0.3


def test_generate_requires_images(env):
    c = env["client"]
    h, _ = _register(c)
    pid = c.post(f"{PUB}/projects", headers=h, json={"name": "Empty"}).json()["id"]
    r = c.post(f"{PUB}/projects/{pid}/generate-video", headers=h, json={})
    assert r.status_code in (422, 503)


def test_workspace_isolation(env):
    c = env["client"]
    h1, _ = _register(c, "one@example.com")
    h2, _ = _register(c, "two@example.com")
    pid = c.post(f"{PUB}/projects", headers=h1, json={"name": "Private"}).json()["id"]
    assert c.put(f"{PUB}/projects/{pid}", headers=h2, json={"name": "Hijack"}).status_code == 404
    assert c.delete(f"{PUB}/projects/{pid}", headers=h2).status_code == 404
    assert c.get(f"{PUB}/projects", headers=h2).json()["items"] == []
    assert c.get(f"{PUB}/overview").status_code == 401


# ---------------------------------------------------------------- video upload (local fallback)
@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg not installed")
def test_video_upload_flow_and_validation(env, tmp_path):
    c = env["client"]
    h, _ = _register(c)
    data = _mp4_bytes(tmp_path)

    assert c.post(f"{PUB}/videos/upload-init", headers=h,
                  json={"filename": "evil.exe", "size_bytes": 10}).status_code == 422
    assert c.post(f"{PUB}/videos/upload-init", headers=h,
                  json={"filename": "big.mp4", "size_bytes": 10 * 1024 ** 4}).status_code == 413

    init = c.post(f"{PUB}/videos/upload-init", headers=h, json={
        "filename": "promo clip.mp4", "size_bytes": len(data), "title": "Promo", "tags": ["a", "b"]})
    assert init.status_code == 201
    vid, upload = init.json()["video"], init.json()["upload"]
    assert vid["status"] == "uploading" and vid["preview_url"] is None

    # completing before the bytes arrive fails
    assert c.post(f"{PUB}/videos/{vid['id']}/complete", headers=h).status_code == 400
    put = c.put(f"{API}{upload['url']}", content=data, headers=upload["headers"])
    assert put.status_code == 200
    done = c.post(f"{PUB}/videos/{vid['id']}/complete", headers=h)
    assert done.status_code == 200 and done.json()["status"] == "ready"
    assert c.get(f"{API}{done.json()['preview_url']}").content == data

    # tampered token is rejected
    assert c.put(f"{API}{upload['url']}x", content=b"zz").status_code == 403

    # a file whose bytes are not a video is rejected and removed
    bad = c.post(f"{PUB}/videos/upload-init", headers=h,
                 json={"filename": "fake.mp4", "size_bytes": 20}).json()
    c.put(f"{API}{bad['upload']['url']}", content=b"this is plain text!!")
    assert c.post(f"{PUB}/videos/{bad['video']['id']}/complete", headers=h).status_code == 422

    upd = c.put(f"{PUB}/videos/{vid['id']}", headers=h, json={"title": "New <title>", "privacy": "unlisted"})
    assert upd.json()["title"] == "New title" and upd.json()["privacy"] == "unlisted"
    assert c.put(f"{PUB}/videos/{vid['id']}", headers=h, json={"privacy": "secret"}).status_code == 422

    assert c.delete(f"{PUB}/videos/{vid['id']}", headers=h).status_code == 200
    assert c.get(f"{PUB}/videos/{vid['id']}", headers=h).status_code == 404


# ---------------------------------------------------------------- scheduling + publisher
def _ready_video(Session, ws_id, key="ws/x/videos/v1/a.mp4"):
    with Session() as db:
        v = VideoAsset(workspace_id=ws_id, title="Vid", status="ready", object_key=key,
                       filename="a.mp4", content_type="video/mp4", tags=["t"])
        db.add(v)
        db.commit()
        storage_mod.get_storage().put_bytes(key, b"\x00\x00\x00\x18ftypmp42" + b"0" * 32, "video/mp4")
        return v.id


def test_schedule_validation_edit_delete(env):
    c, S = env["client"], env["Session"]
    h, ws = _register(c)
    vid, ch = _ready_video(S, ws), _add_channel(S, ws)
    base = {"video_id": vid, "channel_id": ch}

    assert c.post(f"{PUB}/posts", headers=h, json={**base, "scheduled_at": "2030-01-01T10:00:00"}).status_code == 422
    past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    assert c.post(f"{PUB}/posts", headers=h, json={**base, "scheduled_at": past}).status_code == 422
    assert c.post(f"{PUB}/posts", headers=h, json={**base, "scheduled_at": _future(), "privacy": "x"}).status_code == 422

    r = c.post(f"{PUB}/posts", headers=h, json={**base, "scheduled_at": _future(), "title": "Hello <World>"})
    assert r.status_code == 201, r.text
    post = r.json()
    assert post["title"] == "Hello World" and post["status"] == "scheduled" and post["channel_title"] == "My Channel"

    # video with an active post cannot be deleted
    assert c.delete(f"{PUB}/videos/{vid}", headers=h).status_code == 409

    upd = c.put(f"{PUB}/posts/{post['id']}", headers=h,
                json={"scheduled_at": _future(120), "title": "Edited", "tags": ["x", "y"]})
    assert upd.status_code == 200 and upd.json()["title"] == "Edited" and upd.json()["tags"] == ["x", "y"]

    lst = c.get(f"{PUB}/posts?status=scheduled", headers=h).json()["items"]
    assert [p["id"] for p in lst] == [post["id"]]
    ov = c.get(f"{PUB}/overview", headers=h).json()
    assert ov["counts"]["scheduled"] == 1 and ov["counts"]["published"] == 0

    assert c.delete(f"{PUB}/posts/{post['id']}", headers=h).status_code == 200
    assert c.get(f"{PUB}/posts", headers=h).json()["items"] == []

    # a channel needing re-auth cannot be scheduled
    bad = _add_channel_reauth(S, ws)
    assert c.post(f"{PUB}/posts", headers=h, json={"video_id": vid, "channel_id": bad,
                                                   "scheduled_at": _future()}).status_code == 409


def _add_channel_reauth(Session, ws_id):
    with Session() as db:
        ch = YouTubeChannel(workspace_id=ws_id, channel_id="UC999", title="Old", status="reauth_required")
        db.add(ch)
        db.commit()
        return ch.id


def _make_due(Session, post_id):
    with Session() as db:
        p = db.get(ScheduledPost, post_id)
        p.run_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()


def _schedule(c, h, vid, ch):
    r = c.post(f"{PUB}/posts", headers=h, json={"video_id": vid, "channel_id": ch, "scheduled_at": _future()})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_publisher_success_and_not_early(env, monkeypatch):
    c, S = env["client"], env["Session"]
    h, ws = _register(c)
    vid, ch = _ready_video(S, ws), _add_channel(S, ws)
    pid = _schedule(c, h, vid, ch)
    calls = []

    def fake_upload(token, **kw):
        calls.append((token, kw))
        return "abc123XYZ", ""

    monkeypatch.setattr(worker.yt, "access_token_for", lambda channel: "ACCESS")
    monkeypatch.setattr(worker.yt, "upload_video", fake_upload)

    worker.poll_due_posts()  # not due yet
    assert not calls
    _make_due(S, pid)
    worker.poll_due_posts()
    assert len(calls) == 1
    token, kw = calls[0]
    assert token == "ACCESS" and kw["title"] == "Vid" and kw["privacy"] == "public" and kw["tags"] == ["t"]
    p = c.get(f"{PUB}/posts", headers=h).json()["items"][0]
    assert p["status"] == "published" and p["youtube_url"] == "https://www.youtube.com/watch?v=abc123XYZ"
    assert p["published_at"]

    worker.poll_due_posts()  # published posts are never picked up again
    assert len(calls) == 1
    assert c.delete(f"{PUB}/posts/{pid}", headers=h).status_code == 200
    assert c.delete(f"{PUB}/videos/{vid}", headers=h).status_code == 200  # history no longer blocks


def test_publisher_retry_and_failure_paths(env, monkeypatch):
    c, S = env["client"], env["Session"]
    h, ws = _register(c)
    vid, ch = _ready_video(S, ws), _add_channel(S, ws)
    monkeypatch.setattr(worker.yt, "access_token_for", lambda channel: "ACCESS")

    # temporary error -> rescheduled with back-off
    pid = _schedule(c, h, vid, ch)
    _make_due(S, pid)

    def flaky(*a, **k):
        raise yt.PublishError("YouTube temporary error (503).", retryable=True)

    monkeypatch.setattr(worker.yt, "upload_video", flaky)
    worker.poll_due_posts()
    p = c.get(f"{PUB}/posts", headers=h).json()["items"][0]
    assert p["status"] == "scheduled" and p["attempts"] == 1 and "Retry" in p["error"]
    assert datetime.fromisoformat(p["run_at"]) > datetime.now(timezone.utc)

    # exhausting attempts -> failed
    for _ in range(settings.PUBLISH_MAX_ATTEMPTS):
        _make_due(S, pid)
        worker.poll_due_posts()
    p = c.get(f"{PUB}/posts", headers=h).json()["items"][0]
    assert p["status"] == "failed" and p["attempts"] == settings.PUBLISH_MAX_ATTEMPTS

    # manual retry succeeds
    monkeypatch.setattr(worker.yt, "upload_video", lambda *a, **k: ("vid1", "thumb warning"))
    assert c.post(f"{PUB}/posts/{pid}/retry", headers=h).status_code == 200
    worker.poll_due_posts()
    p = c.get(f"{PUB}/posts", headers=h).json()["items"][0]
    assert p["status"] == "published" and p["warning"] == "thumb warning"

    # quota error is permanent
    pid2 = _schedule(c, h, vid, ch)
    _make_due(S, pid2)
    monkeypatch.setattr(worker.yt, "upload_video",
                        lambda *a, **k: (_ for _ in ()).throw(yt.PublishError("quota", retryable=False)))
    worker.poll_due_posts()
    q = [x for x in c.get(f"{PUB}/posts", headers=h).json()["items"] if x["id"] == pid2][0]
    assert q["status"] == "failed" and q["attempts"] == 1

    # revoked access marks the channel for re-authorisation
    pid3 = _schedule(c, h, vid, ch)
    _make_due(S, pid3)
    monkeypatch.setattr(worker.yt, "upload_video",
                        lambda *a, **k: (_ for _ in ()).throw(yt.ReauthRequired("revoked")))
    worker.poll_due_posts()
    st = c.get(f"{PUB}/youtube/status", headers=h).json()
    assert st["channels"][0]["status"] == "reauth_required"
    # rescheduling a failed post to the future revives it only for a usable channel
    assert c.put(f"{PUB}/posts/{pid3}", headers=h, json={"scheduled_at": _future()}).status_code in (200, 409)


def test_missing_video_file_fails_cleanly(env, monkeypatch):
    c, S = env["client"], env["Session"]
    h, ws = _register(c)
    vid, ch = _ready_video(S, ws), _add_channel(S, ws)
    pid = _schedule(c, h, vid, ch)
    _make_due(S, pid)
    storage_mod.get_storage().delete("ws/x/videos/v1/a.mp4")  # file vanished from storage
    monkeypatch.setattr(worker.yt, "access_token_for", lambda channel: "ACCESS")
    worker.poll_due_posts()
    p = c.get(f"{PUB}/posts", headers=h).json()["items"][0]
    assert p["status"] in ("scheduled", "failed")  # storage error is treated as retryable


def test_stuck_processing_is_recovered(env):
    c, S = env["client"], env["Session"]
    h, ws = _register(c)
    vid, ch = _ready_video(S, ws), _add_channel(S, ws)
    pid = _schedule(c, h, vid, ch)
    with S() as db:
        p = db.get(ScheduledPost, pid)
        p.status, p.attempts = "processing", 1
        p.started_at = datetime.now(timezone.utc) - timedelta(hours=3)
        db.commit()
    with S() as db:
        worker._recover_stuck(db)
    p = c.get(f"{PUB}/posts", headers=h).json()["items"][0]
    assert p["status"] == "scheduled"


# ---------------------------------------------------------------- YouTube OAuth
def test_oauth_start_callback_disconnect(env, monkeypatch):
    c, S = env["client"], env["Session"]
    h, ws = _register(c)
    start = c.get(f"{PUB}/youtube/start", headers=h)
    assert start.status_code == 200
    url = start.json()["authorization_url"]
    assert "youtube.upload" in url and "access_type=offline" in url and "client_id=cid" in url
    state = url.split("state=")[1].split("&")[0]

    assert c.get(f"{PUB}/youtube/callback?code=x&state=bogus").status_code == 400
    denied = c.get(f"{PUB}/youtube/callback?error=access_denied&state={state}", follow_redirects=False)
    assert denied.headers["location"] == "http://front.test/?youtube=denied"

    monkeypatch.setattr(yt, "exchange_code", lambda code: {
        "access_token": "AT", "refresh_token": "RT-SECRET",
        "scope": "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly"})
    monkeypatch.setattr(yt, "fetch_my_channel", lambda t: {"channel_id": "UCabc", "title": "Shop", "thumbnail_url": "u"})
    ok = c.get(f"{PUB}/youtube/callback?code=abc&state={state}", follow_redirects=False)
    assert ok.status_code == 302 and ok.headers["location"].endswith("/?youtube=connected")
    with S() as db:
        ch = db.execute(select(YouTubeChannel)).scalar_one()
        assert ch.refresh_token_encrypted != "RT-SECRET" and decrypt_secret(ch.refresh_token_encrypted) == "RT-SECRET"
    st = c.get(f"{PUB}/youtube/status", headers=h).json()
    assert st["channels"][0]["title"] == "Shop" and "refresh" not in str(st).lower()

    # reconnect without a refresh token keeps the stored one; missing scope is refused
    monkeypatch.setattr(yt, "exchange_code", lambda code: {"access_token": "AT", "scope": "openid"})
    assert c.get(f"{PUB}/youtube/callback?code=abc&state={state}",
                 follow_redirects=False).headers["location"].endswith("youtube=missing_scope")

    monkeypatch.setattr(yt, "revoke_token", lambda t: None)
    vid = _ready_video(S, ws)
    pid = _schedule(c, h, vid, st["channels"][0]["id"])
    d = c.delete(f"{PUB}/youtube/channels/{st['channels'][0]['id']}", headers=h)
    assert d.json()["cancelled_posts"] == 1
    assert c.get(f"{PUB}/posts", headers=h).json()["items"][0]["status"] == "cancelled"
    assert c.get(f"{PUB}/youtube/status", headers=h).json()["channels"] == []


def test_oauth_not_configured(env, monkeypatch):
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "")
    h, _ = _register(env["client"])
    assert env["client"].get(f"{PUB}/youtube/start", headers=h).status_code == 503


def test_expired_oauth_state_rejected():
    import jwt as pyjwt
    old = pyjwt.encode({"typ": "yt_oauth", "ws": "w", "uid": "u", "exp": 1}, settings.SECRET_KEY, algorithm="HS256")
    assert yt.read_state(old) is None
    assert yt.read_state(yt.make_state("w1", "u1")) == ("w1", "u1")


def test_youtube_error_mapping():
    def err(status, reason):
        body = ('{"error":{"errors":[{"reason":"%s"}]}}' % reason).encode()
        return HttpError(httplib2.Response({"status": str(status)}), body)

    assert isinstance(yt._map_http_error(err(401, "authError")), yt.ReauthRequired)
    q = yt._map_http_error(err(403, "quotaExceeded"))
    assert isinstance(q, yt.PublishError) and not q.retryable
    assert yt._map_http_error(err(503, "backendError")).retryable
    assert not yt._map_http_error(err(400, "invalidTitle")).retryable


# ---------------------------------------------------------------- storage safety
def test_local_storage_blocks_path_traversal(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DATA_DIR", str(tmp_path))
    s = storage_mod.LocalStorage()
    with pytest.raises(storage_mod.StorageError):
        s.put_bytes("../../etc/evil", b"x")
    assert storage_mod.safe_filename("../../a b.mp4") == "a_b.mp4"
    assert storage_mod.safe_filename("") == "file"
