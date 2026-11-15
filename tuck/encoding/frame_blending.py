from __future__ import annotations

import math
import os
import threading
import time
from collections import deque
from collections.abc import Callable, Generator
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, replace
from fractions import Fraction
from pathlib import Path
from typing import TYPE_CHECKING

from ..audio_mix import audible_clips
from ..cutting.bitstream import hevc_type, nal_length_size, nal_units
from ..media_libraries import load_media_libraries
from ..models import EncodePlan, Segment, VideoInfo, positioned_frame_ranges
from ..models.frame_blending import FrameBlending, interval_weight, vegas_weights
from ..probe import first_video_frame
from . import native_blending

# imported inside functions after load_media_libraries(), so the backend starts without them
if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray

    PixelArray = NDArray[np.uint8]
    FloatArray = NDArray[np.float32]

MAX_BUFFER_BYTES = 256 * 1024 * 1024
MAX_WINDOW_FRAMES = 256
MAX_PIXELS = 4096 * 2160
MAX_TEMP_BYTES = 16 * 1024**3
# decoding up to this many seconds is cheaper than seeking past them
SEEK_THRESHOLD = 2.0
_WEIGHT_BITS = 16
_WEIGHT_ONE = 1 << _WEIGHT_BITS
# decoded pictures held ready for blending; enough to hide decoding without much memory
_READ_AHEAD_FRAMES = 4
SUPPORTED_FORMATS = frozenset(
    {
        "yuv420p",
        "yuv422p",
        "yuv444p",
        "yuvj420p",
        "yuvj422p",
        "yuvj444p",
        "nv12",
        "rgb24",
        "bgr24",
        "bgr0",
        "rgb0",
        "gbrp",
        "gray",
    }
)
SUPPORTED_TRANSFERS = frozenset(
    {"bt709", "smpte170m", "iec61966-2-1", "linear", "gamma22", "gamma28"}
)
# planar YUV that FFmpeg blends directly, as the source is decoded
TMIX_FORMATS = frozenset(
    {"yuv420p", "yuv422p", "yuv444p", "yuvj420p", "yuvj422p", "yuvj444p", "gray"}
)
# sources FFmpeg converts to exactly the RGB the frame-by-frame path makes, for weighted blends
# that don't stay in their own YUV planes
RGB_GRAPH_FORMATS = frozenset(
    {"yuv420p", "yuv422p", "yuv444p", "yuvj420p", "yuvj422p", "yuvj444p"}
    | {"rgb24", "bgr24", "gbrp", "rgb0", "bgr0"}
)
# linear light in 16 bits stays within one code of the frame-by-frame path's floats for these
LINEAR_GRAPH_TRANSFERS = frozenset({"bt709", "smpte170m", "iec61966-2-1", "linear"})


def validate_blending_source(settings: FrameBlending, info: VideoInfo, fps: float) -> None:
    if not settings.enabled:
        return
    if math.isfinite(fps) and fps > 240:
        raise ValueError("Frame blending supports up to 240 FPS. Choose a lower output frame rate.")
    if not math.isfinite(fps) or not 0.1 <= fps <= 240:
        raise ValueError("Frame blending requires an output frame rate between 0.1 and 240 FPS")
    if settings.curve == "vegas" and not settings.custom_weights:
        vegas_weights(info.fps, fps, settings.amount)
    if info.display_rotation not in {0, 90, 180, 270}:
        raise ValueError("Frame blending supports quarter-turn display rotation only")
    if info.width * info.height > MAX_PIXELS:
        raise ValueError("Frame blending supports up to 4096 x 2160 pixels; use a smaller source")
    if info.pixel_format not in SUPPORTED_FORMATS:
        raise ValueError(
            "Frame blending supports 8-bit SDR video without alpha; convert this source first"
        )
    if info.color_transfer not in SUPPORTED_TRANSFERS | {"unknown", "unspecified", ""}:
        raise ValueError(
            "Frame blending supports SDR transfer functions only; convert this source to SDR first"
        )
    if info.color_space not in {
        "bt709",
        "bt470bg",
        "smpte170m",
        "gbr",
        "unknown",
        "unspecified",
        "",
    }:
        raise ValueError(
            "Frame blending does not support this color matrix; convert the source to SDR BT.709"
        )
    if info.color_primaries not in {"bt709", "bt470bg", "smpte170m", "unknown", "unspecified", ""}:
        raise ValueError(
            "Frame blending does not support these color primaries; "
            "convert the source to SDR BT.709"
        )
    if settings.linear_light and info.color_transfer not in SUPPORTED_TRANSFERS:
        raise ValueError(
            'This video is missing color information. Turn off "Blend in linear light" to continue.'
        )


def to_linear(values: FloatArray, transfer: str) -> FloatArray:
    load_media_libraries()
    import numpy as np

    if transfer == "linear":
        return values
    if transfer == "iec61966-2-1":
        return np.where(values <= 0.04045, values / 12.92, ((values + 0.055) / 1.055) ** 2.4)
    if transfer in {"gamma22", "gamma28"}:
        return values ** (2.2 if transfer == "gamma22" else 2.8)
    return np.where(values < 0.081, values / 4.5, ((values + 0.099) / 1.099) ** (1 / 0.45))


