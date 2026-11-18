"""Each kept stretch of the timeline made on its own, into one continuous encoder input.

A placed timeline keeps its gaps: the frames between its segments are written as black, as
every other export of a placed timeline writes them."""

from __future__ import annotations

import contextlib
import errno
import math
import os
import shutil
import subprocess
import tempfile
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from fractions import Fraction
from pathlib import Path

from ..media_libraries import load_media_libraries
from ..models import EncodePlan, Segment
from .diagnostics import read_tail
from .timing import timeline_duration

RenderSection = Callable[[EncodePlan, Path, Callable[[], None], Callable[[float], None], str], None]


@dataclass(frozen=True)
class Section:
    plan: EncodePlan
    first_frame: int
    frame_count: int
    # black frames written before it: the gap a placed timeline leaves before this segment
    gap_before: int = 0


def _exact(value: float) -> Fraction:
    return Fraction(str(value)).limit_denominator(1_000_000_000)


def section_plans(plan: EncodePlan, rate: Fraction) -> Iterator[Section]:
    segments = plan.effective_segments
    placed = bool(segments) and segments[0].timeline_start is not None
    kept: list[Segment] = []
    for segment in segments:
        previous = kept[-1] if kept else None
        touching = previous is not None and previous.end == segment.start
        if previous is not None and touching and placed:
            # placed segments join only where the timeline runs on without a gap
            touching = previous.timeline_start is not None and segment.timeline_start == (
                previous.timeline_start + previous.duration
            )
        if previous is not None and touching:
            kept[-1] = Segment(previous.start, segment.end, previous.timeline_start)
        else:
            kept.append(segment)
    cursor = Fraction(0)
    written = 0
    for segment in kept:
        start, end = _exact(segment.start), _exact(segment.end)
        if placed:
            cursor = _exact(float(segment.timeline_start or 0))
        first = math.ceil(cursor * rate)
        next_cursor = cursor + end - start
        count = math.ceil(next_cursor * rate) - first
        if count > 0:
            # keep the whole timeline's frame phase rather than rounding each stretch on its own,
            # which would drift picture from sound at every cut
            selected_start = float(start + Fraction(first) / rate - cursor)
            selected = Segment(selected_start, segment.end)
            yield Section(
                replace(
                    plan, segments=[selected], trim_start=selected.start, trim_end=selected.end
                ),
                first,
                count,
                max(0, first - written),
            )
            written = first + count
        cursor = next_cursor


