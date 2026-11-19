"""Compare's picture: a few seconds of the export from the playhead, made with its real settings.

It is shown beside the source, so how a size or a quality level looks can be judged before the
whole export is made. Only the picture is encoded. A Size export's piece is encoded once at the
bitrate the whole export starts with: the piece is far smaller than the size, so the retries that
fill it would only spend more bits than the real export does.

Motionade's preview comes in two steps. Its frames go straight to a quick, high quality encode as
they are made, which shows the motion soon, and into a lossless copy, both cut into chunks so the
first can play while the run goes on past it. Each chunk's copy is then encoded with the export's
real settings, which shows what the size does to the picture, and a change to only those settings
doesn't need the frames again.
"""

from __future__ import annotations

import dataclasses
import logging
import math
import os
import shutil
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .encoding.runner import EncodeCancelled, FFmpegEngine
from .media_tools import find_ffmpeg
from .models import (
    MIN_SEGMENT_DURATION,
    RC_EXPLICIT_BITRATE,
    EncodePlan,
    Segment,
)

logger = logging.getLogger(__name__)

COMPARE_SECONDS = 3.0
# Motionade's preview goes on past its first chunk this far, while its lossless frames stay within
# this size and half the free space. They were 0.27 to 0.29 bytes a pixel on game recordings: about
# 34 MB a second at 1080p60 and 146 MB at 1080p240
MOTIONADE_PREVIEW_SECONDS = 15.0
MOTIONADE_PREVIEW_BYTES = 1_500_000_000
LOSSLESS_BYTES_PER_PIXEL = 0.3
# a preview the page stopped asking about isn't worth the GPU
ABANDONED_SECONDS = 10.0
RENDER_STOP_SECONDS = 3.0


@dataclass(frozen=True)
class ComparePreview:
    path: Path
    # where the piece starts in the export, and how long it plays
    start: float
    seconds: float
    width: int
    height: int
    # Motionade's files live and go with its preview's folder
    kept_with_render: bool = False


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


def motionade_preview_seconds(plan: EncodePlan, left: float, free_bytes: int) -> float:
    """How much of the export Motionade's preview makes: whole chunks that fit, at least one."""
    from .motionade.chain import motionade_chain

    if plan.motionade is None or plan.source_info is None:
        raise ValueError("A Motionade preview needs its settings")
    info = plan.source_info
    rate = motionade_chain(plan.motionade, info).output_rate
    per_second = info.width * info.height * float(rate) * LOSSLESS_BYTES_PER_PIXEL
    room = min(MOTIONADE_PREVIEW_BYTES, free_bytes / 2)
    chunks = max(1, int(room / per_second / COMPARE_SECONDS))
    return min(MOTIONADE_PREVIEW_SECONDS, chunks * COMPARE_SECONDS, left)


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


@dataclass(frozen=True)
class ComparePreviewChunk:
    """A stretch of Motionade's preview that is ready to play."""

    index: int
    # where it sits in the export
    start: float
    seconds: float
    path: Path


@dataclass
class ComparePreviewProgress:
    """How far the preview being made has come. Only Motionade's reports frames and chunks."""

    piece: int
    # where the whole preview sits in the export, and how long each chunk of it is
    start: float = 0.0
    seconds: float = 0.0
    chunk_seconds: float = 0.0
    made: int = 0
    total: int = 0
    # the made frame at the playhead, saved while the rest are still being made
    still: Path | None = None
    chunks: tuple[ComparePreviewChunk, ...] = ()
    rendering: bool = False


