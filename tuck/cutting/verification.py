from __future__ import annotations

import hashlib
import time
import zlib
from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from threading import Event
from typing import TYPE_CHECKING

from ..media_libraries import load_media_libraries
from ..media_tools import find_ffprobe
from ..models.cutting import CutAnalysis, CutPlan
from .analysis import CutAnalysisError, read_inventory
from .exact import ExactEdges, exact_packets
from .output_timing import output_frame_times, round_div
from .packets import (
    check_cut_cancel,
    check_source_unchanged,
    prepare_cut,
    selected_packets,
    validate_cut_source,
)
from .timeline import MAX_PACKET_BYTES, MAX_PACKETS

# imported inside functions after load_media_libraries(), so the backend starts without them
if TYPE_CHECKING:
    import av
    import numpy as np
    from av.container import InputContainer

MAX_BOUNDARY_FRAMES = 24_000
MAX_BOUNDARY_SECONDS = 120
MAX_FRAME_PIXELS = 33_554_432
# a packet is told apart by its size and the bytes at each end: a muxer that rewrites packets
# (start codes, length fields) changes them, and the file is read back from memory right after
# it's written, so hashing every byte checked nothing more and took seconds on a long cut
EDGE_BYTES = 64


@dataclass(frozen=True)
class CutVerification:
    video_packets: int
    audio_packets: int
    boundary_frames: int


def _failed(message: str) -> CutAnalysisError:
    return CutAnalysisError("verification_failed", f"The cut could not be verified: {message}")


# tags the muxer writes for the new file; they describe the output, not the source
GENERATED_TAGS = {
    "encoder",
    "major_brand",
    "minor_version",
    "compatible_brands",
    "creation_time",
    "duration",
    "number_of_frames",
    "number_of_bytes",
    "bps",
}


# AVI always names the muxer that wrote the file here
_GENERATED_BY_FORMAT = {"avi": {"software"}}


def is_generated_tag(key: str, format_name: str = "") -> bool:
    lower = key.lower()
    return (
        lower in GENERATED_TAGS
        or lower in _GENERATED_BY_FORMAT.get(format_name, set())
        or lower.startswith("_statistics")
    )


# the tx3g sample entry's fixed fields, before its child boxes
_TX3G_FIELDS = 30


def without_bitrate_box(codec: str, extradata: bytes) -> bytes:
    """mov_text setup without the `btrt` box that the MP4 muxer writes for each new file.

    The MP4 demuxer passes the whole tx3g sample entry on, including the source's box, so
    copying it unchanged would stack one more bitrate box in the output on every cut.
    """
    if codec != "mov_text" or len(extradata) < _TX3G_FIELDS:
        return extradata
    kept = [extradata[:_TX3G_FIELDS]]
    position = _TX3G_FIELDS
    while position < len(extradata):
        size = int.from_bytes(extradata[position : position + 4], "big")
        # anything that is not a clean list of boxes is compared and copied as it is
        if size < 8 or position + size > len(extradata):
            return extradata
        if extradata[position + 4 : position + 8] != b"btrt":
            kept.append(extradata[position : position + size])
        position += size
    return b"".join(kept)


def plan_frame_tolerance(plan: CutPlan, analysis: CutAnalysis) -> Fraction:
    """Containers without stored frame durations may count the last frame as zero long."""
    if analysis.format_name.split(",")[0] in {"mov", "mp4"}:
        return Fraction(0)
    return analysis.frame_duration.seconds


def kept_indices(plan: CutPlan, analysis: CutAnalysis) -> list[int]:
    """Source stream indices in the order they are written to the output."""
    kept = {analysis.video_index} | {t.index for t in plan.tracks if t.keep}
    return [s.index for s in analysis.streams if s.index in kept]


