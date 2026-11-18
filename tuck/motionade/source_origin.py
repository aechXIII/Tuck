"""The first presented source picture on the movie's decode grid."""

from __future__ import annotations

import logging
import os
import re
import subprocess
import time
from collections.abc import Callable
from fractions import Fraction
from pathlib import Path

from ..cutting.output_timing import to_ticks
from ..media_libraries import load_media_libraries
from ..probe import first_video_frame

logger = logging.getLogger(__name__)


def _decoded_start(source: Path, rate: Fraction) -> int | None:
    load_media_libraries()
    import av

    with av.open(str(source), timeout=10) as container:
        if len(container.streams.video) != 1:
            return None
        first = first_video_frame(container, container.streams.video[0], 1000)
        if first is None or first.pts is None or first.time_base is None:
            return None
        base = first.time_base
        # FFmpeg moves the input's start in stream ticks before the fps filter sees it
        offset = to_ticks(Fraction(container.start_time or 0, 1_000_000), base)
        return to_ticks((first.pts - offset) * base, 1 / rate)


def source_origin_tick(
    source: Path,
    rate: Fraction,
    variable_rate: bool,
    ffmpeg: str,
    check_cancel: Callable[[], None],
) -> int:
    load_media_libraries()
    from av.error import FFmpegError

    check_cancel()
    try:
        origin = _decoded_start(source, rate)
    except FileNotFoundError:
        return 0  # The ordinary decode reports the missing source.
    except (FFmpegError, OSError, ValueError):
        origin = None
    check_cancel()
    if origin is not None:
        return origin

    filters = "showinfo=checksum=0"
    if variable_rate:
        filters = f"fps={rate},{filters}"
    command = [
        ffmpeg,
        "-nostdin",
        "-hide_banner",
        "-threads",
        "1",
        "-filter_threads",
        "1",
        "-i",
        str(source),
        "-an",
        "-vf",
        filters,
        "-frames:v",
        "1",
        "-f",
        "null",
        "-",
    ]
    with subprocess.Popen(
        command,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    ) as process:
        deadline = time.monotonic() + 30
        try:
            while True:
                check_cancel()
                try:
                    _, stderr = process.communicate(timeout=0.2)
                    break
                except subprocess.TimeoutExpired:
                    if time.monotonic() >= deadline:
                        raise ValueError("Timed out reading the first SVP source picture") from None
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()
    check_cancel()
    clock = re.search(rb"config in time_base: (\d+/\d+)", stderr)
    picture = re.search(rb"\bn:\s*0\s+pts:\s*(-?\d+)", stderr)
    if process.returncode or not clock or not picture:
        logger.debug("SVP source clock probe: %s", stderr[-2000:].decode(errors="replace"))
        raise ValueError(
            "Could not determine the presentation time of the first SVP source picture"
        )
    return to_ticks(int(picture[1]) * Fraction(clock[1].decode()), 1 / rate)
