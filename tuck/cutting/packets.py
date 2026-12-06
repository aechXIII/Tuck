from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections.abc import Iterator
from fractions import Fraction
from itertools import pairwise
from pathlib import Path
from threading import Event
from typing import TYPE_CHECKING

from ..media_libraries import load_media_libraries
from ..models.cutting import CutAnalysis, CutPlan, CutRequest
from .analysis import CutAnalysisError, analyze_source, check_cancel, source_identity
from .output_timing import decode_times, output_frame_times, round_div, ticks_from, to_ticks
from .planner import OUTPUT_FORMATS, CutPlanChanged, plan_cut
from .timeline import MAX_PACKET_BYTES, MAX_PACKETS

# imported inside functions after load_media_libraries(), so the backend starts without them
if TYPE_CHECKING:
    import av
    from av.container import InputContainer


# a seek lands this far before the first packet a cut needs, since files interleave their
# tracks loosely; landing too late is caught and the copy starts over from the beginning
SEEK_MARGIN = Fraction(1)


class SeekMissed(Exception):
    """A seek landed after a packet the cut needs, or on a packet the analysis doesn't know."""


def check_cut_cancel(cancel: Event) -> None:
    check_cancel(cancel, "cut_cancelled", "Cutting was cancelled.")


def validate_cut_source(plan: CutPlan, cancel: Event) -> None:
    check_cut_cancel(cancel)
    try:
        identity = source_identity(Path(plan.identity.path), cancel, plan.identity)
    except CutAnalysisError:
        raise
    except (OSError, ValueError) as exc:
        raise CutAnalysisError(
            "source_changed", "The video is no longer available. Add it again before exporting."
        ) from exc
    if identity != plan.identity:
        raise CutAnalysisError("source_changed", "The video changed. Read its keyframes again.")


def check_source_unchanged(plan: CutPlan) -> None:
    """A quick check that the source was not replaced or edited since its bytes were hashed."""
    try:
        stat = Path(plan.identity.path).stat()
    except OSError as exc:
        raise CutAnalysisError(
            "source_changed", "The video is no longer available. Add it again before exporting."
        ) from exc
    if (stat.st_size, stat.st_mtime_ns) != (plan.identity.size, plan.identity.mtime_ns):
        raise CutAnalysisError("source_changed", "The video changed. Read its keyframes again.")


def prepare_cut(
    plan: CutPlan, cancel: Event, ffprobe: str | None, *, reuse_analysis: bool = True
) -> CutAnalysis:
    validate_cut_source(plan, cancel)
    if (
        plan.issues
        or plan.precision not in ("keyframes", "exact")
        or "." + plan.container not in OUTPUT_FORMATS
    ):
        raise CutAnalysisError("unsupported_cut", "This cut plan is not ready to export.")
    source, output = Path(plan.identity.path), Path(plan.output_path)
    if output.resolve() == source.resolve() or (output.exists() and output.samefile(source)):
        raise CutAnalysisError("invalid_output", "Choose an output name different from the source.")
    # the identity check above found the bytes unchanged, so an analysis of them still holds
    analysis = plan.analysis if reuse_analysis else None
    if analysis is None or analysis.identity != plan.identity:
        analysis = analyze_source(source, cancel, lambda _: None, plan.identity, ffprobe=ffprobe)
    if analysis.identity != plan.identity:
        raise CutAnalysisError("source_changed", "The video changed. Read its keyframes again.")
    if analysis.issues:
        raise CutAnalysisError(analysis.issues[0].code, analysis.issues[0].message)
    rebuilt = plan_cut(
        plan.request
        or CutRequest(
            str(source),
            tuple(s.requested for s in plan.segments),
            plan.precision,
            plan.include_audio,
            str(output.parent),
            output.name,
        ),
        analysis,
    )
    if (
        not plan.segments
        or rebuilt.issues
        or rebuilt.segments != plan.segments
        or rebuilt.exported_duration != plan.exported_duration
    ):
        raise CutPlanChanged(rebuilt)
    return analysis


def rebuild_cut_plan(plan: CutPlan, cancel: Event, *, ffprobe: str | None = None) -> CutPlan:
    # a retry reads the keyframes again rather than trusting the earlier scan
    analysis = prepare_cut(plan, cancel, ffprobe, reuse_analysis=False)
    if plan.request is None:
        raise CutAnalysisError("plan_changed", "Review the cut plan before retrying.")
    rebuilt = plan_cut(plan.request, analysis)
    if rebuilt.fingerprint != plan.fingerprint:
        raise CutPlanChanged(rebuilt)
    return rebuilt