def _verify_streams(
    plan: CutPlan,
    output: Path,
    cancel: Event,
    analysis: CutAnalysis,
    ffprobe: str,
    video_extradata: bytes | None = None,
) -> None:
    load_media_libraries()
    import av

    actual, _ = read_inventory(output, cancel, ffprobe, limits=False)
    order = kept_indices(plan, analysis)
    by_index = {s.index: s for s in analysis.streams}
    expected = [by_index[i] for i in order]
    if len(actual) != len(expected):
        raise _failed("the output streams do not match the source.")
    properties = (
        "profile",
        "codec_tag_string",
        "width",
        "height",
        "pix_fmt",
        "level",
        "color_range",
        "color_space",
        "color_transfer",
        "color_primaries",
        "chroma_location",
        "sample_aspect_ratio",
        "field_order",
        "sample_rate",
        "channels",
        "channel_layout",
        "time_base",
    )
    for source, target in zip(expected, actual, strict=True):
        source_properties, target_properties = dict(source.properties), dict(target.properties)
        if (
            source.kind != target.kind
            or source.codec != target.codec
            or source.dispositions != target.dispositions
            or any(
                source_properties.get(key) != target_properties.get(key)
                for key in properties
                # MP4 stores audio in its sample-rate time base; the packet check below
                # still compares every audio timestamp exactly
                if not (key == "time_base" and source.kind == "audio")
            )
            or any(
                dict(target.metadata).get(key) != value
                for key, value in source.metadata
                if not is_generated_tag(key)
            )
        ):
            raise _failed("the output stream properties or metadata changed.")
    with av.open(plan.identity.path) as incoming, av.open(str(output)) as outgoing:
        selected = [incoming.streams[i] for i in order]
        for source, target in zip(selected, outgoing.streams, strict=True):
            wanted = source.codec_context.extradata if source.codec_context else None
            if source.index == analysis.video_index and video_extradata is not None:
                wanted = video_extradata
            found = target.codec_context.extradata if target.codec_context else None
            codec = source.codec_context.name if source.codec_context else ""
            if without_bitrate_box(codec, wanted or b"") != without_bitrate_box(
                codec, found or b""
            ):
                raise _failed("the codec configuration changed.")
        if any(
            outgoing.metadata.get(key) != value
            for key, value in incoming.metadata.items()
            if not is_generated_tag(key, plan.container)
        ):
            raise _failed("the output metadata changed.")


def _verify_duration(
    plan: CutPlan, output: Path, analysis: CutAnalysis, video_end: int | None
) -> None:
    """The video lasts as long as planned. `video_end` is where its last packet ends, in its own
    ticks, measured as the packets were checked."""
    load_media_libraries()
    import av

    with av.open(str(output)) as outgoing:
        video = outgoing.streams.video[0]
        if video.time_base is None:
            raise _failed("the video has no time base.")
        base = Fraction(video.time_base)
        if video.duration is not None:
            stored = video.duration * base
        else:
            # Matroska and MPEG-TS state no per-track duration; the video's own packets say
            stored = ((video_end or 0) - (video.start_time or 0)) * base
    # the stored duration is exact unless the container rounds its timestamps
    if abs(stored - plan.exported_duration.seconds) >= max(
        base, plan_frame_tolerance(plan, analysis)
    ):
        raise _failed("the video duration changed.")


@dataclass(frozen=True)
class PacketRecord:
    """What a packet is, kept as it is copied so the check needn't read the source again."""

    index: int
    pts: int
    duration: int | None
    time_base: Fraction
    keyframe: bool
    skip_samples: bytes
    content: tuple[int, int]


def packet_record(packet: av.Packet) -> PacketRecord:
    if (
        packet.pts is None
        or packet.time_base is None
        or packet.is_corrupt
        or packet.size > MAX_PACKET_BYTES
    ):
        raise _failed("a packet has invalid timing or data.")
    # a video frame's stored duration comes from the container (MP4 derives it from decode
    # times), so frames are identified by time and content; other tracks keep their durations
    return PacketRecord(
        packet.stream.index,
        packet.pts,
        None if packet.stream.type == "video" else packet.duration or None,
        Fraction(packet.time_base),
        packet.is_keyframe,
        bytes(packet.get_sidedata("skip_samples")),
        _content(packet),
    )


def _content(packet: av.Packet) -> tuple[int, int]:
    data = memoryview(packet)
    return len(data), zlib.crc32(data[-EDGE_BYTES:], zlib.crc32(data[:EDGE_BYTES]))


