"""Where Motionade's engine is, and whether its files are the ones its manifest names.

The engine is open-svpflow's three libraries and a manifest with their SHA-256. A packaged Tuck
keeps them in `motionade-engine` beside its executable; a source run looks in the repository, and
`TUCK_MOTIONADE_ENGINE` points either at another folder. Nothing loads unless every hash matches.
"""

from __future__ import annotations

import functools
import hashlib
import json
import os
import sys
from pathlib import Path

from ..packaged import executable_dir, is_frozen

WINDOWS_LIBRARIES = ("open_svpflow.dll", "svpflow1_vs.dll", "svpflow2_vs.dll")
LINUX_LIBRARIES = ("libopen_svpflow.so", "libsvpflow1_vs.so", "libsvpflow2_vs.so")
# Windows builds have the general exposure renderer (2); Linux builds are 4
WINDOWS_RUNTIME_ABI = 2
LINUX_RUNTIME_ABI = 4


def engine_folder() -> Path:
    configured = os.environ.get("TUCK_MOTIONADE_ENGINE")
    if configured:
        return Path(configured)
    if is_frozen():
        return executable_dir() / "motionade-engine"
    return Path(__file__).resolve().parents[2] / "motionade-engine"


def find_engine() -> tuple[Path | None, str]:
    """The checked engine folder, or None and why it can't be used, in words for the user."""
    if sys.platform == "linux":
        return check_engine(engine_folder().resolve(), linux=True)
    if os.name != "nt":
        return None, "Motionade runs on Windows and Linux."
    return check_engine(engine_folder().resolve())


def check_engine(root: Path, *, linux: bool = False) -> tuple[Path | None, str]:
    missing = "Motionade's engine isn't in this build of Tuck. Reinstall Tuck to get it back."
    try:
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, missing
    if (
        not isinstance(manifest, dict)
        or manifest.get("schema") != 1
        or manifest.get("engine") != "svp_match"
    ):
        return None, missing
    abi = manifest.get("abi")
    if abi != (LINUX_RUNTIME_ABI if linux else WINDOWS_RUNTIME_ABI):
        return None, "Motionade's engine is from another version of Tuck. Reinstall Tuck."
    libraries = LINUX_LIBRARIES if linux else WINDOWS_LIBRARIES
    hashes = manifest.get("sha256")
    if not isinstance(hashes, dict) or set(hashes) != set(libraries):
        return None, missing
    for name in libraries:
        try:
            digest = hashlib.sha256()
            with (root / name).open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(block)
        except OSError:
            return None, missing
        if hashes[name] != digest.hexdigest():
            return None, "Motionade's engine files are damaged. Reinstall Tuck."
    return root, ""


def engine_abi(root: Path) -> int:
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    return int(manifest["abi"])


@functools.cache
def engine_status() -> tuple[bool, str]:
    """Whether Motionade can run here, checked once a run: the page asks for it as it opens."""
    root, reason = find_engine()
    return root is not None, reason
