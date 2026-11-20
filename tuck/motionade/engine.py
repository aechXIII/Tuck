"""Where Motionade's engine is, and whether its files are the ones its manifest names.

The engine is open-svpflow's three libraries, built from Tuck's fork by
`scripts/motionade_engine.py`, and a manifest with their SHA-256. A packaged Tuck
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

from ..media_libraries import load_media_libraries
from ..packaged import executable_dir, is_frozen

WINDOWS_LIBRARIES = ("open_svpflow.dll", "svpflow1_vs.dll", "svpflow2_vs.dll")
LINUX_LIBRARIES = ("libopen_svpflow.so", "libsvpflow1_vs.so", "libsvpflow2_vs.so")
# the fork's C API, the same on Windows and Linux
RUNTIME_ABI = 5
ENGINE_NAME = "open-svpflow"
# the engine is built for x86-64-v3, and an older processor stops on its first AVX2 instruction
CPU_REASON = (
    "Motionade needs a processor with AVX2, which most Intel Core processors from 2013 on and AMD "
    "processors from 2015 on have."
)
# x86-64-v3 as Linux names it; abm is LZCNT
_V3_FLAGS = frozenset({"avx", "avx2", "bmi1", "bmi2", "f16c", "fma", "movbe", "abm"})
_PF_AVX2_INSTRUCTIONS_AVAILABLE = 40


def engine_folder() -> Path:
    configured = os.environ.get("TUCK_MOTIONADE_ENGINE")
    if configured:
        return Path(configured)
    if is_frozen():
        return executable_dir() / "motionade-engine"
    return Path(__file__).resolve().parents[2] / "motionade-engine"


def find_engine() -> tuple[Path | None, str]:
    """The checked engine folder, or None and why it can't be used, in words for the user."""
    if sys.platform != "linux" and os.name != "nt":
        return None, "Motionade runs on Windows and Linux."
    if not cpu_runs_engine():
        return None, CPU_REASON
    if sys.platform == "linux":
        return check_engine(engine_folder().resolve(), linux=True)
    return check_engine(engine_folder().resolve())


@functools.cache
def cpu_runs_engine() -> bool:
    """Whether this processor and system run x86-64-v3 code."""
    if sys.platform == "linux":
        try:
            text = Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return _numpy_says_v3()
        for line in text.splitlines():
            if line.startswith("flags"):
                return set(line.partition(":")[2].split()) >= _V3_FLAGS
        return _numpy_says_v3()
    if _windows_reports_avx2():
        return True
    # an older Windows may not know the AVX2 flag; NumPy asks the processor itself, and this
    # rare path is the only one that loads it at start
    return _numpy_says_v3()


def _windows_reports_avx2() -> bool:
    import ctypes

    return bool(ctypes.windll.kernel32.IsProcessorFeaturePresent(_PF_AVX2_INSTRUCTIONS_AVAILABLE))


def _numpy_says_v3() -> bool:
    load_media_libraries()
    import numpy._core._multiarray_umath as umath

    features = getattr(umath, "__cpu_features__", None)
    if not isinstance(features, dict):
        # nothing to ask, so let the engine try rather than hide Motionade on a guess
        return True
    return all(features.get(name) for name in ("AVX", "AVX2", "FMA3", "F16C"))


def check_engine(root: Path, *, linux: bool = False) -> tuple[Path | None, str]:
    missing = "Motionade's engine isn't in this build of Tuck. Reinstall Tuck to get it back."
    try:
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, missing
    if (
        not isinstance(manifest, dict)
        or manifest.get("schema") != 1
        or manifest.get("engine") != ENGINE_NAME
    ):
        return None, missing
    if manifest.get("abi") != RUNTIME_ABI:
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


@functools.cache
def engine_status() -> tuple[bool, str]:
    """Whether Motionade can run here, checked once a run: the page asks for it as it opens."""
    root, reason = find_engine()
    return root is not None, reason