def _identity(record: PacketRecord, base: Fraction) -> tuple:
    """Timing in `base` ticks plus content, so a rounded container time base still matches."""
    own = record.time_base
    # whole numbers only: this runs for every packet of the source and the output
    scale = own.numerator * base.denominator
    divisor = own.denominator * base.numerator

    def ticks(value: int | None) -> int | None:
        return None if value is None else round_div(value * scale, divisor)

    return (
        ticks(record.pts),
        ticks(record.duration),
        record.keyframe,
        record.skip_samples,
        record.content,
    )


def _packet_identity(packet: av.Packet, base: Fraction) -> tuple:
    return _identity(packet_record(packet), base)


def _round(value: Fraction) -> int:
    return round_div(value.numerator, value.denominator)


def _verify_packets(
    plan: CutPlan,
    output: Path,
    analysis: CutAnalysis,
    cancel: Event,
    edges: ExactEdges | None = None,
    copied: list[PacketRecord] | None = None,
) -> tuple[dict[str, int], Fraction, int | None]:
    """Every output packet is the planned packet, in order, stream by stream.

    `copied` is what the copy handed the muxer, recorded as it went; without it the planned
    packets are read from the source again. Returns packet counts per kind, the constant
    start delay the muxer added, and where the output's last video packet ends in its ticks.
    """
    load_media_libraries()
    import av

    order = kept_indices(plan, analysis)
    expected: dict[int, list[tuple]] = {i: [] for i in order}
    counts: dict[str, int] = {}
    with av.open(plan.identity.path) as source, av.open(str(output)) as target:
        # Matroska and WebM store presentation times only; the demuxer guesses decode times
        stored_dts = target.format.name.split(",")[0] not in {"matroska", "ogg"}
        bases = {}
        for number, index in enumerate(order):
            base = target.streams[number].time_base
            if base is None:
                raise _failed("an output stream has no time base.")
            bases[index] = Fraction(base)
        records: Iterable[PacketRecord]
        if copied is None:
            planned = (
                _chain_exact(source, plan, analysis, edges, cancel)
                if edges is not None
                else selected_packets(source, plan, analysis, cancel)
            )
            records = (packet_record(packet) for packet in planned)
        else:
            records = copied
        for count, record in enumerate(records, 1):
            check_cut_cancel(cancel)
            if count > MAX_PACKETS:
                raise _failed("the output exceeds the packet limit.")
            if record.index not in expected:
                raise _failed("a packet went to a track that wasn't kept.")
            expected[record.index].append(_identity(record, bases[record.index]))
        found: dict[int, list[tuple]] = {i: [] for i in order}
        previous: dict[int, int] = {}
        video_end: int | None = None
        for packet in target.demux():
            check_cut_cancel(cancel)
            if not packet.size:
                continue
            index = order[packet.stream.index]
            identity = _packet_identity(packet, bases[index])
            if index == analysis.video_index and packet.pts is not None:
                end = packet.pts + (packet.duration or 0)
                video_end = end if video_end is None else max(video_end, end)
            if stored_dts and packet.dts is not None and packet.stream.type == "video":
                if packet.stream.index in previous and packet.dts <= previous[packet.stream.index]:
                    raise _failed("the video packets are out of order.")
                previous[packet.stream.index] = packet.dts
            found[index].append(identity)
    # some muxers (MPEG-TS) move every timestamp by one constant start delay; that is
    # allowed only when all tracks move together, so sync is still checked
    shifts = set()
    for index in order:
        if expected[index] and found[index]:
            shifts.add((found[index][0][0] - expected[index][0][0]) * bases[index])
    if len(shifts) > 1 and max(shifts) - min(shifts) > max(bases.values()):
        raise _failed("the tracks moved apart in time.")
    shift = min(shifts, default=Fraction(0))
    for index in order:
        moved = _round(shift / bases[index])
        expected[index] = [
            (pts + moved if pts is not None else None, *rest) for pts, *rest in expected[index]
        ]
    for index in order:
        kind = source_kind(analysis, index)
        if expected[index] != found[index]:
            if len(expected[index]) != len(found[index]):
                raise _failed(f"the number of {kind} packets changed.")
            raise _failed(f"a {kind} packet or its timing changed.")
        counts[kind] = counts.get(kind, 0) + len(found[index])
    return counts, shift, video_end


