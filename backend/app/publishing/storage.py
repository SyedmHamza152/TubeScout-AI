"""Object storage: Cloudflare R2 (S3-compatible) with a local-disk fallback for development.

Videos are uploaded by the browser directly to R2 through a presigned PUT URL, so
large files never pass through the API server. Previews use presigned GET URLs.
The local backend exposes the same interface through short-lived signed tokens.
"""
from __future__ import annotations

import logging
import os
import shutil
import time
from functools import lru_cache
from pathlib import Path

import jwt

from app.core.config import settings

logger = logging.getLogger(__name__)


class StorageError(Exception):
    pass


class LocalStorage:
    name = "local"

    def __init__(self) -> None:
        self.root = (Path(settings.DATA_DIR) / "storage").resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        p = (self.root / key).resolve()
        if p != self.root and self.root not in p.parents:
            raise StorageError("Invalid storage key.")
        return p

    @staticmethod
    def _token(key: str, op: str, expires: int) -> str:
        return jwt.encode(
            {"typ": "storage", "k": key, "op": op, "exp": int(time.time()) + expires},
            settings.SECRET_KEY, algorithm="HS256")

    def presign_put(self, key: str, content_type: str, expires: int = 3600) -> dict:
        return {"url": f"/publishing/local-upload/{self._token(key, 'put', expires)}",
                "method": "PUT", "headers": {"Content-Type": content_type}}

    def presign_get(self, key: str, expires: int = 3600) -> str:
        return f"/publishing/media/{self._token(key, 'get', expires)}"

    def put_bytes(self, key: str, data: bytes, content_type: str = "") -> None:
        p = self._path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    def put_file(self, key: str, src: str, content_type: str = "") -> None:
        p = self._path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, p)

    def download_to(self, key: str, dest: str) -> None:
        p = self._path(key)
        if not p.exists():
            raise StorageError("Object not found in storage.")
        shutil.copyfile(p, dest)

    def read_head(self, key: str, n: int = 16) -> bytes:
        p = self._path(key)
        with open(p, "rb") as f:
            return f.read(n)

    def size(self, key: str) -> int | None:
        p = self._path(key)
        return p.stat().st_size if p.exists() else None

    def delete(self, key: str) -> None:
        try:
            self._path(key).unlink(missing_ok=True)
        except OSError:
            logger.warning("could not delete %s", key)

    def local_path(self, key: str) -> Path:
        return self._path(key)


class R2Storage:
    name = "r2"

    def __init__(self) -> None:
        import boto3
        from botocore.config import Config

        self.bucket = settings.R2_BUCKET
        self.client = boto3.client(
            "s3",
            endpoint_url=f"https://{settings.R2_ACCOUNT_ID}.r2.cloudflarestorage.com",
            aws_access_key_id=settings.R2_ACCESS_KEY_ID,
            aws_secret_access_key=settings.R2_SECRET_ACCESS_KEY,
            region_name="auto",
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"},
                          retries={"max_attempts": 3, "mode": "standard"}),
        )

    def presign_put(self, key: str, content_type: str, expires: int = 3600) -> dict:
        url = self.client.generate_presigned_url(
            "put_object",
            Params={"Bucket": self.bucket, "Key": key, "ContentType": content_type},
            ExpiresIn=expires)
        return {"url": url, "method": "PUT", "headers": {"Content-Type": content_type}}

    def presign_get(self, key: str, expires: int = 3600) -> str:
        return self.client.generate_presigned_url(
            "get_object", Params={"Bucket": self.bucket, "Key": key}, ExpiresIn=expires)

    def put_bytes(self, key: str, data: bytes, content_type: str = "") -> None:
        extra = {"ContentType": content_type} if content_type else {}
        self.client.put_object(Bucket=self.bucket, Key=key, Body=data, **extra)

    def put_file(self, key: str, src: str, content_type: str = "") -> None:
        extra = {"ExtraArgs": {"ContentType": content_type}} if content_type else {}
        self.client.upload_file(src, self.bucket, key, **extra)

    def download_to(self, key: str, dest: str) -> None:
        self.client.download_file(self.bucket, key, dest)

    def read_head(self, key: str, n: int = 16) -> bytes:
        resp = self.client.get_object(Bucket=self.bucket, Key=key, Range=f"bytes=0-{n - 1}")
        return resp["Body"].read()

    def size(self, key: str) -> int | None:
        from botocore.exceptions import ClientError

        try:
            return int(self.client.head_object(Bucket=self.bucket, Key=key)["ContentLength"])
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in ("404", "NoSuchKey", "NotFound"):
                return None
            raise

    def delete(self, key: str) -> None:
        try:
            self.client.delete_object(Bucket=self.bucket, Key=key)
        except Exception:
            logger.warning("could not delete %s from R2", key)


@lru_cache(maxsize=1)
def get_storage():
    choice = (settings.STORAGE_BACKEND or "").lower()
    if choice == "r2" or (choice == "" and settings.r2_configured):
        if not settings.r2_configured:
            raise StorageError(
                "STORAGE_BACKEND=r2 but R2_ACCOUNT_ID / R2_ACCESS_KEY_ID / R2_SECRET_ACCESS_KEY / R2_BUCKET are not all set.")
        return R2Storage()
    if settings.ENVIRONMENT == "production" and choice != "local":
        logger.warning("Cloudflare R2 is not configured — falling back to local disk, which is "
                       "NOT persistent on most hosts. Set the R2_* variables.")
    return LocalStorage()


def resolve_local_token(token: str, op: str) -> str:
    """Return the storage key encoded in a signed local-storage token."""
    try:
        data = jwt.decode(token, settings.SECRET_KEY, algorithms=["HS256"])
    except jwt.PyJWTError as exc:
        raise StorageError("Invalid or expired link.") from exc
    if data.get("typ") != "storage" or data.get("op") != op or not data.get("k"):
        raise StorageError("Invalid link.")
    return str(data["k"])


def safe_filename(name: str, fallback: str = "file") -> str:
    base = os.path.basename(name or "").strip().replace(" ", "_")
    cleaned = "".join(c for c in base if c.isalnum() or c in "._-")[:120].lstrip(".")
    return cleaned or fallback
