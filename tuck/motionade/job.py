"""A Motionade export: the worker's job, and the worker run that makes the export's frames.

The worker runs open-svpflow in its own process. It reads the recording through FFmpeg (or its own
decoder when nothing needs converting), makes the in-between frames, pre-blends and blends them,
and writes them as lossless full-range BT.709 video that the export then encodes. Keeping them
lets a size retry or a second pass encode again without making them again.
"""

from __future__ import annotations

import contextlib
import json
import logging
import math
import os
import queue
import subprocess
import sys
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass
from fractions import Fraction
from pathlib import Path

from ..models import EncodePlan, VideoInfo
from ..packaged import is_frozen
from .chain import Chain, motionade_chain, source_frame_bounds
from .diagnostics import read_tail, save_failure
from .direct_decode import HARDWARE_DECODERS, INTEL_DECODERS, DirectDecode
from .engine import RUNTIME_ABI, find_engine
from .resources import (
    LOW_MEMORY,
    LOW_MEMORY_EXIT,
    MEMORY_UNREAD,
    MEMORY_UNREAD_EXIT,
    MemorySnapshot,
    MotionadeMemoryError,
    ResourceBudget,
    describe_budget,
    plan_resources,
    read_memory_snapshot,
)
from .sections import render_sections
from .source_origin import source_origin_tick
from .strings import svp_options
from .timing import timeline_duration

logger = logging.getLogger(__name__)
# blur's own threshold, which Auto uses until it measures the repeats itself
AUTO_DEDUP_THRESHOLD = 0.001


def _selection(plan: EncodePlan, chain: Chain) -> tuple[int, int, int]:
    """The recording's frame range and the output frame count for one continuous stretch."""
    segments = plan.effective_segments
    if len(segments) != 1:
        raise ValueError("Motionade makes one continuous stretch at a time")
    segment = segments[0]
    start, end = source_frame_bounds(segment.start, segment.end, chain.source_rate)
    # rounding to the recording's frames never moves the output clock against the sound
    return start, end, math.ceil(timeline_duration(plan) * chain.output_rate)


def _full_bt709(info: VideoInfo) -> bool:
    """Whether decoded pictures already are the full-range BT.709 4:2:0 the worker reads."""
    return (
        info.pixel_format in {"yuv420p", "yuvj420p"}
        and (info.color_range == "pc" or info.pixel_format == "yuvj420p")
        and info.color_space == "bt709"
    )


def _source_matrix(info: VideoInfo) -> str:
    """The matrix the pipe's conversion reads the source with; untagged HD counts as BT.709."""
    return {
        "bt709": "bt709",
        "bt470bg": "bt601",
        "smpte170m": "bt601",
    }.get(info.color_space, "bt709" if info.height >= 720 else "bt601")


def _limited_bt709(info: VideoInfo) -> bool:
    """Whether the pipe's only change to each picture is limited to full range BT.709."""
    return (
        info.pixel_format == "yuv420p"
        and info.color_range != "pc"
        and _source_matrix(info) == "bt709"
    )


def _direct_decode(
    info: VideoInfo,
    source: str,
    start: int,
    end: int,
    threads: int,
    *,
    linux_direct: bool = False,
) -> dict[str, object] | None:
    """In-process decode settings when the pipe's filters would pass every picture untouched,
    or would only expand limited-range BT.709 to full range (then software decode with the
    same per-sample tables).

    TUCK_SVP_DECODE=pipe keeps the FFmpeg pipe and =software skips the hardware decoder; both
    exist for comparisons. The worker still falls back to the pipe by itself when needed.
    """
    mode = os.environ.get("TUCK_SVP_DECODE", "auto")
    full = _full_bt709(info)
    limited = not full and _limited_bt709(info)
    if (
        mode not in {"auto", "software"}
        or info.variable_frame_rate
        or not (full or limited)
        or info.display_rotation
        or info.width % 2
        or info.height % 2
        or end <= start
    ):
        return None
    hardware = (
        not limited
        and mode == "auto"
        and (
            (linux_direct and info.video_codec in INTEL_DECODERS)
            if sys.platform == "linux"
            else info.video_codec in HARDWARE_DECODERS
        )
    )
    return DirectDecode(Path(source), start, end - start, hardware, threads, limited).to_payload()