def source_kind(analysis: CutAnalysis, index: int) -> str:
    return next((s.kind for s in analysis.streams if s.index == index), "media")


def _chain_exact(
    source: InputContainer,
    plan: CutPlan,
    analysis: CutAnalysis,
    edges: ExactEdges,
    cancel: Event,
):
    return exact_packets(
        selected_packets(source, plan, analysis, cancel),
        plan,
        analysis,
        edges,
        next(v for v in source.streams.video if v.index == analysis.video_index),
        cancel,
    )


@dataclass
class _DecodeBudget:
    remaining: int
    deadline: float

    def spend(self, cancel: Event, packet: av.Packet) -> None:
        check_cut_cancel(cancel)
        self.remaining -= 1
        if self.remaining < 0 or time.monotonic() > self.deadline or packet.size > MAX_PACKET_BYTES:
            raise _failed("checking the cut edges exceeded the decoding limit. Try fewer cuts.")


def _decode_edge(
    path: Path,
    seek: Fraction,
    start: Fraction,
    end: Fraction,
    cancel: Event,
    budget: _DecodeBudget,
    slack: Fraction = Fraction(0),
) -> list[tuple[Fraction, bytes]]:
    """Decode the frames shown in [start, end) and hash them.

    Seeking can land before a keyframe in files without an index (MPEG-TS), and pictures
    before the window may lack references; only problems inside the window count.
    """
    # seeking without an index can land past the window; step further back until it fits
    for back in (0, 2, 10, 60, None):
        position = Fraction(0) if back is None else max(Fraction(0), seek - back)
        frames, late = _decode_window(path, position, start, end, cancel, budget, slack)
        if not late:
            return frames
    raise _failed("a cut edge could not be found in the output.")


def _picture_digest(frame: av.VideoFrame) -> bytes:
    """Hash the picture itself; plane buffers also hold row padding that can differ."""
    try:
        pixels = frame.to_ndarray()
    except (ValueError, NotImplementedError):
        # formats PyAV cannot export directly, such as 10-bit YUV, are converted exactly
        pixels = frame.reformat(format="rgb48le").to_ndarray()
    return hashlib.sha256(pixels.tobytes()).digest()


def _decode_window(
    path: Path,
    seek: Fraction,
    start: Fraction,
    end: Fraction,
    cancel: Event,
    budget: _DecodeBudget,
    slack: Fraction,
) -> tuple[list[tuple[Fraction, bytes]], bool]:
    """Frames in [start, end), and whether decoding began after `start`."""
    load_media_libraries()
    import av
    from av import logging as av_logging
    from av.error import FFmpegError

    frames = []
    first_seen: Fraction | None = None
    with av.open(str(path)) as container:
        stream = container.streams.video[0]
        if (
            stream.time_base is None
            or stream.codec_context.width * stream.codec_context.height > MAX_FRAME_PIXELS
        ):
            raise _failed("this video exceeds the boundary decoding limit.")
        # threaded decoding gives the same pictures, much faster on large frames
        stream.thread_type = "AUTO"
        if seek > 0:
            container.seek(int(seek / stream.time_base), stream=stream, backward=True)
        with av_logging.Capture() as logs:
            complete = False
            started = False
            window_logs = None
            for packet in container.demux(stream):
                budget.spend(cancel, packet)
                started |= packet.is_keyframe
                if not started:
                    continue
                try:
                    decoded = packet.decode()
                except FFmpegError:
                    if frames:
                        raise
                    continue
                for frame in decoded:
                    if not isinstance(frame, av.VideoFrame) or frame.pts is None:
                        continue
                    if frame.time_base is None:
                        raise _failed("a cut edge could not be decoded.")
                    moment = frame.pts * Fraction(frame.time_base)
                    if first_seen is None:
                        first_seen = moment
                        # a frame within the rounding slack is the window's own first frame
                        if moment > start + slack:
                            return [], True
                    if moment >= end:
                        complete = True
                        break
                    if moment >= start:
                        if frame.is_corrupt:
                            raise _failed("a cut edge could not be decoded.")
                        if window_logs is None:
                            window_logs = len(logs)
                        frames.append((moment - start, _picture_digest(frame)))
                if window_logs is not None and any(
                    level <= av_logging.WARNING for level, _, _ in logs[window_logs:]
                ):
                    raise _failed("the decoder reported a damaged cut edge.")
                if complete:
                    break
    return frames, first_seen is None


