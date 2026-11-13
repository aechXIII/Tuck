"""Whether exports fit on the drive they save to, asked once as they are added to Exports.

An export that fills its drive fails partway through, so the page asks first. The check only
uses sizes Tuck already knows: the Size goal's plan, a bitrate times the length, or the
Quality estimate the page made while the settings were chosen. It never encodes or waits.
"""

from __future__ import annotations

import logging
import os
import shutil
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from .bridge_contract import JsonValue
from .models import QUALITY_RC_METHODS, EncodePlan, estimate_size_from_bitrate

logger = logging.getLogger(__name__)

# Quality's estimate came out 5 to 22% off whole encodes, so it counts a quarter larger
ESTIMATE_MARGIN = 1.25
# a file can't be bigger than this, so a larger number from the page is not an estimate
MAX_ESTIMATE_BYTES = 1 << 50


@dataclass(frozen=True)
class LowSpace:
    """A drive that can't hold the exports going to it."""

    drive: str
    folder: str
    needed_bytes: int
    # what the exports should come to; needed_bytes adds room for an estimate that comes out low
    likely_bytes: int
    free_bytes: int
    # what exports already waiting for this drive still have to write
    waiting_bytes: int
    exports: int

    def to_dict(self) -> dict[str, JsonValue]:
        return {
            "drive": self.drive,
            "folder": self.folder,
            "needed_bytes": self.needed_bytes,
            "likely_bytes": self.likely_bytes,
            "free_bytes": self.free_bytes,
            "waiting_bytes": self.waiting_bytes,
            "exports": self.exports,
        }


def requested_estimate(raw: Mapping[str, object]) -> int | None:
    """The Quality estimate the page sent with an export, if it is a usable number."""
    value = raw.get("expected_size_bytes")
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if 0 < value <= MAX_ESTIMATE_BYTES else None


def allows_low_space(raw: Mapping[str, object]) -> bool:
    """The person chose Export anyway."""
    return raw.get("allow_low_space") is True


def expected_sizes(plan: EncodePlan, estimate: int | None = None) -> tuple[int, int] | None:
    """The size Tuck expects the export's file to be and the room it keeps for it, or None
    when Tuck can't tell without encoding. Only an estimate gets more room than its size."""
    if plan.gif is not None:
        return None
    if plan.rate_control_method in QUALITY_RC_METHODS:
        return (estimate, int(estimate * ESTIMATE_MARGIN)) if estimate else None
    size = 0
    if plan.estimated_size > 0:
        size = plan.estimated_size
    elif plan.video_bitrate > 0:
        tracks = len(plan.source_audio_tracks or []) if not plan.mix_audio_tracks else 1
        audio = plan.audio_bitrate * max(1, tracks) if plan.audio_enabled else 0
        size = estimate_size_from_bitrate(plan.effective_duration, plan.video_bitrate, audio)
    return (size, size) if size > 0 else None


def drive_name(folder: Path) -> str:
    """ "C:" on Windows, a mount point elsewhere, or "" when the drive has no short name."""
    if os.name == "nt":
        drive = folder.drive
        # Tuck keeps Windows' long form of a path, which nobody reads as a drive name
        if drive.startswith("\\\\?\\UNC\\"):
            return "\\\\" + drive[len("\\\\?\\UNC\\") :]
        return drive.removeprefix("\\\\?\\")
    mount = folder
    while not os.path.ismount(mount) and mount != mount.parent:
        mount = mount.parent
    return "" if mount == mount.parent else str(mount)


def _existing_folder(folder: Path) -> Path | None:
    # an export's subfolder is made as it starts, so the drive is asked through its parent
    for candidate in (folder, *folder.parents):
        if candidate.is_dir():
            return candidate
    return None


def check_space(
    wanted: Iterable[tuple[EncodePlan, int | None]],
    waiting: Iterable[tuple[EncodePlan, float]],
) -> LowSpace | None:
    """The first drive the wanted exports won't fit on, counting what waiting exports still need.

    A drive that can't be asked is skipped: the check never stops an export by itself.
    """
    # per drive: the first folder asked, the likely size, the room kept and how many exports
    drives: dict[int, tuple[Path, int, int, int]] = {}
    try:
        for plan, estimate in wanted:
            sizes = expected_sizes(plan, estimate)
            folder = _existing_folder(Path(plan.output).parent)
            if sizes is None or folder is None:
                continue
            device = folder.stat().st_dev
            first, likely, needed, count = drives.get(device, (folder, 0, 0, 0))
            drives[device] = (first, likely + sizes[0], needed + sizes[1], count + 1)
        if not drives:
            return None
        still_to_write = dict.fromkeys(drives, 0)
        for plan, progress in waiting:
            sizes = expected_sizes(plan)
            folder = _existing_folder(Path(plan.output).parent)
            if sizes is None or folder is None:
                continue
            device = folder.stat().st_dev
            if device in still_to_write:
                done = min(max(progress, 0.0), 100.0) / 100
                still_to_write[device] += int(sizes[1] * (1 - done))
        for device, (folder, likely, needed, count) in drives.items():
            free = shutil.disk_usage(folder).free
            if needed + still_to_write[device] > free:
                return LowSpace(
                    drive=drive_name(folder),
                    folder=str(folder),
                    needed_bytes=needed,
                    likely_bytes=likely,
                    free_bytes=free,
                    waiting_bytes=still_to_write[device],
                    exports=count,
                )
    except OSError:
        logger.warning("Could not check the free space for an export", exc_info=True)
    return None
