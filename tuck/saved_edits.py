"""Each video's edits, kept between runs so the same file opens with its cuts and markers.

One small JSON file per video in Tuck's data folder, named from its path. An entry belongs to the
file as it was when it was saved: a file with another size or modification time starts fresh, and
its old entry is removed. The page decides what an edit is; this only checks that it is a JSON
object of a sensible size.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import tempfile
import threading
import time
from pathlib import Path

logger = logging.getLogger(__name__)

SCHEMA = 1
MAX_BYTES = 512 * 1024
# entries not used for this long are removed, and the oldest go first past the limit
MAX_AGE_DAYS = 180
MAX_ENTRIES = 2000

_lock = threading.Lock()
_pruned: set[Path] = set()


def _folder() -> Path:
    from .settings import get_settings_manager

    return get_settings_manager().data_dir / "edits"


def _key(path: str) -> str:
    normal = os.path.normcase(os.path.abspath(path))
    return hashlib.sha256(normal.encode("utf-8", errors="surrogatepass")).hexdigest()


def _identity(path: str) -> tuple[int, int] | None:
    try:
        stat = os.stat(path)
    except OSError:
        return None
    return stat.st_size, stat.st_mtime_ns


def _prune(folder: Path) -> None:
    if folder in _pruned:
        return
    _pruned.add(folder)
    try:
        entries = sorted(folder.glob("*.json"), key=lambda entry: entry.stat().st_mtime)
    except OSError:
        return
    oldest = time.time() - MAX_AGE_DAYS * 86_400
    extra = max(0, len(entries) - MAX_ENTRIES)
    for index, entry in enumerate(entries):
        try:
            if index < extra or entry.stat().st_mtime < oldest:
                entry.unlink(missing_ok=True)
        except OSError:
            continue


def save(path: str, edits: object, folder: Path | None = None) -> None:
    """Keeps `edits` for the file at `path`; None forgets them."""
    if edits is None:
        clear(path, folder)
        return
    if not isinstance(edits, dict):
        raise ValueError("Saved edits must be an object")
    identity = _identity(path)
    if identity is None:
        return
    record = {
        "schema": SCHEMA,
        "path": path,
        "size": identity[0],
        "modified_ns": identity[1],
        "edits": edits,
    }
    data = json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(data) > MAX_BYTES:
        raise ValueError("These edits are too large to keep")
    folder = folder or _folder()
    with _lock:
        folder.mkdir(parents=True, exist_ok=True)
        _prune(folder)
        descriptor, temporary = tempfile.mkstemp(dir=folder, suffix=".tmp")
        try:
            with os.fdopen(descriptor, "wb") as target:
                target.write(data)
            os.replace(temporary, folder / f"{_key(path)}.json")
        finally:
            Path(temporary).unlink(missing_ok=True)


def load(path: str, folder: Path | None = None) -> dict | None:
    """The edits kept for this file as it is now, or None."""
    folder = folder or _folder()
    entry = folder / f"{_key(path)}.json"
    with _lock:
        _prune(folder)
        try:
            record = json.loads(entry.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            logger.warning("Could not read saved edits for %s", path, exc_info=True)
            entry.unlink(missing_ok=True)
            return None
        identity = _identity(path)
        if (
            not isinstance(record, dict)
            or record.get("schema") != SCHEMA
            or not isinstance(record.get("edits"), dict)
            or identity is None
            or (record.get("size"), record.get("modified_ns")) != identity
        ):
            # a changed or replaced file starts fresh; a newer Tuck's entry is left alone
            if isinstance(record, dict) and record.get("schema") == SCHEMA:
                entry.unlink(missing_ok=True)
            return None
        # the entry's own date says when it was last used, which pruning goes by
        with contextlib.suppress(OSError):
            os.utime(entry)
        return record["edits"]


def clear(path: str, folder: Path | None = None) -> None:
    folder = folder or _folder()
    with _lock:
        (folder / f"{_key(path)}.json").unlink(missing_ok=True)