def _verify_audio_edges(plan: CutPlan, output: Path, cancel: Event, budget: _DecodeBudget) -> None:
    load_media_libraries()
    import av
    from av import logging as av_logging

    for segment in plan.segments:
        if segment.audio_output is None:
            continue
        with av.open(str(output)) as container:
            if not container.streams.audio:
                raise _failed("the audio is missing.")
            stream = container.streams.audio[0]
            stream.codec_context.options = {"err_detect": "explode"}
            rate = stream.codec_context.sample_rate
            quantum = Fraction(stream.codec_context.frame_size or 1024, rate)
            base = stream.time_base
            if base is None:
                raise _failed("the audio has no time base.")
            for start in (
                segment.audio_output.start.seconds,
                max(
                    segment.audio_output.start.seconds,
                    segment.audio_output.end.seconds - 3 * quantum,
                ),
            ):
                container.seek(int(start / base), stream=stream, backward=True)
                end = min(start + 3 * quantum, segment.audio_output.end.seconds)
                found = False
                with av_logging.Capture() as logs:
                    complete = False
                    for packet in container.demux(stream):
                        budget.spend(cancel, packet)
                        for frame in packet.decode():
                            if (
                                not isinstance(frame, av.AudioFrame)
                                or frame.pts is None
                                or frame.time_base is None
                                or frame.is_corrupt
                            ):
                                raise _failed("an audio cut edge could not be decoded.")
                            moment = frame.pts * Fraction(frame.time_base)
                            if moment >= end:
                                complete = True
                                break
                            found |= moment + Fraction(frame.samples, frame.sample_rate) > start
                        if any(level <= av_logging.WARNING for level, _, _ in logs):
                            raise _failed("the decoder reported a damaged audio cut edge.")
                        if complete:
                            break
                if not found:
                    raise _failed("an audio cut edge contains no samples.")


def edges_need_decoding(plan: CutPlan, analysis: CutAnalysis) -> bool:
    """Whether the video's cut edges are decoded to check them.

    A keyframe cut of a file whose keyframes all proved to be clean starts copies whole runs of
    pictures that end where nothing after them is needed (the analysis's safe ends), and every
    copied packet is compared byte for byte, so decoding its edges again only repeats that.
    Open GOPs and anything the analysis couldn't confirm are still decoded.
    """
    return plan.precision != "keyframes" or bool(plan.unverified) or bool(analysis.open_keyframes)


def _verify_boundaries(
    plan: CutPlan, output: Path, analysis: CutAnalysis, cancel: Event, shift: Fraction
) -> int:
    load_media_libraries()
    import av

    keys = [key.seconds for key in analysis.keyframes]
    frames = list(analysis.frames)
    budget = _DecodeBudget(MAX_BOUNDARY_FRAMES, time.monotonic() + MAX_BOUNDARY_SECONDS)
    elapsed = Fraction(0)
    checked = 0
    with av.open(str(output)) as container:
        output_base = container.streams.video[0].time_base
    # a container that rounds timestamps can move a frame by less than one of its ticks
    tolerance = Fraction(output_base) if output_base is not None else Fraction(0)
    for segment in plan.segments if edges_need_decoding(plan, analysis) else ():
        if segment.start_kind == "collapsed":
            continue
        start, end = segment.resolved.start.seconds, segment.resolved.end.seconds
        low, high = bisect_left(frames, start), bisect_left(frames, end)
        head = frames[low : min(high, low + 3)]
        tail = frames[max(low, high - 3) : high]
        windows = [(start, head[0], head[-1])]
        if tail and tail[0] > head[-1]:
            key = keys[bisect_right(keys, tail[0]) - 1]
            windows.append((max(start, key), tail[0], tail[-1]))
        for seek, first, last in windows:
            wanted = bisect_right(frames, last) - bisect_left(frames, first)
            # the packets were just checked byte for byte against the source's, so the source
            # would decode to the same pictures; what can still go wrong at an edge is a frame
            # that needs a packet the cut left out, which shows as a missing frame or a
            # decoder warning in the copy alone
            copied = _decode_edge(
                output,
                shift + elapsed + seek - start,
                shift + elapsed + first - start - tolerance / 2,
                shift + elapsed + last - start + tolerance / 2,
                cancel,
                budget,
                tolerance,
            )
            if len(copied) != wanted:
                raise _failed("frames at a cut edge are missing or repeated.")
            checked += len(copied)
        elapsed += end - start
    _verify_audio_edges(plan, output, cancel, budget)
    return checked


