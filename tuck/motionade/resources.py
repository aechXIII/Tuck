"""How much memory a Motionade export may take, and how many pictures it renders at once.

The numbers leave room rather than set hard limits. On Windows the graphics card's buffers count
against commit too, so memory, commit and graphics memory each get their own budget. When even
the fewest workers don't fit, the export starts with them anyway: free graphics memory and
memory are only a reading of the moment, Windows can move other programs' memory aside, and the
memory guard below stops an export that really runs out.
"""

from __future__ import annotations

import ctypes
import math
import os
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

MIB = 1024**2
GIB = 1024**3
REFERENCE_PIXELS = 2560 * 1440
SYSTEM_RESERVE = 2 * GIB
DEVICE_RESERVE = GIB
POOL_BYTES = 256 * MIB
MIN_CACHE = 256 * MIB
MAX_CACHE = 4 * GIB
NATIVE_READ_AHEAD = 64
# graphics memory, measured 5 Dec on an RTX 4080 SUPER (Windows, NVENC) over 25 exports at 1080p
# and 1440p, 2 to 11 workers, 11 to 41 windows and each search: the engine's and FFmpeg's
# contexts take a fixed part, the rest grows with the picture, the GPU slots (each holds its
# windows' accumulators) and a little with the workers. With the margin the estimate came out
# 1.45 to 1.95 times the measured peak of the whole export
DEVICE_FIXED = 768 * MIB
DEVICE_MARGIN = Fraction(5, 4)
# the buffers also count against commit, measured at up to 1.7 times their real size beside
# the planned memory, so commit keeps one and a half times the estimate
DEVICE_COMMIT = Fraction(3, 2)
# the worker's exit codes for a memory stop, so the export can say so without its traceback
LOW_MEMORY_EXIT = 17
MEMORY_UNREAD_EXIT = 18
LOW_MEMORY = "The computer ran low on memory. Close other apps and try again."
MEMORY_UNREAD = "Couldn't check how much memory is free. Try again."


class MotionadeMemoryError(ValueError):
    """A memory failure in the Exports panel's words; `detail` keeps the system's words for Copy
    details, and `exit_code` is what the worker exits with."""

    def __init__(self, message: str, detail: str = "", exit_code: int = LOW_MEMORY_EXIT) -> None:
        super().__init__(message)
        self.detail = detail
        self.exit_code = exit_code


def _gigabytes(size: int) -> str:
    # rounded down, so 1.97 GiB free never reads as the 2 GB it needs
    tenths = max(0, size) * 10 // GIB
    return f"{tenths // 10} GB" if tenths % 10 == 0 else f"{tenths / 10:.1f} GB"


@dataclass(frozen=True)
class MemorySnapshot:
    available_ram_bytes: int
    commit_headroom_bytes: int | None
    available_vram_bytes: int | None


@dataclass(frozen=True)
class ResourceBudget:
    workers: int
    cache_bytes: int
    source_frames: int
    gpu_slots: int
    behind_frames: int
    ahead_frames: int
    host_bytes: int
    gpu_bytes: int
    commit_bytes: int
    vram_known: bool
    # what didn't fit even with the fewest workers: "graphics memory", "memory" or "commit"
    short_of: str | None = None


def _gpu_slots(workers: int, cpu_only: bool) -> int:
    """Output pictures the GPU renders at once.

    Each slot holds one output picture from its first phase to its last, including the CPU
    work of each phase, so with Standard search two slots stayed full while the CPU was half
    idle. Four slots made Standard exports 9 to 14% faster at 1440p on a 16-thread CPU, gave
    identical output, and did not slow Fast, Light or single-stage exports. Eight slots were no
    faster than four.
    """
    if workers < 4:
        return 1
    return 2 if cpu_only or workers < 8 else 4