class _MotionadeRender:
    """One run of Motionade over the preview's stretch, cut into chunks as it goes.

    A single run has no restart between chunks and no seam in the motion. It lives on its own
    thread, since the page plays the first chunk while the later ones are still being made.
    """

    def __init__(self, plan: EncodePlan, piece: int, start: float, into: float, folder: Path):
        from .motionade.chain import motionade_chain

        if plan.motionade is None or plan.source_info is None:
            raise ValueError("A Motionade preview needs its settings")
        self.plan = plan
        self.folder = folder
        self.rate = motionade_chain(plan.motionade, plan.source_info).output_rate
        self.chunk_frames = max(1, round(COMPARE_SECONDS * self.rate))
        self.total = max(1, round(plan.effective_duration * self.rate))
        self.start = start
        self._into = into
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._closed = False
        self._seen = time.monotonic()
        self.first = threading.Event()
        self.error: Exception | None = None
        self._progress = ComparePreviewProgress(
            piece,
            start,
            float(self.total / self.rate),
            float(self.chunk_frames / self.rate),
            total=self.total,
            rendering=True,
        )
        self._thread = threading.Thread(target=self._run, name="compare-render", daemon=True)

    def begin(self) -> None:
        self._thread.start()

    def _quick(self, index: int) -> Path:
        return self.folder / f"quick-{index:03d}.mp4"

    def _frames(self, index: int) -> Path:
        return self.folder / f"frames-{index:03d}.nut"

    @property
    def chunk_count(self) -> int:
        return math.ceil(self.total / self.chunk_frames)

    def chunk_time(self, index: int) -> tuple[float, float]:
        """Where a chunk starts in the export, and its length."""
        first = index * self.chunk_frames
        frames = min(self.chunk_frames, self.total - first)
        return self.start + float(first / self.rate), float(frames / self.rate)

    def frames_of(self, index: int) -> Path | None:
        with self._lock:
            return self._frames(index) if index < len(self._progress.chunks) else None

    def _check(self) -> None:
        if self._stop.is_set():
            raise EncodeCancelled("The preview was stopped")
        # the page asks for progress all the while, so silence means it is gone
        if time.monotonic() - self._seen > ABANDONED_SECONDS:
            raise EncodeCancelled("Nothing is watching the preview")

    def _note_chunks(self, finished: bool) -> None:
        # the muxers close a file as they open the next, so the next one's presence means done
        with self._lock:
            ready = list(self._progress.chunks)
        while len(ready) < self.chunk_count:
            index = len(ready)
            next_there = self._quick(index + 1).exists() and self._frames(index + 1).exists()
            if not (finished or next_there) or not self._quick(index).exists():
                break
            start, seconds = self.chunk_time(index)
            ready.append(ComparePreviewChunk(index, start, seconds, self._quick(index)))
        with self._lock:
            self._progress.chunks = tuple(ready)
        if ready:
            self.first.set()

    def _on_done(self, share: float) -> None:
        with self._lock:
            self._progress.made = round(share * self.total)
        self._note_chunks(False)

    def _run(self) -> None:
        from .encoding.command import motionade_preview_command, motionade_still_command
        from .motionade.job import MotionadeStill, prepare_motionade

        try:
            ffmpeg = find_ffmpeg()
            if ffmpeg is None:
                raise ValueError("FFmpeg wasn't found")
            frames = self.folder / "frames-%03d.nut"
            quick = self.folder / "quick-%03d.mp4"
            made_still = self.folder / "made-still.png"

            def still_ready() -> None:
                shown = self.folder / "still.png"
                os.replace(made_still, shown)
                with self._lock:
                    self._progress.still = shown

            prepare_motionade(
                self.plan,
                frames,
                self._check,
                self._on_done,
                ffmpeg,
                final_command=motionade_preview_command(
                    self.plan, ffmpeg, self.rate, self.chunk_frames, self.total, quick, frames
                ),
                still=MotionadeStill(
                    index=int(self._into * self.rate),
                    command=motionade_still_command(self.plan, ffmpeg, self.rate, made_still),
                    ready=still_ready,
                ),
            )
            self._note_chunks(True)
        except EncodeCancelled:
            pass
        except Exception as exc:
            if self.first.is_set():
                logger.warning("Motionade's preview stopped early", exc_info=True)
            else:
                self.error = exc
        finally:
            with self._lock:
                self._progress.rendering = False
                closed = self._closed
            self.first.set()
            if closed:
                shutil.rmtree(self.folder, ignore_errors=True)

    def matches(self, plan: EncodePlan) -> bool:
        """Whether `plan` would make these same frames; the size and encoder don't matter."""
        seconds = float(self.total / self.rate)
        whole = export_window(plan.effective_segments, self.start, seconds)
        return (plan.source, whole, plan.motionade) == (
            self.plan.source,
            self.plan.effective_segments,
            self.plan.motionade,
        )

    def progress(self) -> ComparePreviewProgress:
        self._seen = time.monotonic()
        with self._lock:
            return dataclasses.replace(self._progress)

    def stop(self) -> bool:
        """Stops making more; what is ready stays."""
        with self._lock:
            rendering = self._progress.rendering
        self._stop.set()
        return rendering

    def close(self) -> None:
        self._stop.set()
        with self._lock:
            self._closed = True
        if not self._thread.is_alive():
            shutil.rmtree(self.folder, ignore_errors=True)

    def wait(self) -> None:
        """Stopping kills the engine at once, so this is only that moment."""
        if self._thread.is_alive():
            self._thread.join(RENDER_STOP_SECONDS)