def verify_cut_output(
    plan: CutPlan,
    output: Path,
    cancel: Event,
    *,
    analysis: CutAnalysis | None = None,
    ffprobe: str | None = None,
    edges: ExactEdges | None = None,
    copied: list[PacketRecord] | None = None,
) -> CutVerification:
    load_media_libraries()
    from av.error import FFmpegError

    check_cut_cancel(cancel)
    binary = ffprobe or find_ffprobe()
    if not binary:
        raise _failed("FFprobe is not available.")
    # without an analysis the source is checked here; otherwise the caller checked it already
    analysis = analysis or prepare_cut(plan, cancel, binary)
    check_source_unchanged(plan)
    try:
        if (plan.precision == "exact") != (edges is not None):
            raise _failed("the exact cut edges are missing.")
        _verify_streams(plan, output, cancel, analysis, binary, edges.extradata if edges else None)
        counts, shift, video_end = _verify_packets(plan, output, analysis, cancel, edges, copied)
        _verify_duration(plan, output, analysis, video_end)
        video, audio = counts.get("video", 0), counts.get("audio", 0)
        if edges is not None:
            frames = verify_exact_frames(plan, output, analysis, cancel)
            _verify_audio_edges(
                plan,
                output,
                cancel,
                _DecodeBudget(MAX_BOUNDARY_FRAMES, time.monotonic() + MAX_BOUNDARY_SECONDS),
            )
        else:
            frames = _verify_boundaries(plan, output, analysis, cancel, shift)
    except FFmpegError as exc:
        raise _failed(f"the media could not be read ({exc}).") from exc
    # sign the source again: an edit during the copy that keeps the size and time must still
    # stop publishing
    validate_cut_source(plan, cancel)
    return CutVerification(video, audio, frames)


# --- Exact edges ---

# a correctly placed edge frame differs from its source only by encoding noise
MAX_EDGE_DIFFERENCE = 12.0
# frames closer than this (mean grey level) are treated as the same picture
MIN_ORDER_SEPARATION = 1.0
MAX_EXACT_DECODE_SECONDS = 600.0
# comparisons use small grey pictures, so long edges stay cheap to hold in memory
_CHECK_WIDTH = 256


def _exact_window(
    path: Path,
    index: int | None,
    origin: Fraction,
    start: Fraction,
    end: Fraction,
    deadline: float,
    cancel: Event,
) -> Iterator[tuple[Fraction, np.ndarray]]:
    load_media_libraries()
    import av
    import numpy as np
    from av.video.stream import VideoStream

    with av.open(str(path)) as container:
        stream = container.streams.video[0] if index is None else container.streams[index]
        if not isinstance(stream, VideoStream) or stream.time_base is None:
            raise _failed("a video has no time base.")
        stream.codec_context.options = {"err_detect": "explode"}
        stream.thread_type = "AUTO"
        container.seek(int((origin + start) / stream.time_base), stream=stream, backward=True)
        for packet in container.demux(stream):
            if cancel.is_set():
                raise CutAnalysisError("cut_cancelled", "Cutting was cancelled.")
            if time.monotonic() > deadline:
                raise CutAnalysisError(
                    "verification_failed", "The cut could not be verified: checking took too long."
                )
            for frame in packet.decode():
                if (
                    not isinstance(frame, av.VideoFrame)
                    or frame.pts is None
                    or frame.time_base is None
                ):
                    raise CutAnalysisError(
                        "verification_failed", "The cut could not be verified: a frame is damaged."
                    )
                moment = frame.pts * Fraction(frame.time_base) - origin
                if moment >= end:
                    return
                if moment >= start:
                    width = min(_CHECK_WIDTH, frame.width)
                    height = max(2, round(frame.height * width / frame.width))
                    small = frame.reformat(width=width, height=height, format="gray")
                    yield moment, small.to_ndarray().astype(np.int16)