def _decode_filters(
    info: VideoInfo,
    rate: Fraction,
    start: int,
    end: int,
    pad: int,
    *,
    leading: int = 0,
    origin: int = 0,
) -> str:
    filters: list[str] = []
    if origin:
        # the count starts at the first picture PyAV decodes, the first keyframe of a video cut
        # without starting on one; FFmpeg 7.1's HEVC decoder also shows the pictures before it,
        # built on gray
        filters.append(f"trim=start={float((origin - Fraction(1, 2)) / rate):.6f}")
    if info.variable_frame_rate:
        # SVP needs evenly spaced frames; trim counts frames on that even clock
        filters.append(f"fps={rate.numerator}/{rate.denominator}")
    if leading:
        filters.append(f"tpad=start={leading}:start_mode=clone")
    filters += [
        "tpad=stop=-1:stop_mode=clone",
        f"trim=start_frame={start}:end_frame={end}",
        "setpts=PTS-STARTPTS",
    ]
    full_bt709 = _full_bt709(info)
    if not full_bt709:
        # the export reads the worker output as full-range BT.709
        matrix = _source_matrix(info)
        source_range = (
            "full"
            if info.color_range == "pc" or info.pixel_format.startswith("yuvj")
            else "limited"
        )
        filters.append(
            f"scale=in_range={source_range}:out_range=full:"
            f"in_color_matrix={matrix}:out_color_matrix=bt709"
        )
    # Fill an audio-only container tail, then extend only the selected last picture. The
    # second trim bounds both pads and prevents exposure from borrowing frames after a cut.
    filters += [
        "format=yuv420p",
        "tpad=stop=-1:stop_mode=clone",
        f"trim=end_frame={end - start + pad}",
    ]
    return ",".join(filters)


def _decode_command(
    plan: EncodePlan,
    chain: Chain,
    ffmpeg: str,
    start: int,
    end: int,
    pad: int,
    *,
    threads: int = 4,
    leading: int = 0,
    origin: int = 0,
) -> list[str]:
    info = plan.source_info
    if info is None:
        raise ValueError("SVP motion requires source information")
    return [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-threads",
        str(threads),
        "-i",
        plan.source,
        "-vf",
        _decode_filters(info, chain.source_rate, start, end, pad, leading=leading, origin=origin),
        "-an",
        "-fps_mode",
        "passthrough",
        "-pix_fmt",
        "yuv420p",
        "-f",
        "rawvideo",
        "pipe:1",
    ]


def _threads(info: VideoInfo, windows: int) -> int:
    """The most frames tested at once; the memory budget may lower it.

    Each in-flight output frame holds one float accumulator per second-blend window. Measured on a
    16 GB card: 16 threads at 2560x1440 with 15 windows peak near 10 GB, and 24 threads overflow.
    """
    pixels = info.width * info.height
    scale = min(1.0, 15 / max(15, windows)) * min(1.0, 2560 * 1440 / max(1, pixels))
    return max(4, min(16, int(16 * scale), os.cpu_count() or 4))


def _lead_in(chain: Chain, start: int) -> tuple[int, int]:
    """Output and source frames to decode before the selection.

    The first picture's exposure then reaches real earlier frames instead of a held copy of the
    first one, so a section that starts mid-flick blurs like the frames after it.
    """
    ratio = chain.source_rate / chain.output_rate
    for frames in range(1, 13):
        sources = frames * ratio
        if sources.denominator == 1:
            return (frames, int(sources)) if sources <= start else (0, 0)
    return 0, 0


def _source_padding(chain: Chain, selected_frames: int, output_count: int) -> int:
    # the native duration ends at the last source timestamp, rather than one frame after it
    covered = Fraction(output_count, 1) / chain.output_rate + chain.pad_seconds
    return max(
        math.ceil(chain.pad_seconds * chain.source_rate),
        math.ceil(covered * chain.source_rate) + 1 - selected_frames,
    )


def _resource_plan(
    info: VideoInfo,
    chain: Chain,
    *,
    exposure_windows: int | None = None,
    padding_frames: int | None = None,
    cpu_only: bool = False,
    refined_search: bool = True,
    gpu_search: bool = False,
    snapshot: MemorySnapshot | None = None,
) -> tuple[MemorySnapshot, ResourceBudget]:
    if snapshot is None:
        snapshot = read_memory_snapshot(query_vram=False) if cpu_only else read_memory_snapshot()
    windows = len(chain.final_weights) if exposure_windows is None else exposure_windows
    budget = plan_resources(
        snapshot,
        info.width,
        info.height,
        info.width * info.height * 3 // 2,
        chain.source_rate,
        chain.output_rate,
        windows,
        source_padding_frames=(
            math.ceil(chain.pad_seconds * chain.source_rate)
            if padding_frames is None
            else padding_frames
        ),
        max_workers=_threads(info, windows),
        refined_search=refined_search,
        gpu_search=gpu_search,
        cpu_only=cpu_only,
    )
    return snapshot, budget


