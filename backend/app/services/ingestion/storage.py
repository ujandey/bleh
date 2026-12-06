"""Content-addressed file storage. Original files are kept byte-for-byte and never modified."""
from __future__ import annotations

import hashlib
import shutil
from pathlib import Path
from typing import BinaryIO

from app.core.config import get_settings


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def store_stream(stream: BinaryIO, original_name: str) -> tuple[Path, str, int]:
    """Stream an upload to a temp file while hashing, then move to sha-addressed location."""
    settings = get_settings()
    tmp_dir = settings.storage_dir / "_incoming"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    suffix = Path(original_name).suffix.lower()
    h = hashlib.sha256()
    size = 0
    tmp = tmp_dir / f"upload-{id(stream)}{suffix}"
    limit = settings.max_upload_mb * 1024 * 1024
    with open(tmp, "wb") as out:
        while True:
            chunk = stream.read(1 << 20)
            if not chunk:
                break
            size += len(chunk)
            if size > limit:
                out.close()
                tmp.unlink(missing_ok=True)
                raise ValueError(f"file exceeds the {settings.max_upload_mb} MB limit")
            h.update(chunk)
            out.write(chunk)
    digest = h.hexdigest()
    final = settings.storage_dir / digest[:2] / f"{digest}{suffix}"
    final.parent.mkdir(parents=True, exist_ok=True)
    if final.exists():
        tmp.unlink(missing_ok=True)
    else:
        shutil.move(str(tmp), str(final))
    return final, digest, size


def store_path(path: Path) -> tuple[Path, str, int]:
    with open(path, "rb") as f:
        return store_stream(f, path.name)