def verify_exact_frames(plan: CutPlan, output: Path, analysis: CutAnalysis, cancel: Event) -> int:
    """Decode each cut edge and check every frame is the intended source picture.

    Copied frames must be identical. An encoded frame fails when it sits more than halfway
    towards a visibly different neighbour, which catches a shifted, missing or repeated frame
    while tolerating repeated frames in the source.
    """
    load_media_libraries()
    import numpy as np

    frames = analysis.frames
    ends = (*frames[1:], analysis.duration.seconds)
    presented = output_frame_times(plan, analysis)
    source = Path(plan.identity.path)
    deadline = time.monotonic() + MAX_EXACT_DECODE_SECONDS
    checked = 0
    shown = 0  # output frames before the current segment
    for segment in plan.segments:
        if segment.start_kind == "collapsed":
            continue
        low = bisect_left(frames, segment.resolved.start.seconds)
        high = bisect_left(frames, segment.resolved.end.seconds)
        copied = segment.copied
        copy_low = bisect_left(frames, copied.start.seconds) if copied else high
        copy_high = bisect_left(frames, copied.end.seconds) if copied else high
        windows = [(low, min(high, copy_low + 3)), (max(low, copy_high - 3), high)]
        if not copied or windows[0][1] >= windows[1][0]:
            windows = [(low, high)]
        for first, last in windows:
            if first >= last:
                continue
            before, after = max(0, first - 1), min(len(frames), last + 1)
            reference = dict(
                _exact_window(
                    source,
                    analysis.video_index,
                    analysis.origin.seconds,
                    frames[before],
                    ends[after - 1],
                    deadline,
                    cancel,
                )
            )
            # coarse containers round output times, so take the frames between midpoints
            head, tail = shown + first - low, shown + last - 1 - low
            out_start = (presented[head - 1] + presented[head]) / 2 if head else presented[0] - 1
            out_end = (
                (presented[tail] + presented[tail + 1]) / 2
                if tail + 1 < len(presented)
                else presented[tail] + 1
            )
            found = list(
                _exact_window(output, None, Fraction(0), out_start, out_end, deadline, cancel)
            )
            if len(found) != last - first:
                raise _failed("frames at a cut edge are missing or repeated.")
            for index, (_, image) in zip(range(first, last), found, strict=True):
                wanted = reference.get(frames[index])
                if wanted is None:
                    raise _failed("a frame moved.")
                if copy_low <= index < copy_high:
                    if not np.array_equal(image, wanted):
                        raise _failed("a copied frame changed.")
                    checked += 1
                    continue
                difference = float(np.abs(image - wanted).mean())
                misplaced = difference > MAX_EDGE_DIFFERENCE
                for neighbour_index in (index - 1, index + 1):
                    if not 0 <= neighbour_index < len(frames):
                        continue
                    neighbour = reference.get(frames[neighbour_index])
                    if neighbour is None:
                        continue
                    # repeated or near-identical source frames cannot be told apart, and
                    # swapping them is invisible; only judge order between distinct pictures
                    separation = float(np.abs(wanted - neighbour).mean())
                    nearer = difference - float(np.abs(image - neighbour).mean())
                    misplaced |= separation >= MIN_ORDER_SEPARATION and nearer > separation / 2
                if misplaced:
                    raise _failed("an encoded frame is out of place.")
                checked += 1
        shown += high - low
    return checked