def from_linear(values: FloatArray, transfer: str) -> FloatArray:
    load_media_libraries()
    import numpy as np

    if transfer == "linear":
        return values
    if transfer == "iec61966-2-1":
        return np.where(values <= 0.0031308, values * 12.92, 1.055 * values ** (1 / 2.4) - 0.055)
    if transfer in {"gamma22", "gamma28"}:
        return values ** (1 / (2.2 if transfer == "gamma22" else 2.8))
    return np.where(values < 0.018, values * 4.5, 1.099 * values**0.45 - 0.099)


def _finish_linear(values: FloatArray, transfer: str) -> PixelArray:
    result = native_blending.finish_linear(values, transfer)
    return result if result is not None else native_blending.finish_linear_numpy(values, transfer)


def _source_frames(
    source: Path,
    info: VideoInfo,
    check_cancel: Callable[[], None],
    start: float = 0.0,
) -> Generator[tuple[float, PixelArray], None, None]:
    """Source frames from the last keyframe at or before `start` onward."""
    load_media_libraries()
    import av
    import numpy as np

    with av.open(str(source)) as container:
        stream = container.streams.video[0]
        stream.thread_type = "AUTO"
        # use the same container origin as FFmpeg so delayed video stays aligned with audio
        origin = (container.start_time or 0) / av.time_base
        if start > 0 and stream.time_base is not None:
            container.seek(int((start + origin) / stream.time_base), stream=stream, backward=True)
        previous = -math.inf
        matrix = "ITU709" if info.color_space == "bt709" else "ITU601"
        if info.color_space in {"unknown", "unspecified", ""} and info.height >= 720:
            matrix = "ITU709"
        for frame in container.decode(stream):
            check_cancel()
            if frame.pts is None or frame.time_base is None:
                raise ValueError("Frame blending needs source presentation timestamps")
            timestamp = float(frame.pts * frame.time_base) - origin
            if timestamp <= previous:
                raise ValueError("Frame blending needs strictly increasing source timestamps")
            if frame.interlaced_frame:
                raise ValueError(
                    "Frame blending requires progressive video; deinterlace the source first"
                )
            if frame.format.name not in SUPPORTED_FORMATS:
                raise ValueError("The source changed to an unsupported frame blending pixel format")
            if frame.width * frame.height > MAX_PIXELS:
                raise ValueError("Source dimensions exceed the frame blending limit")
            if frame.format.is_rgb:
                pixels = np.asarray(frame.to_ndarray(format="rgb24"), dtype=np.uint8)
            else:
                full_range = (
                    frame.color_range == 2
                    or frame.format.name.startswith("yuvj")
                    or frame.format.name == "gray"
                )
                # PyAV 16 skips swscale coefficient setup when both matrix names match.
                # RGB has no destination YUV matrix; a distinct name forces source setup.
                pixels = np.asarray(
                    frame.to_ndarray(
                        format="rgb24",
                        src_colorspace=matrix,
                        dst_colorspace="ITU601" if matrix == "ITU709" else "ITU709",
                        src_color_range="JPEG" if full_range else "MPEG",
                        dst_color_range="JPEG",
                    ),
                    dtype=np.uint8,
                )
            if info.display_rotation:
                # display matrix angles are counterclockwise, matching FFmpeg autorotation
                pixels = np.ascontiguousarray(np.rot90(pixels, info.display_rotation // 90))
            if pixels.shape[:2] != (info.height, info.width):
                raise ValueError("Frame blending does not support changing video dimensions")
            previous = timestamp
            yield timestamp, pixels


class _ReadAhead:
    """Runs a source frame reader on its own thread, a few frames ahead of blending.

    Decoding and colour conversion then overlap with the blending that uses them. The reader
    is closed on its own thread, and its errors, cancellation included, surface on the next read.
    """

    def __init__(self, frames: Generator[tuple[float, PixelArray], None, None]) -> None:
        self._items: deque[tuple[float, PixelArray]] = deque()
        self._condition = threading.Condition()
        self._finished = False
        self._closed = False
        self._error: BaseException | None = None
        self._thread = threading.Thread(
            target=self._run, args=(frames,), name="blend-read", daemon=True
        )
        self._thread.start()

    def _run(self, frames: Generator[tuple[float, PixelArray], None, None]) -> None:
        error: BaseException | None = None
        try:
            for item in frames:
                with self._condition:
                    self._condition.wait_for(
                        lambda: self._closed or len(self._items) < _READ_AHEAD_FRAMES
                    )
                    if self._closed:
                        return
                    self._items.append(item)
                    self._condition.notify_all()
        except BaseException as exc:
            error = exc
        finally:
            frames.close()
            with self._condition:
                self._finished, self._error = True, error
                self._condition.notify_all()

    def __iter__(self) -> _ReadAhead:
        return self

    def __next__(self) -> tuple[float, PixelArray]:
        with self._condition:
            self._condition.wait_for(lambda: bool(self._items) or self._finished)
            if self._items:
                item = self._items.popleft()
                self._condition.notify_all()
                return item
            if self._error is not None:
                raise self._error
            raise StopIteration

    def close(self) -> None:
        with self._condition:
            self._closed = True
            self._condition.notify_all()
        self._thread.join()


def _integer_weights(weights: list[float]) -> list[int]:
    """Weights in 1/65536 steps that add up exactly, so white stays white."""
    total = sum(weights)
    scaled = [w / total * _WEIGHT_ONE for w in weights]
    whole = [math.floor(value) for value in scaled]
    by_remainder = sorted(range(len(scaled)), key=lambda i: whole[i] - scaled[i])
    for i in by_remainder[: _WEIGHT_ONE - sum(whole)]:
        whole[i] += 1
    return whole


def _blend(
    weighted: list[tuple[PixelArray, float]], linear: FloatArray | None, transfer: str
) -> PixelArray:
    """One output picture from its weighted source pictures."""
    load_media_libraries()
    import numpy as np

    if linear is not None:
        total = sum(weight for _, weight in weighted)
        weights = [np.float32(weight / total) for _, weight in weighted]
        result = native_blending.accumulate_linear(
            [pixels for pixels, _ in weighted], weights, linear
        )
        if result is None:
            result = np.zeros(weighted[0][0].shape, dtype=np.float32)
            for (pixels, _), weight in zip(weighted, weights, strict=True):
                result += linear[pixels] * weight
        return _finish_linear(result, transfer)
    # fixed point in place: far less memory traffic than a float copy of every picture
    weights = _integer_weights([weight for _, weight in weighted])
    native = native_blending.blend_encoded([pixels for pixels, _ in weighted], weights)
    if native is not None:
        return native
    total, scratch = _sums(weighted[0][0].shape)
    total.fill(0)
    for (pixels, _), weight in zip(weighted, weights, strict=True):
        if weight:
            np.multiply(pixels, np.uint32(weight), out=scratch, dtype=np.uint32)
            total += scratch
    total += _WEIGHT_ONE // 2
    total >>= _WEIGHT_BITS
    return total.astype(np.uint8)


_buffers = threading.local()


def _sums(shape: tuple[int, ...]) -> tuple[NDArray[np.uint32], NDArray[np.uint32]]:
    """This thread's running-sum buffers, kept between pictures instead of reallocated."""
    load_media_libraries()
    import numpy as np

    kept = getattr(_buffers, "sums", None)
    if kept is None or kept[0].shape != shape:
        kept = (np.empty(shape, dtype=np.uint32), np.empty(shape, dtype=np.uint32))
        _buffers.sums = kept
    return kept


def _workers() -> int:
    # blending is memory bound; a few threads fill the memory bandwidth
    return max(1, min(6, os.cpu_count() or 1))


def blended_frames(
    plan: EncodePlan,
    check_cancel: Callable[[], None],
) -> Generator[PixelArray, None, None]:
    load_media_libraries()
    import numpy as np

    info = plan.source_info
    if info is None:
        raise ValueError("Frame blending requires source metadata")
    settings = plan.frame_blending
    validate_blending_source(settings, info, plan.target_fps)
    fps = Fraction(plan.target_fps).limit_denominator(100_000)
    exposure = settings.amount / float(fps)
    vegas = (
        vegas_weights(info.fps, float(fps), settings.amount)
        if settings.curve == "vegas" and not settings.custom_weights
        else ()
    )
    segments = plan.effective_segments
    if not segments:
        raise ValueError("Frame blending requires a nonempty timeline")
    frames: _ReadAhead | None = None
    current: tuple[float, PixelArray] | None = None
    following: tuple[float, PixelArray] | None = None
    first_timestamp: float | None = None

    def open_at(time: float) -> None:
        """Read frames from the one shown at `time`, seeking when that skips enough video."""
        nonlocal frames, current, following, first_timestamp
        if frames is not None:
            frames.close()
        seek = time if time > SEEK_THRESHOLD else 0.0
        frames = _ReadAhead(_source_frames(Path(plan.source), info, check_cancel, seek))
        current = next(frames, None)
        following = next(frames, None)
        if current is None:
            raise ValueError("No video frames were decoded for frame blending")
        if seek and current[0] > time:
            # without a usable index a seek can land late; read from the start instead
            open_at(0.0)
            return
        # the first frame of the file covers any gap before it
        first_timestamp = None if seek else current[0]

    linear = (
        to_linear(np.arange(256, dtype=np.float32) / np.float32(255), info.color_transfer)
        if settings.linear_light
        else None
    )
    pending: deque[Future[PixelArray]] = deque()
    pool = ThreadPoolExecutor(max_workers=_workers(), thread_name_prefix="blend")
    try:
        buffer: deque[tuple[float, float, PixelArray]] = deque()
        segment_index = 0
        output_start = 0.0
        positioned = segments[0].timeline_start is not None
        duration = plan.effective_duration if positioned else plan.selected_duration
        count = max(1, math.ceil(duration * fps - 1e-8))
        last_segment_index: int | None = None
        black = np.zeros((info.height, info.width, 3), dtype=np.uint8)
        for index in range(count):
            check_cancel()
            # one global output grid prevents rounding error accumulating at each cut
            midpoint = min(
                float((Fraction(index) + Fraction(1, 2)) / fps),
                math.nextafter(duration, 0),
            )
            sample_time = float(Fraction(index) / fps) if positioned else midpoint
            if positioned:
                output_start = float(segments[segment_index].timeline_start or 0)
            while (
                sample_time >= output_start + segments[segment_index].duration - 1e-8
                and segment_index < len(segments) - 1
            ):
                output_start += segments[segment_index].duration
                segment_index += 1
                if positioned:
                    output_start = float(segments[segment_index].timeline_start or 0)
                buffer.clear()
            segment = segments[segment_index]
            if positioned and sample_time < output_start - 1e-8:
                done: Future[PixelArray] = Future()
                done.set_result(black)
                pending.append(done)
                while len(pending) > _workers():
                    yield pending.popleft().result()
                continue
            switched = segment_index != last_segment_index
            last_segment_index = segment_index
            # a later part can start earlier in the source, or far past where reading stopped
            if switched and (
                current is None
                or current[0] > segment.start
                or segment.start - current[0] > SEEK_THRESHOLD
            ):
                open_at(segment.start)
            center = min(
                segment.start + midpoint - output_start,
                math.nextafter(segment.end, segment.start),
            )
            left = max(segment.start, center - exposure / 2)
            right = min(segment.end, center + exposure / 2)
            while buffer and buffer[0][1] <= left:
                buffer.popleft()
            while current is not None:
                timestamp, pixels = current
                timestamp = min(0.0, timestamp) if timestamp == first_timestamp else timestamp
                end = following[0] if following is not None else info.duration
                if timestamp >= right and exposure > 0:
                    break
                if timestamp > center and exposure == 0:
                    break
                if end > left and timestamp < segment.end:
                    clipped_start = max(timestamp, segment.start)
                    if not buffer or buffer[-1][0] != clipped_start:
                        buffer.append((clipped_start, min(end, segment.end), pixels))
                    if (
                        len(buffer) > MAX_WINDOW_FRAMES
                        or sum(item[2].nbytes for item in buffer) > MAX_BUFFER_BYTES
                    ):
                        raise ValueError(
                            "Frame blending window exceeds its memory limit; "
                            "lower blur amount or increase output FPS"
                        )
                if end >= right and (exposure > 0 or end > center):
                    break
                current = following
                following = next(frames, None) if current is not None and frames else None
            weighted: list[tuple[PixelArray, float]] = []
            for start, end, pixels in buffer:
                if exposure == 0:
                    weight = 1.0 if start <= center < end else 0.0
                else:
                    window_start = center - exposure / 2
                    weight = interval_weight(
                        settings,
                        (max(start, left) - window_start) / exposure,
                        (min(end, right) - window_start) / exposure,
                        vegas=vegas,
                    )
                if weight > 0:
                    weighted.append((pixels, weight))
            if weighted:
                pending.append(pool.submit(_blend, weighted, linear, info.color_transfer))
            else:
                # zero custom density after boundary clipping falls back to the held frame
                held = next((p for start, end, p in buffer if start <= center < end), None)
                if held is None:
                    raise ValueError("No source frame covers this timeline interval")
                done = Future()
                done.set_result(held)
                pending.append(done)
            # blend a few pictures at once, but hand them out in order
            while len(pending) > _workers():
                yield pending.popleft().result()
        while pending:
            check_cancel()
            yield pending.popleft().result()
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
        if frames is not None:
            frames.close()


@dataclass(frozen=True)
class TmixPiece:
    """One segment blended directly by FFmpeg instead of the frame-by-frame path."""

    # trim points halfway between source frames, on FFmpeg's input clock
    start: Fraction
    end: Fraction
    weights: tuple[Fraction, ...]  # oldest source frame first
    # indices in the trimmed segment of the blended pictures kept, every `step` pictures
    first: int
    last: int
    step: int
    # output frames the blur window cannot fill at the cut edges repeat the nearest picture
    lead: int
    trail: int


@dataclass(frozen=True)
class TmixBlend:
    rate: Fraction
    pieces: tuple[TmixPiece, ...]
    weighted: bool = False
    color_range: str = ""
    # a clean keyframe before the first picture blended, where FFmpeg starts decoding
    seek: Fraction | None = None
    # a weighted blend in RGB: the source's YUV matrix ("bt709" or "bt601"), or "rgb" for an RGB
    # source; empty when it blends in the source's own YUV planes
    rgb_matrix: str = ""
    # the transfer a linear-light blend undoes before mixing and restores after
    linear_transfer: str = ""


# decoding starts at least this long before the first picture a blend needs
SEEK_MARGIN = Fraction(1, 8)


def starts_clean(codec: str, extradata: bytes | None, data: bytes) -> bool:
    """Whether decoding from this keyframe packet gives the same later pictures as from the start.

    Containers also flag pictures that lean on earlier ones, so H.264 and H.265 need an IDR
    picture. An AV1 keyframe flag already means a shown key frame.
    """
    if codec == "av1":
        return True
    length_size = nal_length_size(codec, extradata)
    if codec == "h264":
        return any(unit[0] & 0x1F == 5 for unit in nal_units(data, length_size))
    if codec == "hevc":
        return any(hevc_type(unit) in (19, 20) for unit in nal_units(data, length_size))
    return False


def _blend_seek(plan: EncodePlan, earliest: Fraction) -> Fraction | None:
    """Where FFmpeg can start decoding when nothing before `earliest` is blended, or None.

    The export reads the video with -copyts, so its trims stay on the clock of a read from the
    start. The keyframe is checked where FFmpeg's own seek looks for it.
    """
    info = plan.source_info
    if (
        info is None
        or info.variable_frame_rate
        or info.video_codec not in {"av1", "h264", "hevc"}
        # the subtitles come from a seeked second reading, which -copyts would move
        or info.subtitle_codecs
        or plan.source_audio_segments is not None
        or audible_clips(plan)
    ):
        return None
    before = earliest - SEEK_MARGIN
    if before <= Fraction(1, 2):
        return None
    load_media_libraries()
    import av
    from av.error import FFmpegError

    try:
        with av.open(plan.source) as container:
            if "mp4" not in container.format.name.split(",") or len(container.streams.video) != 1:
                return None
            stream = container.streams.video[0]
            base = stream.time_base
            origin = Fraction(container.start_time or 0, 1_000_000)
            if base is None or origin < 0:
                return None
            # FFmpeg seeks on the default stream in microseconds, as this does
            container.seek(math.floor((before + origin) * 1_000_000), backward=True)
            key = next(container.demux(stream), None)
            if key is None or key.pts is None:
                return None
            # the command line takes whole microseconds; rounding up keeps the seek on this packet
            seek = Fraction(math.ceil((key.pts * base - origin) * 1_000_000), 1_000_000)
            if not Fraction(1, 2) <= seek <= before:
                return None
            container.seek(int((seek + origin) * 1_000_000), backward=True)
            entry = next(container.demux(stream), None)
            if (
                entry is None
                or entry.pts != key.pts
                or not entry.is_keyframe
                or entry.is_discard
                or entry.is_corrupt
                or entry.dts is None
                or not starts_clean(info.video_codec, stream.codec_context.extradata, bytes(entry))
            ):
                return None
            return seek
    except (FFmpegError, OSError, ValueError):
        return None


def _frame_grid(
    source: Path, segments: list[Segment], margin: Fraction
) -> tuple[Fraction, Fraction] | None:
    """(one frame time, frame step) when every frame near the segments sits on one even grid."""
    samples = _frame_grid_samples(source, segments, margin)
    return (samples[0][0], samples[1]) if samples else None


def _frame_grid_samples(
    source: Path, segments: list[Segment], margin: Fraction, progressive_only: bool = False
) -> tuple[list[Fraction], Fraction] | None:
    load_media_libraries()
    import av

    times: set[Fraction] = set()
    with av.open(str(source)) as container:
        stream = container.streams.video[0]
        if stream.time_base is None:
            return None
        if progressive_only:
            frame = first_video_frame(container, stream, 1000)
            if frame is None or frame.interlaced_frame:
                return None
        base = Fraction(stream.time_base)
        origin = Fraction(container.start_time or 0, 1_000_000)
        for segment in segments:
            first = Fraction(segment.start) - margin
            last = Fraction(segment.end) + margin
            container.seek(max(0, int((first + origin) / base)), stream=stream, backward=True)
            for packet in container.demux(stream):
                if packet.pts is None:
                    if packet.size:
                        return None
                    continue
                moment = packet.pts * base - origin
                if first <= moment <= last:
                    times.add(moment)
                # decode order runs slightly behind display order; a second covers reordering
                if packet.dts is not None and packet.dts * base - origin > last + 1:
                    break
    ordered = sorted(times)
    if len(ordered) < 2:
        return None
    step = ordered[1] - ordered[0]
    if step <= 0 or any((later - ordered[0]) % step for later in ordered[2:]):
        return None
    # a missing frame inside a segment breaks the even grid tmix relies on
    for segment in segments:
        inside = [t for t in ordered if Fraction(segment.start) <= t < Fraction(segment.end)]
        if inside and (inside[-1] - inside[0]) / step + 1 != len(inside):
            return None
    return ordered, step


def weighted_blend(plan: EncodePlan) -> TmixBlend | None:
    """Weighted windows for one evenly spaced piece of an SDR clip, blended by FFmpeg.

    BT.709 4:2:0 video with no other filters blends in its own YUV planes. Anything else, and
    linear light, blends in the frame-by-frame path's RGB. The windows are that path's: clipped
    at the cuts, and a first picture that starts late covers the time before it when that path
    reads from the start of the file.
    """
    load_media_libraries()
    from av.error import FFmpegError

    from .filters import build_plan_video_filters

    info = plan.source_info
    settings = plan.frame_blending
    if info is None or not settings.enabled:
        return None
    validate_blending_source(settings, info, plan.target_fps)
    segments = plan.effective_segments
    if (
        (settings.curve == "equal" and not settings.custom_weights and not settings.linear_light)
        or settings.amount <= 0
        or info.variable_frame_rate is True
        # the other path turns the RGB pictures, which FFmpeg would do to the YUV planes
        or info.display_rotation != 0
        or len(segments) != 1
    ):
        return None
    planes = (
        not settings.linear_light
        # FFmpeg keeps yuvj420p's full range when it converts the planes to yuv420p
        and info.pixel_format in {"yuv420p", "yuvj420p"}
        and info.color_space == info.color_transfer == info.color_primaries == "bt709"
        and info.color_range in {"pc", "tv"}
        and info.sample_aspect_ratio == "1:1"
        and not build_plan_video_filters(replace(plan, apply_fps_filter=False))
    )
    rgb_matrix = ""
    color_range = info.color_range
    if not planes:
        if (
            info.pixel_format not in RGB_GRAPH_FORMATS
            or plan.tone_map_hdr
            or (settings.linear_light and info.color_transfer not in LINEAR_GRAPH_TRANSFERS)
        ):
            return None
        # the frame-by-frame path's conversion: BT.709 when tagged, or unknown at 720p and up
        unknown = info.color_space in {"unknown", "unspecified", ""}
        bt709 = info.color_space == "bt709" or (unknown and info.height >= 720)
        rgb_matrix = (
            "rgb" if info.pixel_format not in TMIX_FORMATS else "bt709" if bt709 else "bt601"
        )
        full = info.color_range == "pc" or info.pixel_format.startswith("yuvj")
        color_range = "pc" if full else "tv"
    segment = segments[0]
    fps = Fraction(plan.target_fps).limit_denominator(100_000)
    try:
        grid = _frame_grid_samples(Path(plan.source), segments, 1 / fps, True)
    except FFmpegError:
        return None
    if grid is None:
        return None
    times, step = grid
    ratio = 1 / (step * fps)
    if times[0] < 0 or ratio.denominator != 1 or ratio <= 1:
        return None
    # a picture that starts after the cut is the file's first, held from zero by the other
    # path; one found later than the sampled margin could follow a picture not sampled
    held_from_zero = times[0] > segment.start
    if held_from_zero and Fraction(segment.start) - 1 / fps > 0:
        return None
    exposure = settings.amount / float(fps)
    reach = math.ceil(exposure / float(step)) + 2
    if (
        reach > MAX_WINDOW_FRAMES
        # linear light holds 16-bit RGB
        or reach * info.width * info.height * (6 if settings.linear_light else 3) > MAX_BUFFER_BYTES
        or min(info.duration, segment.end) - float(times[-1]) > float(1 / fps + step)
    ):
        return None
    vegas = (
        vegas_weights(info.fps, float(fps), settings.amount)
        if settings.curve == "vegas" and not settings.custom_weights
        else ()
    )
    duration = plan.selected_duration
    count = max(1, math.ceil(duration * fps - 1e-8))
    sample_shift = 0.0
    if segment.timeline_start is not None:
        first, count = positioned_frame_ranges(segments, float(fps))[0]
        if not count:
            return None
        sample_shift = float(first / fps) - segment.timeline_start
    # source frames are numbered from the first one sampled, where the graph's trim starts
    base = float(times[0])
    pieces: list[TmixPiece] = []

    def window(index: int) -> tuple[int, tuple[Fraction, ...]] | None:
        midpoint = min(
            float((Fraction(index) + Fraction(1, 2)) / fps) + sample_shift,
            math.nextafter(duration, 0),
        )
        center = min(segment.start + midpoint, math.nextafter(segment.end, segment.start))
        opening = center - exposure / 2
        left, right = max(segment.start, opening), min(segment.end, center + exposure / 2)
        first = max(0, math.floor((left - base) / float(step)) - 1)
        last = min(len(times) - 1, math.ceil((right - base) / float(step)) + 1)
        weighted = []
        for source_index in range(first, last + 1):
            start = float(times[source_index])
            if source_index == 0 and held_from_zero:
                start = 0.0
            end = float(times[source_index + 1]) if source_index + 1 < len(times) else info.duration
            if start >= right or end <= left:
                continue
            weight = interval_weight(
                settings,
                (max(start, left) - opening) / exposure,
                (min(end, right) - opening) / exposure,
                vegas=vegas,
            )
            weighted.append((source_index, weight))
        if not weighted or sum(weight for _, weight in weighted) <= 0:
            held = min(len(times) - 1, max(0, math.floor((center - base) / float(step))))
            return (held, (Fraction(_WEIGHT_ONE),)) if center < info.duration else None
        quantized = _integer_weights([weight for _, weight in weighted])
        while quantized and not quantized[0]:
            weighted.pop(0)
            quantized.pop(0)
        while quantized and not quantized[-1]:
            weighted.pop()
            quantized.pop()
        return weighted[-1][0], tuple(Fraction(weight) for weight in quantized)

    def append(index: int, length: int) -> bool:
        selected = window(index)
        if selected is None:
            return False
        end, weights = selected
        piece = TmixPiece(
            times[0] - step / 2,
            times[-1] + step / 2,
            weights,
            end,
            end + (length - 1) * ratio.numerator,
            ratio.numerator,
            0,
            0,
        )
        if pieces and pieces[-1].weights == weights and pieces[-1].last + piece.step == end:
            pieces[-1] = replace(pieces[-1], last=piece.last)
        else:
            pieces.append(piece)
        return True

    # only the cut edges, a first picture held from zero and the final held source picture
    # need individual windows
    opens = (max(segment.start, base) if held_from_zero else segment.start) - segment.start
    closes = min(float(times[-1]), segment.end) - segment.start
    first_full = min(
        count, max(0, math.ceil((opens + exposure / 2 - sample_shift) * float(fps) - 0.5))
    )
    last_full = min(
        count - 1,
        math.floor((closes - exposure / 2 - sample_shift) * float(fps) - 0.5),
    )
    for index in range(first_full):
        if not append(index, 1):
            return None
    if last_full >= first_full and not append(first_full, last_full - first_full + 1):
        return None
    for index in range(max(first_full, last_full + 1), count):
        if not append(index, 1):
            return None
    # the graph trims on the source clock, so it can start decoding near a late cut, and
    # stops reading after the last picture it uses
    end = times[0] + (max(piece.last for piece in pieces) + Fraction(1, 2)) * step
    pieces = [replace(piece, end=end) for piece in pieces]
    seek = _blend_seek(plan, min(pieces[0].start, Fraction(segment.start)))
    return TmixBlend(
        fps,
        tuple(pieces),
        weighted=True,
        color_range=color_range,
        seek=seek,
        rgb_matrix=rgb_matrix,
        linear_transfer=info.color_transfer if settings.linear_light else "",
    )


def _output_indices(
    segments: list[Segment], fps: Fraction, total: float
) -> list[tuple[int, int, float]]:
    """(first output frame, frame count, output start) per segment, as blended_frames assigns."""
    if segments and segments[0].timeline_start is not None:
        return [
            (first, count, float(segment.timeline_start or 0))
            for segment, (first, count) in zip(
                segments, positioned_frame_ranges(segments, float(fps)), strict=True
            )
        ]
    count = max(1, math.ceil(total * fps - 1e-8))
    ranges: list[list[int]] = [[] for _ in segments]
    starts = [0.0] * len(segments)
    segment_index = 0
    output_start = 0.0
    for index in range(count):
        midpoint = min(float((Fraction(index) + Fraction(1, 2)) / fps), math.nextafter(total, 0))
        while (
            midpoint >= output_start + segments[segment_index].duration
            and segment_index < len(segments) - 1
        ):
            output_start += segments[segment_index].duration
            segment_index += 1
            starts[segment_index] = output_start
        ranges[segment_index].append(index)
    return [(r[0] if r else 0, len(r), starts[i]) for i, r in enumerate(ranges)]


def tmix_blend(plan: EncodePlan) -> TmixBlend | None:
    """A direct FFmpeg blend plan, or None to blend frame by frame.

    It covers equal weights on constant-rate video whose frame rate is a whole multiple of the
    output rate, like 180 to 60 FPS. Pictures match the frame-by-frame path except where the
    blur window reaches past a cut, which is only the first and last frames of each segment.
    """
    load_media_libraries()
    from av.error import FFmpegError

    info = plan.source_info
    settings = plan.frame_blending
    if info is None or not settings.enabled:
        return None
    validate_blending_source(settings, info, plan.target_fps)
    if (
        settings.curve != "equal"
        or settings.custom_weights
        or settings.linear_light
        or settings.amount <= 0
        or info.pixel_format not in TMIX_FORMATS
    ):
        return None
    segments = plan.effective_segments
    if not segments:
        return None
    fps = Fraction(plan.target_fps).limit_denominator(100_000)
    exposure = Fraction(settings.amount) / fps
    try:
        grid = _frame_grid(Path(plan.source), segments, exposure + 1 / fps)
    except FFmpegError:
        # the frame-by-frame path reads the file again and reports a real problem clearly
        return None
    if grid is None:
        return None
    reference, step = grid
    ratio = 1 / (step * fps)
    if ratio.denominator != 1:
        return None
    length = exposure / step  # blur window in source frames
    pieces = []
    for segment, (first_index, count, output_start) in zip(
        segments, _output_indices(segments, fps, plan.selected_duration), strict=True
    ):
        if not count:
            continue
        start, end = Fraction(segment.start), Fraction(segment.end)
        # the window of the segment's first output frame, in source frames from `reference`
        center = start + (first_index + Fraction(1, 2)) / fps - Fraction(output_start)
        opening = (center - exposure / 2 - reference) / step
        oldest = math.floor(opening)
        offset = opening - oldest
        weights = []
        position = 0
        while position < offset + length:
            weights.append(min(position + 1, offset + length) - max(position, offset))
            position += 1
        while weights and not weights[-1]:
            weights.pop()
        if not weights or len(weights) > MAX_WINDOW_FRAMES:
            return None
        head = math.ceil((start - reference) / step)
        tail = math.ceil((end - reference) / step)
        if tail <= head:
            return None
        # blended picture n of the trimmed segment ends at source frame head + n
        wanted = [oldest + len(weights) - 1 - head + k * ratio.numerator for k in range(count)]
        kept = [n for n in wanted if 0 <= n < tail - head]
        if not kept:
            return None
        pieces.append(
            TmixPiece(
                reference + (head - Fraction(1, 2)) * step,
                reference + (tail - Fraction(1, 2)) * step,
                tuple(weights),
                kept[0],
                kept[-1],
                ratio.numerator,
                wanted.index(kept[0]),
                count - 1 - wanted.index(kept[-1]),
            )
        )
    if not pieces:
        return None
    seek = (
        _blend_seek(plan, min(pieces[0].start, Fraction(segments[0].start)))
        if len(segments) == 1
        else None
    )
    return TmixBlend(fps, tuple(pieces), seek=seek)


def prepare_blended_video(
    plan: EncodePlan,
    destination: Path,
    check_cancel: Callable[[], None],
    progress: Callable[[float, float | None], None],
) -> None:
    """Write the blended video, reporting the fraction done and blended pictures a second."""
    load_media_libraries()
    import av
    from av.video.stream import VideoStream

    info = plan.source_info
    if info is None:
        raise ValueError("Frame blending requires source metadata")
    fps = Fraction(plan.target_fps).limit_denominator(100_000)
    started = time.monotonic()
    # monotonic() only ticks every 15.6 ms on Windows, so a quick first frame would read as
    # taking no time and the rate would go missing
    rate_started = time.perf_counter()
    frames_done = 0

    def frame_rate() -> float | None:
        # an average since the start, like the fps FFmpeg reports
        elapsed = time.perf_counter() - rate_started
        return frames_done / elapsed if frames_done and elapsed > 0 else None

    with av.open(str(destination), "w", format="nut") as output:
        stream = output.add_stream("ffv1", rate=fps)
        if not isinstance(stream, VideoStream):
            raise RuntimeError("FFV1 video encoder is unavailable")
        stream.width, stream.height = info.width, info.height
        stream.pix_fmt = "bgr0"
        stream.time_base = 1 / fps
        # FFV1 encodes slices in parallel; one thread per slice keeps up with blending
        stream.codec_context.thread_count = 0
        stream.codec_context.options = {"slices": "24"}
        last_progress = started

        def write(index: int, pixels: PixelArray) -> None:
            frame = av.VideoFrame.from_numpy_buffer(pixels, format="rgb24")
            frame.pts, frame.time_base = index, 1 / fps
            for packet in stream.encode(frame):
                output.mux(packet)

        def written(index: int, done: Future[None]) -> None:
            nonlocal last_progress, frames_done
            done.result()
            if destination.stat().st_size > MAX_TEMP_BYTES:
                raise ValueError(
                    "Frame blending temporary video exceeds 16 GiB; export a shorter selection"
                )
            frames_done = index + 1
            now = time.monotonic()
            fraction = float((index + 1) / fps) / plan.effective_duration
            if fraction < 1 and (index == 0 or now - last_progress >= 0.25):
                progress(fraction, frame_rate())
                last_progress = now

        # one thread encodes, in order, while the next pictures are decoded and blended;
        # only that thread touches the output until it has stopped
        writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="blend-write")
        writing: deque[tuple[int, Future[None]]] = deque()
        try:
            for index, pixels in enumerate(blended_frames(plan, check_cancel)):
                writing.append((index, writer.submit(write, index, pixels)))
                while len(writing) > 2:
                    written(*writing.popleft())
            while writing:
                written(*writing.popleft())
        finally:
            writer.shutdown(wait=True, cancel_futures=True)
        for packet in stream.encode():
            output.mux(packet)
    if destination.stat().st_size > MAX_TEMP_BYTES:
        raise ValueError(
            "Frame blending temporary video exceeds 16 GiB; export a shorter selection"
        )
    progress(1.0, frame_rate())