def _track_times(
    plan: CutPlan, analysis: CutAnalysis
) -> dict[int, tuple[int, dict[int, list[tuple[int, int]]]]]:
    """For each kept track: a denominator, and packet number -> [(output start, output
    duration), ...] as whole numbers over that denominator."""
    ranges = [
        (s.resolved.start.seconds, s.resolved.end.seconds)
        for s in plan.segments
        if s.start_kind != "collapsed"
    ]
    tracks_by_index = {t.index: t for t in analysis.tracks}
    result: dict[int, tuple[int, dict[int, list[tuple[int, int]]]]] = {}
    for track in plan.tracks:
        if not track.keep or track.index not in tracks_by_index:
            continue
        packets = tracks_by_index[track.index].whole_times
        # one denominator that also holds every segment edge, so each packet costs a few
        # whole-number steps rather than fraction math
        scale = math.lcm(
            packets.denominator,
            *(edge.denominator for pair in ranges for edge in pair),
            *(piece.output_start.seconds.denominator for piece in track.segments),
        )
        step = scale // packets.denominator
        times: dict[int, list[tuple[int, int]]] = {}
        elapsed = 0
        for number, piece in enumerate(track.segments):
            first, last = (
                (int(ranges[number][0] * scale), int(ranges[number][1] * scale))
                if number < len(ranges)
                else (0, 0)
            )
            anchor = packets.starts[piece.first] * step if piece.stop > piece.first else 0
            output_start = int(piece.output_start.seconds * scale)
            for index in range(piece.first, piece.stop):
                start, duration = packets.starts[index] * step, packets.durations[index] * step
                if piece.clip:
                    shown = max(start, first)
                    until = min(start + duration, last) if duration else shown
                    times.setdefault(index, []).append((elapsed + shown - first, until - shown))
                else:
                    # keep the source spacing inside a segment, so a gap in the source audio
                    # is not closed up and later sound does not move earlier
                    times.setdefault(index, []).append((output_start + start - anchor, duration))
            elapsed += last - first
        result[track.index] = (scale, times)
    return result


def selected_packets(
    incoming: InputContainer,
    plan: CutPlan,
    analysis: CutAnalysis,
    cancel: Event,
    *,
    kind: str | None = None,
    seek: bool = False,
) -> Iterator[av.Packet]:
    """Stream the planned packets with their joined output timestamps, without encoding.

    Reading stops once every planned packet is out. With `seek`, reading starts shortly before
    the first packet the cut needs instead of at the file's start; it raises `SeekMissed`
    before anything is lost if the seek can't be trusted, and the caller copies again
    without it.
    """
    load_media_libraries()
    import av

    origin = analysis.origin.seconds
    segments = [s for s in plan.segments if s.start_kind != "collapsed"]
    offsets = []
    elapsed = Fraction(0)
    for segment in segments:
        offsets.append(elapsed - segment.resolved.start.seconds)
        elapsed += segment.resolved.end.seconds - segment.resolved.start.seconds
    # every packet of a stream carries that stream's time base
    bases: dict[int, Fraction] = {}
    # the video is placed in whole ticks, since fraction math on every frame of a long
    # video costs seconds: where each segment starts and ends, and how far it moves
    starts: list[int] = []
    ends: list[int] = []
    shifts: list[Fraction] = []
    # output time -> how long that frame shows, both in ticks
    lengths: dict[int, int] = {}
    last_length = 0
    presented = output_frame_times(plan, analysis)
    decoding = decode_times(presented, analysis.reorder_frames)
    decoded = 0
    tracks = _track_times(plan, analysis)
    counters: dict[int, int | None] = dict.fromkeys(tracks, -1)
    wanted = [analysis.video_index, *tracks]
    streams = [
        s for s in incoming.streams if s.index in wanted and (kind is None or s.type == kind)
    ]
    reading = {s.index for s in streams}
    video_read = analysis.video_index in reading
    # the last packet number each track needs; the video is done once every frame is out
    last_needed = {
        i: max(times) if times else -1 for i, (_, times) in tracks.items() if i in reading
    }
    # after the last frame, a few more are read: one the decoder held back would still belong
    extra = 0
    landing = _seek(incoming, plan, analysis, tracks, reading) if seek else None
    if landing is not None:
        counters = dict.fromkeys(tracks)
    for count, packet in enumerate(incoming.demux(*streams), 1):
        check_cut_cancel(cancel)
        if count > MAX_PACKETS or packet.size > MAX_PACKET_BYTES:
            raise CutAnalysisError("cut_failed", "The video exceeds the packet copy limit.")
        pts = packet.pts
        if not packet.size or pts is None:
            continue
        stream_index = packet.stream.index
        if landing is not None and stream_index in landing.unplaced:
            landing.place(packet, pts, counters)
        base = bases.get(stream_index)
        if base is None:
            time_base = packet.time_base
            if not time_base:
                raise CutAnalysisError("cut_failed", "A media packet cannot be copied safely.")
            base = bases[stream_index] = Fraction(time_base)
            if stream_index == analysis.video_index:
                starts = [ticks_from(s.resolved.start.seconds + origin, base) for s in segments]
                ends = [ticks_from(s.resolved.end.seconds + origin, base) for s in segments]
                shifts = [(offset - origin) / base for offset in offsets]
                # a frame shows until the next kept frame or the end; an MP4 source stores
                # gaps between decode times instead, and the muxer ends the file from them
                shown = [to_ticks(time, base) for time in (*presented, elapsed)]
                lengths = {start: end - start for start, end in pairwise(shown)}
                last_length = shown[-1] - shown[-2] if presented else 0
        if packet.is_corrupt:
            raise CutAnalysisError("cut_failed", "A media packet cannot be copied safely.")
        if stream_index == analysis.video_index:
            index = bisect_right(starts, pts) - 1
            if index < 0 or pts >= ends[index]:
                if (not video_read or decoded == len(decoding)) and _tracks_done(
                    counters, last_needed
                ):
                    extra += 1
                    if extra > analysis.reorder_frames:
                        return
                continue
            if decoded >= len(decoding):
                raise CutAnalysisError("plan_changed", "The video frames changed since analysis.")
            shift = shifts[index]
            packet.pts = round_div(pts * shift.denominator + shift.numerator, shift.denominator)
            length = lengths.get(packet.pts)
            if length is None:
                raise CutAnalysisError("plan_changed", "The video frames changed since analysis.")
            # the last picture decoded lasts as long as the last frame shown; see decode_times
            packet.duration = last_length if decoded == len(decoding) - 1 else length
            packet.dts = to_ticks(decoding[decoded], base)
            decoded += 1
            yield packet
            continue
        counted = counters[stream_index]
        number = (counted if counted is not None else -1) + 1
        counters[stream_index] = number
        scale, times = tracks[stream_index]
        placements = times.get(number)
        if not placements:
            if not video_read and _tracks_done(counters, last_needed):
                return
            continue
        divisor = scale * base.numerator
        for number, (start, duration) in enumerate(placements):
            # a subtitle shown across a cut appears once in each kept part
            copy = packet if number == len(placements) - 1 else av.Packet(bytes(packet))
            copy.stream = packet.stream
            copy.time_base = packet.time_base
            copy.pts = copy.dts = round_div(start * base.denominator, divisor)
            if duration:
                copy.duration = round_div(duration * base.denominator, divisor)
            yield copy


