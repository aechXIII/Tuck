"""Compare's picture: a few seconds of the export from the playhead, made with its real settings.

It is shown beside the source, so how a size or a quality level looks can be judged before the
whole export is made. Only the picture is encoded. A Size export's piece is encoded once at the
bitrate the whole export starts with: the piece is far smaller than the size, so the retries that
fill it would only spend more bits than the real export does.

Motionade's piece comes in two steps. Its frames go straight to a quick, high quality encode as
they are made, which shows the motion soon, and into a lossless copy. The copy is then encoded
with the export's real settings, which shows what the size does to the picture, and a change to
only those settings doesn't need the frames again.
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


@dataclass
class ComparePreviewProgress:
    """How far the piece being made has come. Only Motionade's piece reports frames."""

    piece: int
    # where the piece sits in the export
    start: float = 0.0
    seconds: float = 0.0
    made: int = 0
    total: int = 0
    # the made frame at the playhead, saved while the rest are still being made
    still: Path | None = None
    still_read: bool = False


@dataclass(frozen=True)
class _KeptFrames:
    """Motionade's lossless frames for a window, kept for the piece's second step."""

    key: tuple[str, list[Segment], object]
    video: Path
    folder: Path


class _PieceMaker(Protocol):
    def encode(self, plan: EncodePlan) -> Path: ...

    def cancel(self) -> None: ...


class _MotionadePiece:
    """Motionade's frames for `plan`, encoded as they are made."""

    def __init__(
        self,
        into_piece: float,
        on_frames: Callable[[int, int], None],
        on_still: Callable[[Path], None],
        on_kept: Callable[[Path, Path], None],
    ) -> None:
        self._stop = threading.Event()
        self._into_piece = into_piece
        self._on_frames = on_frames
        self._on_still = on_still
        self._on_kept = on_kept

    def cancel(self) -> None:
        self._stop.set()

    def _check(self) -> None:
        if self._stop.is_set():
            raise EncodeCancelled("A newer preview started")

    def encode(self, plan: EncodePlan) -> Path:
        from .encoding.command import motionade_preview_command, motionade_still_command
        from .motionade.chain import motionade_chain
        from .motionade.job import MotionadeStill, prepare_motionade

        ffmpeg = find_ffmpeg()
        if ffmpeg is None:
            raise ValueError("FFmpeg wasn't found")
        if plan.motionade is None or plan.source_info is None:
            raise ValueError("A Motionade preview needs its settings")
        rate = motionade_chain(plan.motionade, plan.source_info).output_rate
        total = max(1, round(plan.effective_duration * rate))
        self._on_frames(0, total)
        final = Path(plan.output)
        # the engine's job and logs sit next to what it writes; the frames stay for the next step
        workspace = final.with_name(f".{final.stem}")
        workspace.mkdir()
        try:
            output = workspace / final.name
            frames = workspace / "frames.nut"
            command = motionade_preview_command(plan, ffmpeg, rate, frames, output)
            made_still = workspace / "still.png"

            def still_ready() -> None:
                # beside the piece, since the page shows it after the workspace is gone
                shown = final.with_suffix(".png")
                os.replace(made_still, shown)
                self._on_still(shown)

            prepare_motionade(
                plan,
                output,
                self._check,
                lambda done: self._on_frames(round(done * total), total),
                ffmpeg,
                final_command=command,
                still=MotionadeStill(
                    index=int(self._into_piece * rate),
                    command=motionade_still_command(plan, ffmpeg, rate, made_still),
                    ready=still_ready,
                ),
            )
            os.replace(output, final)
        except BaseException:
            shutil.rmtree(workspace, ignore_errors=True)
            raise
        self._on_kept(frames, workspace)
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
        self._progress: ComparePreviewProgress | None = None
        self._frames: _KeptFrames | None = None
        self._generation = 0
        self._swept = False

    def _folder(self) -> Path:
        root = self._cache_dir() / "compare-previews"
        root.mkdir(parents=True, exist_ok=True)
        if not self._swept:
            # pieces left by an earlier run of Tuck are never shown again
            for stale in root.glob("compare-*.*"):
                stale.unlink(missing_ok=True)
            for folder in root.glob(".*"):
                shutil.rmtree(folder, ignore_errors=True)
            self._swept = True
        return root

    def _start_progress(self, progress: ComparePreviewProgress | None) -> None:
        """Call with the lock held. A picture nobody asked for has no other owner."""
        older, self._progress = self._progress, progress
        if older is not None and older.still is not None and not older.still_read:
            older.still.unlink(missing_ok=True)

    def progress(self) -> ComparePreviewProgress | None:
        """The piece being made or last made. Whoever reads a picture now owns its file."""
        with self._lock:
            if self._progress is None:
                return None
            self._progress.still_read = self._progress.still is not None
            return dataclasses.replace(self._progress)

    def make(
        self,
        plan: EncodePlan,
        at: float,
        length: float = COMPARE_SECONDS,
        piece: int = 0,
        encoded: bool = False,
    ) -> ComparePreview:
        """`encoded` asks for Motionade's second step, the export's own encode of the piece."""
        total = plan.effective_duration
        start = compare_start(total, at, length)
        window = export_window(plan.effective_segments, start, length)
        if not window:
            raise ValueError("The export has no video here to compare.")
        generation = 0

        def on_frames(made: int, frames: int) -> None:
            with self._lock:
                if self._generation == generation and self._progress is not None:
                    self._progress.made, self._progress.total = made, frames

        def on_still(path: Path) -> None:
            with self._lock:
                if self._generation == generation and self._progress is not None:
                    self._progress.still = path
                    return
            path.unlink(missing_ok=True)

        frames_key = (plan.source, window, plan.motionade)

        def on_kept(video: Path, folder: Path) -> None:
            kept = _KeptFrames(frames_key, video, folder)
            with self._lock:
                current = self._generation == generation
                replaced = self._frames if current else kept
                if current:
                    self._frames = kept
            if replaced is not None:
                shutil.rmtree(replaced.folder, ignore_errors=True)

        engine: _PieceMaker
        if plan.motionade is not None and not encoded:
            engine = _MotionadePiece(at - start, on_frames, on_still, on_kept)
        else:
            encoder = self._engine_factory()
            with self._lock:
                frames = self._frames
            if encoded and frames is not None and frames.key == frames_key:
                encoder.motionade_frames = frames.video
            engine = encoder
        with self._lock:
            older, self._engine = self._engine, engine
            self._generation += 1
            generation = self._generation
            self._start_progress(ComparePreviewProgress(piece, start, min(length, total - start)))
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
            self._start_progress(None)
            frames, self._frames = self._frames, None
        if engine is not None:
            engine.cancel()
        if frames is not None:
            shutil.rmtree(frames.folder, ignore_errors=True)
        return engine is not None