def _stream_window(
    info: VideoInfo, chain: Chain, budget: ResourceBudget | None = None
) -> tuple[int, int]:
    if budget is None:
        _, budget = _resource_plan(info, chain)
    return budget.workers, budget.behind_frames


def _worker_cache_mb(payload: Path) -> int:
    job = json.loads(payload.read_text(encoding="utf-8"))
    if not isinstance(job, dict):
        raise ValueError("SVP received an invalid job")
    resources = job.get("resources")
    if resources is None:
        return 1024  # legacy internal jobs have no reservation record
    budget = resources.get("budget") if isinstance(resources, dict) else None
    cache = budget.get("cache_bytes") if isinstance(budget, dict) else None
    if type(cache) is not int or not 256 * 1024**2 <= cache <= 4096 * 1024**2 or cache % 1024**2:
        raise ValueError("SVP received an invalid cache budget")
    return cache // 1024**2


def _stop_worker(process: subprocess.Popen[bytes] | subprocess.Popen[str]) -> None:
    if process.poll() is not None:
        return
    if os.name == "nt":
        # FFmpeg children hold workspace files open after the worker itself has stopped
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(process.pid)],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
                timeout=10,
                check=False,
            )
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
    else:
        process.wait()


def _finish_process(
    process: subprocess.Popen[bytes] | subprocess.Popen[str],
    check_cancel: Callable[[], None],
    label: str,
) -> None:
    try:
        while process.poll() is None:
            check_cancel()
            try:
                process.wait(timeout=0.1)
            except subprocess.TimeoutExpired:
                continue
        if process.returncode == LOW_MEMORY_EXIT:
            raise MotionadeMemoryError(LOW_MEMORY)
        if process.returncode == MEMORY_UNREAD_EXIT:
            raise MotionadeMemoryError(MEMORY_UNREAD, exit_code=MEMORY_UNREAD_EXIT)
        if process.returncode != 0:
            raise ValueError(
                f"Motionade's {label} failed (exit code {process.returncode}). "
                "Check the export log."
            )
    finally:
        _stop_worker(process)


def _exposure(chain: Chain) -> dict[str, object]:
    # the native renderer divides by the weight total; scaling the peak to 1 and rounding away
    # normalization noise keeps equal weights at exactly 1.0, which reproduces the earlier fixed
    # renderer bit for bit
    peak = max(chain.final_weights)
    return {
        "stride": int(chain.interpolation_rate / chain.blend_rate),
        "shares": [round(weight / peak, 12) for weight in chain.final_weights],
        "sharpen": float(chain.sharpen),
    }


@dataclass(frozen=True)
class MotionadeStill:
    """One made frame to save as a picture while the rest are still being made."""

    # counted from the first frame the export keeps
    index: int
    # an FFmpeg that reads the frame from its input and writes the picture
    command: list[str]
    ready: Callable[[], None]


