"""Nightly database backup.

pg_dump's custom format is already compressed (-Z 9 = max zlib), so nothing is
re-archived on top of it. What Telegram won't swallow in one piece is split into
numbered parts that a plain `cat` puts back together."""

import os
import subprocess
from pathlib import Path

from django.conf import settings
from django.utils import timezone


def dump_database(dest_dir: Path) -> Path:
    """pg_dump -Fc into `dest_dir`. Raises CalledProcessError (with stderr) on failure."""
    db = settings.DATABASES["default"]
    out = dest_dir / f"{db['NAME']}-{timezone.localdate():%Y-%m-%d}.dump"
    subprocess.run(
        [
            # ponytail: max zlib. -Z zstd:9 is smaller but only restorable by a
            # pg16+ client built with zstd — zlib is readable everywhere.
            "pg_dump", "-Fc", "-Z", "9",
            "-h", db["HOST"] or "localhost",
            "-p", str(db["PORT"] or 5432),
            "-U", db["USER"],
            "-d", db["NAME"],
            "-f", str(out),
        ],
        env={**os.environ, "PGPASSWORD": db["PASSWORD"] or ""},
        check=True,
        capture_output=True,
        text=True,
    )
    return out


def split_file(path: Path, part_bytes: int) -> list[Path]:
    """`[path]` when it fits, else `.part01`, `.part02`, … of `part_bytes` each."""
    if path.stat().st_size <= part_bytes:
        return [path]
    parts: list[Path] = []
    with path.open("rb") as f:
        while chunk := f.read(part_bytes):
            part = path.with_name(f"{path.name}.part{len(parts) + 1:02d}")
            part.write_bytes(chunk)
            parts.append(part)
    return parts