def plan_resources(
    snapshot: MemorySnapshot,
    width: int,
    height: int,
    frame_bytes: int,
    source_rate: Fraction,
    output_rate: Fraction,
    exposure_windows: int,
    *,
    source_padding_frames: int = 0,
    max_workers: int | None = None,
    refined_search: bool = False,
    gpu_search: bool = False,
    cpu_only: bool = False,
) -> ResourceBudget:
    """Reserve source/cache/pool memory and estimated device-backed private commit together."""
    if (
        type(width) is not int
        or type(height) is not int
        or min(width, height) <= 0
        or type(frame_bytes) is not int
        or frame_bytes < width * height
    ):
        raise ValueError("Motion received invalid frame dimensions or byte size")
    if source_rate <= 0 or output_rate <= 0 or not 1 <= exposure_windows <= 64:
        raise ValueError("Motion received invalid frame rates or exposure windows")
    if type(source_padding_frames) is not int or source_padding_frames < 0:
        raise ValueError("Motion received invalid source frame padding")
    host_limit = snapshot.available_ram_bytes - SYSTEM_RESERVE
    commit_limit = (
        None
        if snapshot.commit_headroom_bytes is None
        else snapshot.commit_headroom_bytes - SYSTEM_RESERVE
    )
    if host_limit <= 0 or (commit_limit is not None and commit_limit <= 0):
        commit = snapshot.commit_headroom_bytes
        left = (
            snapshot.available_ram_bytes
            if commit is None
            else min(commit, snapshot.available_ram_bytes)
        )
        raise MotionadeMemoryError(
            f"Not enough memory left to start ({_gigabytes(left)}, it needs "
            f"{_gigabytes(SYSTEM_RESERVE)}). Close other apps and try again.",
            "Not enough available memory or system commit for motion rendering: "
            f"{snapshot.available_ram_bytes / GIB:.2f} GiB memory, "
            + ("commit unknown" if commit is None else f"{commit / GIB:.2f} GiB commit")
            + f" available, {SYSTEM_RESERVE / GIB:.2f} GiB needed",
        )
    vram = None if cpu_only else snapshot.available_vram_bytes
    known = vram is not None
    # with no reading from the card, plan for 8 GiB, and never take that for a measured value
    device_limit = (vram if vram is not None else 8 * GIB) - DEVICE_RESERVE
    pixels = width * height
    cpu_count = os.cpu_count() or 4
    if cpu_only:
        get_affinity = getattr(os, "sched_getaffinity", None)
        if get_affinity is not None:
            cpu_count = len(get_affinity(0))
    minimum = 1 if cpu_only else 2
    most = max(
        minimum,
        min(
            16,
            cpu_count,
            16 * 15 // max(15, exposure_windows),
            16 * REFERENCE_PIXELS // max(REFERENCE_PIXELS, pixels),
            8 if cpu_only else 16 if known else 4,
            max_workers if max_workers is not None else 16,
        ),
    )
    step = max(1, math.ceil(source_rate / output_rate))
    fixed_host = 3 * GIB // 2 + 16 * frame_bytes

    def plan(workers: int) -> ResourceBudget:
        slots = _gpu_slots(workers, cpu_only)
        device = (
            0
            if cpu_only
            else device_bytes(
                pixels,
                frame_bytes,
                exposure_windows,
                workers,
                slots,
                refined_search=refined_search,
                gpu_search=gpu_search,
            )
        )
        device_commit = math.ceil(device * DEVICE_COMMIT)
        # the engine asks for up to min(8 * workers + 1, 64) outputs ahead, so count their source
        # frames, not one window per worker; callbacks running at once can reach both ends of the
        # shutter, so both are kept
        native_window = min(NATIVE_READ_AHEAD, 8 * workers + 1)
        behind = max(32, 2 * source_padding_frames) + step * (native_window + 2)
        ahead = 32
        source_frames = behind + ahead + 1  # the currently requested picture is retained too
        base = fixed_host + source_frames * frame_bytes + POOL_BYTES
        if cpu_only:
            base += workers * exposure_windows * frame_bytes * 4
        host_room = (host_limit - base) // MIB * MIB
        cache = min(GIB if cpu_only else MAX_CACHE, host_room)
        if commit_limit is not None:
            cache = min(cache, (commit_limit - device_commit - base) // MIB * MIB)
        short_of = None
        if device > device_limit:
            short_of = "graphics memory"
        elif cache < MIN_CACHE:
            short_of = "memory" if host_room < MIN_CACHE else "commit"
        cache = max(MIN_CACHE, cache)
        host = base + cache
        return ResourceBudget(
            workers=workers,
            cache_bytes=cache,
            source_frames=source_frames,
            gpu_slots=slots,
            behind_frames=behind,
            ahead_frames=ahead,
            host_bytes=host,
            gpu_bytes=device,
            commit_bytes=host + device_commit,
            vram_known=known,
            short_of=short_of,
        )

    for workers in range(most, minimum, -1):
        budget = plan(workers)
        if budget.short_of is None:
            return budget
    return plan(minimum)


def device_bytes(
    pixels: int,
    frame_bytes: int,
    exposure_windows: int,
    workers: int,
    gpu_slots: int,
    *,
    refined_search: bool,
    gpu_search: bool,
) -> int:
    """Graphics memory the whole export may take, FFmpeg's decoding and encoding included.

    At 1440p the GPU search took about a quarter of a GiB more, plus an eighth per slot; the
    refine pass of Fast and Medium added only about 40 MiB per slot.
    """
    scaled_mib = 512 + (256 if gpu_search else 0) + workers * 32
    slot_mib = 48 + (40 if refined_search else 0) + (128 if gpu_search else 0)
    scaled = (scaled_mib + gpu_slots * slot_mib) * MIB * Fraction(pixels, REFERENCE_PIXELS)
    accumulators = gpu_slots * exposure_windows * 2 * frame_bytes
    return math.ceil((DEVICE_FIXED + scaled + accumulators) * DEVICE_MARGIN)


def describe_budget(snapshot: MemorySnapshot, budget: ResourceBudget) -> str:
    """One log line saying what the plan took from what was free, for reports of slow exports."""

    def gib(value: int) -> str:
        return f"{value / GIB:.1f}"

    def count(number: int, name: str) -> str:
        return f"{number} {name}{'' if number == 1 else 's'}"

    vram = snapshot.available_vram_bytes
    parts = [
        f"{count(budget.workers, 'worker')}, {count(budget.gpu_slots, 'GPU slot')}, "
        f"{budget.cache_bytes // MIB} MiB frame cache",
        f"graphics memory {gib(budget.gpu_bytes)} of {gib(vram)} GiB free"
        if vram is not None
        else f"graphics memory {gib(budget.gpu_bytes)} GiB, free amount unknown",
        f"memory {gib(budget.host_bytes)} of {gib(snapshot.available_ram_bytes)} GiB free",
    ]
    if snapshot.commit_headroom_bytes is not None:
        parts.append(
            f"commit {gib(budget.commit_bytes)} of {gib(snapshot.commit_headroom_bytes)} GiB free"
        )
    line = "Motionade memory plan: " + "; ".join(parts)
    if budget.short_of is not None:
        line += f"; short of {budget.short_of}, so it starts with the fewest workers"
    return line


def linux_memory_snapshot(
    meminfo: str,
    *,
    cgroup_limit: str | None = None,
    cgroup_current: str | None = None,
    overcommit_mode: str = "0",
) -> MemorySnapshot:
    fields = {}
    for line in meminfo.splitlines():
        name, value = line.split(":", 1)
        fields[name] = int(value.split()[0]) * 1024
    available = fields["MemAvailable"]
    if cgroup_limit is not None and cgroup_limit.strip() != "max":
        limit = int(cgroup_limit)
        if limit < 1 << 60:
            available = min(available, max(0, limit - int(cgroup_current or "0")))
    commit = None
    if overcommit_mode.strip() == "2":
        commit = max(0, fields["CommitLimit"] - fields["Committed_AS"])
    return MemorySnapshot(available, commit, None)


def _linux_cgroup_headroom() -> int | None:
    headroom = None
    memberships = Path("/proc/self/cgroup").read_text().splitlines()
    for entry in memberships:
        _, controllers, relative = entry.split(":", 2)
        if controllers == "":
            root = Path("/sys/fs/cgroup")
            names = ("memory.max", "memory.current")
        elif "memory" in controllers.split(","):
            root = Path("/sys/fs/cgroup/memory")
            names = ("memory.limit_in_bytes", "memory.usage_in_bytes")
        else:
            continue
        current = (root / relative.lstrip("/")).resolve()
        root = root.resolve()
        if not current.is_relative_to(root):
            continue
        while current.is_relative_to(root):
            limit_file, used_file = (current / name for name in names)
            if limit_file.is_file() and used_file.is_file():
                limit = limit_file.read_text().strip()
                if limit != "max" and int(limit) < 1 << 60:
                    free = max(0, int(limit) - int(used_file.read_text()))
                    headroom = free if headroom is None else min(headroom, free)
            if current == root:
                break
            current = current.parent
    return headroom


def _windows_memory_snapshot() -> MemorySnapshot:
    from ctypes import wintypes

    class Performance(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            *[
                (name, ctypes.c_size_t)
                for name in (
                    "commit_total",
                    "commit_limit",
                    "commit_peak",
                    "physical_total",
                    "physical_available",
                    "system_cache",
                    "kernel_total",
                    "kernel_paged",
                    "kernel_nonpaged",
                    "page_size",
                )
            ],
            ("handles", wintypes.DWORD),
            ("processes", wintypes.DWORD),
            ("threads", wintypes.DWORD),
        ]

    api = ctypes.WinDLL("psapi", use_last_error=True).GetPerformanceInfo
    api.argtypes = [ctypes.POINTER(Performance), wintypes.DWORD]
    api.restype = wintypes.BOOL
    status = Performance()
    status.cb = ctypes.sizeof(status)
    if not api(ctypes.byref(status), status.cb):
        raise ctypes.WinError(ctypes.get_last_error())
    return MemorySnapshot(
        status.physical_available * status.page_size,
        max(0, status.commit_limit - status.commit_total) * status.page_size,
        None,
    )


def _available_vram() -> int | None:
    executable = shutil.which("nvidia-smi")
    if executable is None:
        return None
    try:
        result = subprocess.run(
            [executable, "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    try:
        rows = result.stdout.strip().splitlines()
        # the engine doesn't say which card it runs on, so with several cards there's no reading
        return int(rows[0]) * MIB if len(rows) == 1 else None
    except ValueError:
        return None


def read_memory_snapshot(*, query_vram: bool = True) -> MemorySnapshot:
    if os.name == "nt":
        snapshot = _windows_memory_snapshot()
    else:
        snapshot = linux_memory_snapshot(
            Path("/proc/meminfo").read_text(),
            overcommit_mode=Path("/proc/sys/vm/overcommit_memory").read_text(),
        )
        headroom = _linux_cgroup_headroom()
        if headroom is not None:
            snapshot = MemorySnapshot(
                min(snapshot.available_ram_bytes, headroom), snapshot.commit_headroom_bytes, None
            )
    return MemorySnapshot(
        snapshot.available_ram_bytes,
        snapshot.commit_headroom_bytes,
        _available_vram() if query_vram else None,
    )


def ensure_headroom(snapshot: MemorySnapshot) -> None:
    """Stop source requests before external load exhausts the remaining host memory."""
    if snapshot.commit_headroom_bytes is not None and snapshot.commit_headroom_bytes < 256 * MIB:
        raise MotionadeMemoryError(LOW_MEMORY, "Available system commit fell below 256 MiB")
    if snapshot.available_ram_bytes < 256 * MIB:
        raise MotionadeMemoryError(LOW_MEMORY, "Available system memory fell below 256 MiB")


class MemoryGuard:
    def __init__(
        self,
        *,
        snapshot: Callable[[], MemorySnapshot] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._snapshot = snapshot or (lambda: read_memory_snapshot(query_vram=False))
        self._clock = clock
        self._next_check = float("-inf")
        self._lock = threading.Lock()
        self._failure: ValueError | None = None

    def check(self) -> None:
        # the engine asks from several threads at once; read the counters twice a second at most
        with self._lock:
            if self._failure is not None:
                raise self._failure
            now = self._clock()
            if now < self._next_check:
                return
            self._next_check = now + 0.5
            try:
                snapshot = self._snapshot()
            except (OSError, KeyError, ValueError) as exc:
                self._failure = MotionadeMemoryError(
                    MEMORY_UNREAD,
                    f"Could not read available system memory: {exc}",
                    MEMORY_UNREAD_EXIT,
                )
                raise self._failure from exc
            try:
                ensure_headroom(snapshot)
            except ValueError as exc:
                self._failure = exc
                raise