def _run_worker(
    payload: Path,
    output: Path,
    stage_frames: int,
    check_cancel: Callable[[], None],
    on_progress: Callable[[float], None],
    on_still: Callable[[], None] | None = None,
) -> None:
    events: queue.Queue[str | None] = queue.Queue(maxsize=64)
    stopped = threading.Event()
    env = os.environ.copy()
    env["OSVP_CACHE_MB"] = str(_worker_cache_mb(payload))
    log = output.with_suffix(".render.log")
    with log.open("wb") as diagnostics:
        worker_command = (
            [sys.executable, "--motionade-worker", str(payload)]
            if is_frozen()
            else [sys.executable, "-m", "tuck.motionade.worker", str(payload)]
        )
        process = subprocess.Popen(
            worker_command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=diagnostics,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )

    def read_events() -> None:
        if process.stdout is None:
            return
        for line in process.stdout:
            if stopped.is_set():
                break
            events.put(line)
        events.put(None)

    reader = threading.Thread(target=read_events, name="svp-output", daemon=True)
    reader.start()
    finished = False
    try:
        while True:
            check_cancel()
            try:
                line = events.get(timeout=0.1)
            except queue.Empty:
                if process.poll() is not None and not reader.is_alive():
                    break
                continue
            if line is None:
                break
            if len(line) > 8192:
                raise ValueError("SVP returned an oversized progress message")
            event = json.loads(line)
            if (
                not isinstance(event, dict)
                or type(event.get("done")) is not int
                or not 0 <= event["done"] <= stage_frames
            ):
                raise ValueError("SVP returned invalid progress")
            if event.get("type") == "progress" and event.get("total") == stage_frames:
                on_progress(event["done"] / stage_frames)
            elif event.get("type") == "still" and on_still is not None:
                on_still()
            elif event.get("type") == "complete" and event["done"] == stage_frames:
                finished = True
            else:
                raise ValueError("SVP returned an unknown progress message")
        try:
            _finish_process(process, check_cancel, "rendering")
        except ValueError as exc:
            detail = read_tail(log, 1000).strip()
            decode_log = output.with_suffix(".decode.log")
            if decode_log.is_file():
                decode_detail = read_tail(decode_log, 600)
                detail = f"{detail} {decode_detail}".strip()
            if isinstance(exc, MotionadeMemoryError):
                # the row says what happened; the worker's own words go to Copy details
                exc.detail = detail
                raise
            raise ValueError(f"{exc} {detail}".strip()) from exc
        # a numbered output is written in pieces; its first stands for them all
        written = output.with_name(output.name % 0) if "%" in output.name else output
        if not finished or not written.is_file() or written.stat().st_size == 0:
            raise ValueError("Motionade didn't finish the video")
        on_progress(1.0)
    finally:
        stopped.set()
        _stop_worker(process)
        reader.join(timeout=2)
        if process.stdout is not None:
            process.stdout.close()
        # the exit code, read only if the export fails and its record is kept
        try:
            output.with_suffix(".exit.json").write_text(json.dumps(process.returncode))
        except OSError:
            logger.exception("Could not retain SVP exit status")


def prepare_motionade(
    plan: EncodePlan,
    output: Path,
    check_cancel: Callable[[], None],
    on_progress: Callable[[float], None],
    ffmpeg: str,
    *,
    final_command: list[str] | None = None,
    still: MotionadeStill | None = None,
) -> None:
    """Makes the export's frames into `output`, a lossless NUT the export encodes, or hands them
    straight to `final_command`, an FFmpeg that reads them from its input and writes `output`.
    A timeline of several stretches is made in parts and gives no `still`."""
    settings, info = plan.motionade, plan.source_info
    if settings is None or info is None:
        raise ValueError("A Motionade export needs its settings and the recording's details")
    runtime, reason = find_engine()
    if runtime is None:
        raise ValueError(reason)
    chain = motionade_chain(settings, info)
    segments = plan.effective_segments
    placed_late = bool(segments) and (segments[0].timeline_start or 0) > 0
    if len(segments) > 1 or placed_late:
        render_sections(
            plan,
            output,
            check_cancel,
            on_progress,
            ffmpeg,
            _make_stretch,
            chain.output_rate,
            final_command=final_command,
        )
        return
    _make_stretch(
        plan, output, check_cancel, on_progress, ffmpeg, final_command=final_command, still=still
    )


