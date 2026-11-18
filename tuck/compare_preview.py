"""Compare's picture: a few seconds of the export from the playhead, made with its real settings.

It is shown beside the source, so how a size or a quality level looks can be judged before the
whole export is made. Only the picture is encoded. A Size export's piece is encoded once at the
bitrate the whole export starts with: the piece is far smaller than the size, so the retries that
fill it would only spend more bits than the real export does.

Motionade's piece is for judging its frames, so they go straight to a quick, high quality encode
as they are made. The export's own encoder and size would only add a wait.
"""

from __future__ import annotations

import dataclasses
import os
import shutil
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .encoding.runner import EncodeCancelled, FFmpegEngine
from .media_tools import find_ffmpeg
from .models import (
    MIN_SEGMENT_DURATION,
    RC_EXPLICIT_BITRATE,
    EncodePlan,
    Segment,
)

COMPARE_SECONDS = 3.0


@dataclass(frozen=True)
class ComparePreview:
    path: Path
    # where the piece starts in the export, and how long it plays
    start: float
    seconds: float
    width: int
    height: int


def compare_start(total: float, at: float, length: float = COMPARE_SECONDS) -> float:
    """Where the piece starts: at `at`, or early enough that it still runs `length` near the end."""
    return max(0.0, min(at, total - length))


def export_window(segments: list[Segment], start: float, length: float) -> list[Segment]:
    """The export's segments from `start` for `length` seconds of the export, as a timeline of
    their own that starts at zero. A placed timeline keeps its gaps, which export as black."""
    end = start + length
    window: list[Segment] = []
    if segments and segments[0].timeline_start is not None:
        for segment in segments:
            at = float(segment.timeline_start or 0.0)
            low, high = max(at, start), min(at + segment.duration, end)
            if high - low >= MIN_SEGMENT_DURATION:
                window.append(
                    Segment(segment.start + low - at, segment.start + high - at, low - start)
                )
        return window
    elapsed = 0.0
    for segment in segments:
        low, high = max(elapsed, start), min(elapsed + segment.duration, end)
        if high - low >= MIN_SEGMENT_DURATION:
            window.append(Segment(segment.start + low - elapsed, segment.start + high - elapsed))
        elapsed += segment.duration
    return window


def piece_plan(plan: EncodePlan, window: list[Segment], output: Path) -> EncodePlan:
    """`plan` for the window alone, picture only, encoded once at the export's own rate."""
    rate = (
        {"rate_control": RC_EXPLICIT_BITRATE, "explicit_bitrate": plan.video_bitrate}
        if plan.aims_for_size
        else {}
    )
    return dataclasses.replace(
        plan,
        segments=window,
        segment_part=None,
        trim_start=0.0,
        trim_end=0.0,
        output=str(output),
        audio_enabled=False,
        audio_bitrate=0,
        audio_tracks=[],
        source_audio_tracks=None,
        source_audio_segments=None,
        mix_audio_tracks=False,
        even_out_loudness=False,
        copy_audio=False,
        keep_file_dates=False,
        replace_existing=True,
        **rate,
    )


class _PieceMaker(Protocol):
    def encode(self, plan: EncodePlan) -> Path: ...

    def cancel(self) -> None: ...


class _MotionadePiece:
    """Motionade's frames for `plan`, encoded as they are made."""

    def __init__(self) -> None:
        self._stop = threading.Event()

    def cancel(self) -> None:
        self._stop.set()

    def _check(self) -> None:
        if self._stop.is_set():
            raise EncodeCancelled("A newer preview started")

    def encode(self, plan: EncodePlan) -> Path:
        from .encoding.command import motionade_preview_command
        from .motionade.chain import motionade_chain
        from .motionade.job import prepare_motionade

        ffmpeg = find_ffmpeg()
        if ffmpeg is None:
            raise ValueError("FFmpeg wasn't found")
        if plan.motionade is None or plan.source_info is None:
            raise ValueError("A Motionade preview needs its settings")
        rate = motionade_chain(plan.motionade, plan.source_info).output_rate
        final = Path(plan.output)
        # the engine's job and logs sit next to what it writes
        workspace = final.with_name(f".{final.stem}")
        workspace.mkdir()
        try:
            output = workspace / final.name
            command = motionade_preview_command(plan, ffmpeg, rate, output)
            prepare_motionade(
                plan, output, self._check, lambda _done: None, ffmpeg, final_command=command
            )
            os.replace(output, final)
        finally:
            shutil.rmtree(workspace, ignore_errors=True)
        return final


class ComparePreviews:
    """Makes one piece at a time: a new one, or cancel(), stops the one before it."""

    def __init__(
        self,
        cache_dir: Callable[[], Path],
        engine_factory: Callable[[], FFmpegEngine] = FFmpegEngine,
    ) -> None:
        self._cache_dir = cache_dir
        self._engine_factory = engine_factory
        self._lock = threading.Lock()
        self._engine: _PieceMaker | None = None
        self._generation = 0
        self._swept = False

    def _folder(self) -> Path:
        root = self._cache_dir() / "compare-previews"
        root.mkdir(parents=True, exist_ok=True)
        if not self._swept:
            # pieces left by an earlier run of Tuck are never shown again
            for stale in root.glob("compare-*.mp4"):
                stale.unlink(missing_ok=True)
            for folder in root.glob(".*"):
                shutil.rmtree(folder, ignore_errors=True)
            self._swept = True
        return root

    def make(self, plan: EncodePlan, at: float, length: float = COMPARE_SECONDS) -> ComparePreview:
        total = plan.effective_duration
        start = compare_start(total, at, length)
        window = export_window(plan.effective_segments, start, length)
        if not window:
            raise ValueError("The export has no video here to compare.")
        engine: _PieceMaker = (
            _MotionadePiece() if plan.motionade is not None else self._engine_factory()
        )
        with self._lock:
            older, self._engine = self._engine, engine
            self._generation += 1
            generation = self._generation
            output = self._folder() / f"compare-{uuid.uuid4().hex}.mp4"
        if older is not None:
            older.cancel()
        try:
            result = engine.encode(piece_plan(plan, window, output))
            with self._lock:
                if self._generation != generation:
                    raise EncodeCancelled("A newer preview started")
        except BaseException:
            output.unlink(missing_ok=True)
            raise
        finally:
            with self._lock:
                if self._engine is engine:
                    self._engine = None
        seconds = min(length, total - start)
        return ComparePreview(
            path=Path(result),
            start=start,
            seconds=seconds,
            width=plan.target_width,
            height=plan.target_height,
        )

    def cancel(self) -> bool:
        with self._lock:
            self._generation += 1
            engine, self._engine = self._engine, None
        if engine is not None:
            engine.cancel()
        return engine is not None