def render_sections(
    plan: EncodePlan,
    output: Path,
    check_cancel: Callable[[], None],
    progress: Callable[[float], None],
    ffmpeg: str,
    render_one: RenderSection,
    rate: Fraction,
    *,
    final_command: list[str] | None = None,
) -> None:
    load_media_libraries()
    import av

    from .worker import _encoder_command

    info = plan.source_info
    if info is None:
        raise ValueError("Motionade needs the recording's details")
    sections = list(section_plans(plan, rate))
    total = sum(s.frame_count + s.gap_before for s in sections)
    if total <= 0:
        raise ValueError("Motionade needs at least one output frame")
    # full-range black, as the worker's frames are full range
    black = bytes(info.width * info.height) + bytes([128]) * (info.width * info.height // 2)
    command = final_command or _encoder_command(ffmpeg, info.width, info.height, rate, None, output)
    log_path = output.with_suffix(".encode.log")
    encoder: subprocess.Popen[bytes] | None = None
    stopped = threading.Event()
    cancellations: list[BaseException] = []

    def watch_cancel() -> None:
        while not stopped.wait(0.1):
            try:
                check_cancel()
            except BaseException as exc:
                cancellations.append(exc)
                if encoder is not None and encoder.poll() is None:
                    with contextlib.suppress(ProcessLookupError):
                        encoder.kill()
                return

    def check() -> None:
        if cancellations:
            raise cancellations[0]
        check_cancel()
        if encoder is not None and encoder.poll() is not None:
            raise ValueError("SVP section encoder stopped: " + read_tail(log_path, 1500).strip())

    watcher = threading.Thread(target=watch_cancel, name="svp-sections-cancel", daemon=True)
    watcher.start()
    try:
        with tempfile.TemporaryDirectory(prefix="svp-sections-", dir=output.parent) as temporary:
            directory = Path(temporary).resolve()
            if not directory.is_relative_to(output.parent.resolve()):
                raise ValueError("SVP section workspace is outside the export directory")
            done = 0
            for index, section in enumerate(sections):
                check()
                expected = math.ceil(timeline_duration(section.plan) * rate)
                # Keep only one lossless section on disk. Reserve a conservative
                # raw-frame bound rather than depending on FFV1 compression.
                raw_bound = math.ceil(expected * info.width * info.height * 1.5 * 1.1)
                # Staged/two-pass exports append a second lossless copy while
                # the current section still exists. Existing staged bytes are
                # already excluded from the filesystem's reported free space.
                needed = raw_bound * (2 if final_command is None else 1) + 64 * 1024**2
                if shutil.disk_usage(directory).free < needed:
                    raise ValueError("Not enough free disk space for this lossless SVP section")
                part = directory / f"part-{index}.nut"
                render_one(
                    section.plan,
                    part,
                    check,
                    lambda value, before=done, count=section.frame_count: progress(
                        (before + value * count * 0.9) / total
                    ),
                    ffmpeg,
                )
                check()
                if encoder is None:
                    with log_path.open("wb") as log:
                        encoder = subprocess.Popen(
                            command,
                            stdin=subprocess.PIPE,
                            stdout=subprocess.DEVNULL,
                            stderr=log,
                            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                        )
                if encoder.stdin is None:
                    raise RuntimeError("SVP section encoder input is unavailable")
                for _gap in range(section.gap_before):
                    check()
                    encoder.stdin.write(black)
                done += section.gap_before
                count = 0
                with av.open(str(part)) as container:
                    for count, frame in enumerate(container.decode(video=0), start=1):
                        check()
                        if (frame.width, frame.height) != (info.width, info.height):
                            raise ValueError("SVP section dimensions changed")
                        if (
                            frame.pts is None
                            or frame.time_base is None
                            or (Fraction(frame.pts) * frame.time_base != Fraction(count - 1) / rate)
                        ):
                            raise ValueError("SVP section frame timestamps changed")
                        if count <= section.frame_count:
                            encoder.stdin.write(frame.to_ndarray(format="yuv420p").tobytes())
                            progress((done + section.frame_count * 0.9 + count * 0.1) / total)
                # Decimal serialization can cause the single-section renderer to
                # produce one unused tail frame. Never append it to the global clock.
                if count != expected or not section.frame_count <= count <= section.frame_count + 1:
                    raise ValueError("SVP section returned an unexpected frame count")
                part.unlink()
                done += section.frame_count
            if encoder is None or encoder.stdin is None:
                raise RuntimeError("SVP section encoder did not start")
            encoder.stdin.close()
            code = encoder.wait(timeout=120)
            check_cancel()
            if cancellations:
                raise cancellations[0]
            if code != 0:
                raise ValueError("SVP section encoder failed: " + read_tail(log_path, 1500).strip())
            progress(1.0)
    except (OSError, subprocess.TimeoutExpired) as exc:
        if cancellations:
            raise cancellations[0] from None
        check_cancel()
        if isinstance(exc, OSError) and exc.errno not in {errno.EPIPE, errno.EINVAL, errno.EBADF}:
            raise
        raise ValueError(
            "SVP section encoder stopped: " + (read_tail(log_path, 1500).strip() or str(exc))
        ) from exc
    finally:
        stopped.set()
        if encoder is not None:
            if encoder.poll() is None:
                encoder.kill()
            encoder.wait(timeout=15)
            if encoder.stdin is not None:
                try:
                    encoder.stdin.close()
                except OSError as exc:
                    # Windows may report EINVAL when flushing the killed
                    # consumer's pipe. Preserve the original cancellation.
                    if exc.errno not in {errno.EPIPE, errno.EINVAL, errno.EBADF}:
                        raise
        watcher.join()
