"""Small local failure records that outlive the temporary export workspace."""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

logger = logging.getLogger(__name__)
_NAME = re.compile(r"svp-\d{8}T\d{12}Z-[0-9a-f]{8}\.json\Z")
_FIELDS = (
    "width",
    "height",
    "source_frames",
    "source_rate",
    "output_rate",
    "interpolation_rate",
    "stage_rate",
    "stage_frames",
    "blend_frames",
    "blend_curve",
    "threads",
    "gpu_queues",
    "resources",
    "analysis",
    "motion",
    "exposure",
)


def read_tail(path: Path, limit: int = 65536) -> str:
    try:
        with path.open("rb") as stream:
            stream.seek(0, 2)
            stream.seek(max(0, stream.tell() - limit))
            return stream.read(limit).decode("utf-8", errors="replace")
    except FileNotFoundError:
        return ""


def save_failure(
    job: Path, output: Path, error: BaseException, *, directory: Path | None = None
) -> Path | None:
    """Best effort only: retaining evidence must never hide the actual export error."""
    try:
        if directory is None:
            from ..settings import get_settings_manager

            directory = get_settings_manager().log_dir / "motion-failures"
        directory.mkdir(parents=True, exist_ok=True)
        root = directory.resolve()
        payload = json.loads(job.read_text(encoding="utf-8")) if job.exists() else {}
        if not isinstance(payload, dict):
            payload = {}
        status = output.with_suffix(".exit.json")
        exit_status = json.loads(status.read_text()) if status.exists() else None
        runtime = Path(str(payload.get("runtime", "")))
        manifest = runtime / "manifest.json"
        pack = json.loads(manifest.read_text()) if manifest.is_file() else {}
        record = {
            "schema": 1,
            "created_utc": datetime.now(timezone.utc).isoformat(),
            "job_id": uuid4().hex,
            "kind": "cancelled" if type(error).__name__ == "EncodeCancelled" else "failed",
            "error_type": type(error).__name__,
            "error": str(error)[-8192:],
            "exit_status": exit_status,
            "settings": {key: payload[key] for key in _FIELDS if key in payload},
            "pack": {key: pack[key] for key in ("version", "abi", "sha256") if key in pack},
            "stderr": {
                kind: read_tail(output.with_suffix(f".{kind}.log"))
                for kind in ("render", "decode", "encode")
            },
        }
        name = f"svp-{datetime.now(timezone.utc):%Y%m%dT%H%M%S%fZ}-{uuid4().hex[:8]}.json"
        path = root / name
        with path.open("x", encoding="utf-8") as stream:
            json.dump(record, stream, indent=2)
        own = sorted(
            (
                file
                for file in root.iterdir()
                if _NAME.fullmatch(file.name)
                and not file.is_symlink()
                and file.is_file()
                and file.resolve().parent == root
            ),
            key=lambda file: file.name,
        )
        for old in own[:-20]:
            old.unlink()
        return path
    except Exception:
        logger.exception("Could not retain SVP failure")
        return None