def _make_stretch(
    plan: EncodePlan,
    output: Path,
    check_cancel: Callable[[], None],
    on_progress: Callable[[float], None],
    ffmpeg: str,
    *,
    final_command: list[str] | None = None,
    still: MotionadeStill | None = None,
) -> None:
    settings, info = plan.motionade, plan.source_info
    if settings is None or info is None:
        raise ValueError("A Motionade export needs its settings and the recording's details")
    runtime, reason = find_engine()
    if runtime is None:
        raise ValueError(reason)
    linux = sys.platform == "linux"
    chain = motionade_chain(settings, info)
    start, end, output_count = _selection(plan, chain)
    pad = _source_padding(chain, end - start, output_count)
    single_blend = chain.single_blend_frames
    if linux and single_blend is None:
        raise ValueError(
            "On Linux, Motionade blends an equal, centered window straight from the made frames "
            "for now. Turn off Pre-blend and Sharpening, and use Equal weighting."
        )
    dedup = settings.deduplication
    threshold = (
        None
        if not dedup.enabled
        else dedup.threshold
        if dedup.mode == "custom"
        else AUTO_DEDUP_THRESHOLD
    )
    super_options, vectors, smooth = svp_options(
        settings.interpolation, chain.interpolation_rate, gpu_queues=2, dedup=threshold
    )
    snapshot, budget = _resource_plan(
        info,
        chain,
        exposure_windows=1 if single_blend is not None else None,
        padding_frames=pad if single_blend is not None else None,
        refined_search="refine" in vectors,
    )
    if settings.interpolation.manual is None and vectors.get("exact") is False:
        searched: ResourceBudget | None = None
        # Linux searches exactly until GPU search is tested there
        if not linux:
            try:
                _, searched = _resource_plan(
                    info,
                    chain,
                    exposure_windows=1 if single_blend is not None else None,
                    padding_frames=pad if single_blend is not None else None,
                    refined_search="refine" in vectors,
                    gpu_search=True,
                    snapshot=snapshot,
                )
            except ValueError:
                searched = None
        # a card too small for the search's extra memory keeps its render workers instead. One
        # already short at the fewest workers keeps the search: on a card held to 1 GB free the
        # exact search took 430 s and the GPU search 37 s, since Windows moves memory aside and
        # the exact search slows down far more
        if searched is not None and searched.workers == budget.workers:
            budget = searched
        else:
            del vectors["exact"]
    logger.info(describe_budget(snapshot, budget))
    if "gpu_qn" in smooth:
        smooth["gpu_qn"] = budget.gpu_slots
    threads, behind = _stream_window(info, chain, budget)
    lead_frames, lead_sources = _lead_in(chain, start)
    start -= lead_sources
    decode_threads = min(16, os.cpu_count() or 4) if single_blend is not None else 4
    origin = source_origin_tick(
        Path(plan.source), chain.source_rate, bool(info.variable_frame_rate), ffmpeg, check_cancel
    )
    # keep the recorded span, holds before the first picture included
    leading = max(0, min(end, origin) - start)
    span = end - start
    start = max(0, start - origin)
    end = start + span
    decode: dict[str, object] = {
        "command": _decode_command(
            plan,
            chain,
            ffmpeg,
            start,
            end,
            pad,
            threads=decode_threads,
            leading=leading,
            origin=origin,
        ),
        "behind": behind,
        "ahead": budget.ahead_frames,
    }
    direct = (
        None
        if leading
        else _direct_decode(
            info, plan.source, start, end, decode_threads, linux_direct=single_blend is not None
        )
    )
    if direct is not None:
        decode["direct"] = direct
    payload: dict[str, object] = {
        "output": str(output),
        "runtime": str(runtime),
        "runtime_abi": RUNTIME_ABI,
        "ffmpeg": ffmpeg,
        "width": info.width,
        "height": info.height,
        "source_frames": end - start + pad,
        "source_rate": [chain.source_rate.numerator, chain.source_rate.denominator],
        "output_rate": [chain.output_rate.numerator, chain.output_rate.denominator],
        "interpolation_rate": [
            chain.interpolation_rate.numerator,
            chain.interpolation_rate.denominator,
        ],
        "blend_frames": chain.blend_frames,
        "blend_curve": chain.blend_curve,
        "threads": threads,
        "gpu_queues": budget.gpu_slots,
        "resources": {"snapshot": asdict(snapshot), "budget": asdict(budget)},
        "motion": {
            "super": json.dumps(super_options),
            "vectors": json.dumps(vectors),
            "smooth": json.dumps(smooth),
            "half": settings.interpolation.half_size,
        },
        "decode": decode,
        "stage_rate": [chain.output_rate.numerator, chain.output_rate.denominator],
        "stage_frames": output_count,
        "graph": None,
    }
    if lead_frames:
        payload["output_offset"] = lead_frames
    if final_command is not None:
        payload["final_command"] = final_command
    if still is not None:
        payload["still"] = {
            "index": min(still.index, output_count - 1),
            "command": still.command,
        }
    if single_blend is not None:
        payload.update(exposure=None, blend_frames=single_blend, blend_curve="equal")
    else:
        payload["exposure"] = _exposure(chain)
    job = output.with_suffix(".json")
    job.write_text(json.dumps(payload), encoding="utf-8")
    try:
        _run_worker(
            job,
            output,
            output_count,
            check_cancel,
            on_progress,
            still.ready if still is not None else None,
        )
    except BaseException as exc:
        save_failure(job, output, exc)
        raise