class ComparePreviews:
    """Makes one preview at a time: a new one, or cancel(), stops the one before it."""

    def __init__(
        self,
        cache_dir: Callable[[], Path],
        engine_factory: Callable[[], FFmpegEngine] = FFmpegEngine,
    ) -> None:
        self._cache_dir = cache_dir
        self._engine_factory = engine_factory
        self._lock = threading.Lock()
        self._engine: FFmpegEngine | None = None
        self._render: _MotionadeRender | None = None
        self._stopping: list[_MotionadeRender] = []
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

    def progress(self) -> ComparePreviewProgress | None:
        """Motionade's preview being made or last made."""
        with self._lock:
            render = self._render
        return render.progress() if render is not None else None

    def stop_rendering(self) -> bool:
        """Stops making more of Motionade's preview and keeps what is ready."""
        with self._lock:
            render = self._render
        return render.stop() if render is not None else False

    def make(
        self,
        plan: EncodePlan,
        at: float,
        length: float = COMPARE_SECONDS,
        piece: int = 0,
        encoded: bool = False,
        chunk: int = 0,
    ) -> ComparePreview:
        """A piece of the export. For Motionade this returns once the first chunk of its preview
        is ready, and `encoded` asks for one ready chunk encoded with the export's settings."""
        if plan.motionade is not None:
            if encoded:
                return self._encode_chunk(plan, chunk)
            return self._start_render(plan, at, piece)
        total = plan.effective_duration
        start = compare_start(total, at, length)
        window = export_window(plan.effective_segments, start, length)
        if not window:
            raise ValueError("The export has no video here to compare.")
        engine = self._engine_factory()
        with self._lock:
            render, self._render = self._render, None
            output = self._folder() / f"compare-{uuid.uuid4().hex}.mp4"
        if render is not None:
            render.close()
        result = self._run_encoder(engine, plan, window, output)
        return ComparePreview(
            path=result,
            start=start,
            seconds=min(length, total - start),
            width=plan.target_width,
            height=plan.target_height,
        )

    def _run_encoder(
        self, engine: FFmpegEngine, plan: EncodePlan, window: list[Segment], output: Path
    ) -> Path:
        with self._lock:
            older, self._engine = self._engine, engine
            self._generation += 1
            generation = self._generation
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
        return Path(result)

    def _start_render(self, plan: EncodePlan, at: float, piece: int) -> ComparePreview:
        total = plan.effective_duration
        start = compare_start(total, at)
        with self._lock:
            root = self._folder()
        seconds = motionade_preview_seconds(plan, total - start, shutil.disk_usage(root).free)
        window = export_window(plan.effective_segments, start, seconds)
        if not window:
            raise ValueError("The export has no video here to compare.")
        folder = root / f".compare-{uuid.uuid4().hex}"
        folder.mkdir()
        render = _MotionadeRender(
            piece_plan(plan, window, folder / "unused.mp4"), piece, start, at - start, folder
        )
        with self._lock:
            older_render, self._render = self._render, render
            older_engine, self._engine = self._engine, None
            self._generation += 1
        if older_engine is not None:
            older_engine.cancel()
        if older_render is not None:
            older_render.close()
        render.begin()
        render.first.wait()
        progress = render.progress()
        if render.error is not None:
            raise render.error
        if not progress.chunks:
            raise EncodeCancelled("A newer preview started")
        first = progress.chunks[0]
        return ComparePreview(
            first.path, first.start, first.seconds, plan.target_width, plan.target_height, True
        )

    def _encode_chunk(self, plan: EncodePlan, index: int) -> ComparePreview:
        with self._lock:
            render = self._render
        frames = render.frames_of(index) if render is not None else None
        if render is None or frames is None or not render.matches(plan):
            raise EncodeCancelled("That part of the preview is gone")
        start, seconds = render.chunk_time(index)
        window = export_window(plan.effective_segments, start, seconds)
        if not window:
            raise ValueError("The export has no video here to compare.")
        engine = self._engine_factory()
        engine.motionade_frames = frames
        output = render.folder / f"encoded-{index:03d}-{uuid.uuid4().hex}.mp4"
        result = self._run_encoder(engine, plan, window, output)
        return ComparePreview(result, start, seconds, plan.target_width, plan.target_height, True)

    def cancel(self) -> bool:
        with self._lock:
            self._generation += 1
            engine, self._engine = self._engine, None
            render, self._render = self._render, None
        if engine is not None:
            engine.cancel()
        rendering = render is not None and render.stop()
        if render is not None:
            render.close()
            with self._lock:
                self._stopping.append(render)
        return engine is not None or rendering

    def shut_down(self) -> None:
        """Tuck is closing: nothing keeps running, and the frames don't stay on the disk."""
        self.cancel()
        with self._lock:
            stopping, self._stopping = self._stopping, []
        for render in stopping:
            render.wait()
        shutil.rmtree(self._cache_dir() / "compare-previews", ignore_errors=True)