def _tracks_done(counters: dict[int, int | None], last_needed: dict[int, int]) -> bool:
    for index, last in last_needed.items():
        counted = counters[index]
        # a track the cut needs nothing from is done whether or not it was read
        if last >= 0 and (counted is None or counted < last):
            return False
    return True


class _Landing:
    """Where a seek put each stream, worked out from the first packet read of it."""

    def __init__(
        self,
        analysis: CutAnalysis,
        first_frame: int,
        first_needed: dict[int, int],
    ) -> None:
        self._analysis = analysis
        self._first_frame = first_frame
        self._first_needed = first_needed
        self.unplaced = {analysis.video_index, *first_needed}

    def place(self, packet: av.Packet, pts: int, counters: dict[int, int | None]) -> None:
        index = packet.stream.index
        self.unplaced.discard(index)
        if index == self._analysis.video_index:
            # the copy starts on a keyframe at or before the first frame kept
            if pts > self._first_frame or not packet.is_keyframe:
                raise SeekMissed
            return
        base = packet.time_base
        if base is None:
            raise SeekMissed
        track = next(t for t in self._analysis.tracks if t.index == index)
        whole = track.whole_times
        start = (pts * Fraction(base) - self._analysis.origin.seconds) * whole.denominator
        number = bisect_left(whole.starts, start)
        # the packet must be one the analysis counted, and the only one at that time
        if (
            start.denominator != 1
            or number >= len(whole.starts)
            or whole.starts[number] != start
            or (number + 1 < len(whole.starts) and whole.starts[number + 1] == start)
            or number > self._first_needed[index]
        ):
            raise SeekMissed
        counters[index] = number - 1


def _seek(
    incoming: InputContainer,
    plan: CutPlan,
    analysis: CutAnalysis,
    tracks: dict[int, tuple[int, dict[int, list[tuple[int, int]]]]],
    reading: set[int],
) -> _Landing | None:
    """Seek shortly before the first packet the cut needs; None when reading from the start."""
    segments = [s for s in plan.segments if s.start_kind != "collapsed"]
    video = incoming.streams[analysis.video_index]
    if not segments or video.time_base is None or analysis.video_index not in reading:
        return None
    origin = analysis.origin.seconds
    first = segments[0].resolved.start.seconds
    earliest = first
    first_needed: dict[int, int] = {}
    by_index = {t.index: t for t in analysis.tracks}
    for index, (_, times) in tracks.items():
        if index not in reading or not times:
            continue
        first_needed[index] = min(times)
        earliest = min(earliest, by_index[index].packets[first_needed[index]].start.seconds)
    target = earliest - SEEK_MARGIN
    if target <= 0:
        return None
    base = Fraction(video.time_base)
    incoming.seek(int((target + origin) / base), stream=video, backward=True, any_frame=False)
    return _Landing(analysis, ticks_from(first + origin, base), first_needed)
