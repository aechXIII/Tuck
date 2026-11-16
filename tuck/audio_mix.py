"""Where each sound in an edit plays and how loud it is.

The export's FFmpeg graph and the native player's preview mix both take their placement, gain,
fade, loop and muted-stretch rules from here, so the preview sounds the way the export will.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace

from .models import (
    MIN_SEGMENT_DURATION,
    AudioClip,
    AudioTrack,
    EncodePlan,
    MuteRange,
    Profile,
    Segment,
    TimelineAudioPiece,
    map_source_range_to_output,
    source_audio_output_pieces,
)

# a piece that starts or ends this close to its clip's edge carries that edge's fade
_EDGE = 1e-6
# what a muted stretch leaves of a piece is dropped when it is shorter than one sample
_SLIVER = 1 / 192_000

# export request fields that only shape the picture, its size or its encoder. The preview's
# sound is planned without them, so a LUT, frame blending or a size that can't fit, which only
# the picture needs, never silences the preview
_PICTURE_FIELDS = frozenset(
    {
        "target_size_bytes",
        "resolution_mode",
        "custom_width",
        "custom_height",
        "short_side",
        "fps_mode",
        "custom_fps",
        "lut",
        "frame_blending",
        "rate_control",
        "explicit_bitrate",
        "scaler",
        "video_encoder",
        "crf",
        "cq",
        "tune",
        "two_pass",
        "preset",
        "workflow",
        "rate_control_method",
        "qp",
        "transform",
    }
)
# a size budget any timeline fits
_SOUND_PLAN_SIZE = 1 << 40


def preview_mix_request(request: Mapping[str, object]) -> dict[str, object]:
    """The export request with only what its sound depends on."""
    return {key: value for key, value in request.items() if key not in _PICTURE_FIELDS}


def preview_mix_profile(profile: Profile) -> Profile:
    """`profile`'s sound settings on a stock compression setup, for planning the preview's sound."""
    return Profile(
        name=profile.name,
        profile_id=profile.profile_id,
        target_size_bytes=_SOUND_PLAN_SIZE,
        audio_bitrate=profile.audio_bitrate,
        audio_channels=profile.audio_channels,
        audio_sample_rate=profile.audio_sample_rate,
        keep_audio=profile.keep_audio,
    )


def without_ranges(
    pieces: list[TimelineAudioPiece], ranges: tuple[MuteRange, ...]
) -> list[TimelineAudioPiece]:
    """`pieces` with the muted stretches taken out. Ranges are in the pieces' own `source_start`
    time, so a muted stretch stays on the same sound wherever the piece lands in the output."""
    if not ranges:
        return list(pieces)
    result: list[TimelineAudioPiece] = []
    for piece in pieces:
        kept = [(float(piece.source_start), float(piece.source_end))]
        for mute in ranges:
            next_kept: list[tuple[float, float]] = []
            for start, end in kept:
                if mute.end <= start or mute.start >= end:
                    next_kept.append((start, end))
                    continue
                if mute.start > start:
                    next_kept.append((start, float(mute.start)))
                if mute.end < end:
                    next_kept.append((float(mute.end), end))
            kept = next_kept
        for start, end in kept:
            if end - start >= _SLIVER:
                result.append(
                    TimelineAudioPiece(
                        start, end, piece.output_start + (start - float(piece.source_start))
                    )
                )
    return result


@dataclass(frozen=True)
class ClipPiece:
    """One stretch of an added clip: where it starts on the output, how long it plays and how
    far into the clip it begins. Only the pieces that hold the clip's own edges fade."""

    output_start: float
    duration: float
    local_offset: float
    gain_db: float
    fade_in: float
    fade_out: float


def clip_placements(
    clip: AudioClip, segments: list[Segment], positioned: bool
) -> list[TimelineAudioPiece]:
    """The stretches of `clip` that play: all of it on a timeline of moved clips, otherwise the
    parts over kept footage, moved up as the cuts between them close"""
    if positioned:
        return [TimelineAudioPiece(clip.timeline_start, clip.timeline_end, clip.timeline_start)]
    return map_source_range_to_output(segments, clip.timeline_start, clip.timeline_end)


def audible_placements(
    track: AudioTrack, clip: AudioClip, segments: list[Segment], positioned: bool
) -> list[TimelineAudioPiece]:
    """`clip_placements` less the track's muted stretches, which are counted in the same time
    as the clip's own place on the track"""
    return without_ranges(clip_placements(clip, segments, positioned), track.mute_ranges)


def clip_pieces(
    track: AudioTrack, clip: AudioClip, placements: list[TimelineAudioPiece]
) -> list[ClipPiece]:
    pieces: list[ClipPiece] = []
    for placement in placements:
        local_offset = placement.source_start - clip.timeline_start
        duration = placement.duration
        remaining_after = clip.timeline_duration - local_offset - duration
        pieces.append(
            ClipPiece(
                output_start=placement.output_start,
                duration=duration,
                local_offset=local_offset,
                gain_db=float(track.gain_db + clip.gain_db),
                fade_in=clip.fade_in if local_offset <= _EDGE else 0.0,
                fade_out=clip.fade_out if remaining_after <= _EDGE else 0.0,
            )
        )
    return pieces


def segment_alone(
    segments: list[Segment],
    audio_tracks: list[AudioTrack],
    source_audio_segments: list[Segment] | None,
    number: int,
) -> tuple[list[Segment], list[AudioTrack], list[Segment] | None]:
    """Segment `number` (from one) as an export of its own, with the sound it has in the whole one.

    A timeline whose segments were never moved counts added audio, its mutes and the kept source
    audio in the source's own time, so they follow the segment as they are. A placed timeline
    counts them in its own time: they move back by the segment's place, and what starts before
    it starts with it. A piece shorter than an audio clip can be is left out.
    """
    if not 1 <= number <= len(segments):
        raise ValueError(f"segment {number} isn't on the timeline")
    segment = segments[number - 1]
    if segment.timeline_start is None:
        return [Segment(segment.start, segment.end)], audio_tracks, source_audio_segments
    offset = float(segment.timeline_start)
    # the export ends with the segment, so a clip that starts after it isn't heard
    tracks = [
        replace(
            track,
            clips=[
                piece
                for clip in track.clips
                if clip.timeline_start - offset < segment.duration
                for piece in _clip_from(clip, offset)
            ],
            mute_ranges=tuple(
                MuteRange(max(0.0, mute.start - offset), mute.end - offset)
                for mute in track.mute_ranges
                if mute.end - offset > 0
            ),
        )
        for track in audio_tracks
    ]
    kept = None
    if source_audio_segments is not None:
        kept = [
            placed
            for audio in source_audio_segments
            if (placed := _placed_from(audio, offset)) is not None
        ]
    return [Segment(segment.start, segment.end, 0.0)], tracks, kept


def _placed_from(audio: Segment, offset: float) -> Segment | None:
    if audio.timeline_start is None:
        # counted in the source's time, so it follows the video wherever it is placed
        return audio
    start = audio.timeline_start - offset
    if start >= 0:
        return Segment(audio.start, audio.end, start)
    cut = -start
    if audio.duration - cut < MIN_SEGMENT_DURATION - 1e-9:
        return None
    return Segment(audio.start + cut, audio.end, 0.0)


def _clip_from(clip: AudioClip, offset: float) -> list[AudioClip]:
    start = clip.timeline_start - offset
    if start >= 0:
        return [replace(clip, timeline_start=start)]
    cut = -start
    remaining = clip.timeline_duration - cut
    if remaining < MIN_SEGMENT_DURATION - 1e-9:
        return []
    # the clip is already playing where the segment starts, so its fade in is behind it
    if not clip.loop:
        return [
            replace(
                clip,
                timeline_start=0.0,
                source_in=clip.source_in + cut,
                timeline_duration=remaining,
                fade_in=0.0,
                fade_out=min(clip.fade_out, remaining),
            )
        ]
    # a loop picked up partway plays the rest of its round, then loops from its start again
    phase = cut % clip.source_duration
    head = min(clip.source_duration - phase, remaining)
    pieces = []
    if head >= MIN_SEGMENT_DURATION - 1e-9:
        last = head >= remaining - _EDGE
        pieces.append(
            replace(
                clip,
                timeline_start=0.0,
                source_in=clip.source_in + phase,
                timeline_duration=head,
                fade_in=0.0,
                fade_out=min(clip.fade_out, head) if last else 0.0,
                loop=False,
            )
        )
    if remaining - head >= MIN_SEGMENT_DURATION - 1e-9:
        pieces.append(
            replace(
                clip,
                timeline_start=head,
                timeline_duration=remaining - head,
                fade_in=0.0,
                fade_out=min(clip.fade_out, remaining - head),
            )
        )
    return pieces


def audible_clips(plan: EncodePlan) -> list[tuple[AudioTrack, AudioClip]]:
    """The added clips that play: muted tracks and muted clips are left out"""
    return [
        (track, clip)
        for track in plan.audio_tracks
        if not track.muted
        for clip in track.clips
        if not clip.muted
    ]


@dataclass(frozen=True)
class MixPiece:
    """A stretch of one sound on the player's timeline. `source_in` is where it starts in the
    file; with `loop_span` the file's next `loop_span` seconds repeat from `loop_start`."""

    start: float
    end: float
    source_in: float
    gain: float
    fade_in: float = 0.0
    fade_out: float = 0.0
    loop_start: float = 0.0
    loop_span: float = 0.0


@dataclass(frozen=True)
class MixVoice:
    """One sound stream to decode: the video's own stream `stream`, or an added file's first"""

    path: str
    stream: int
    pieces: tuple[MixPiece, ...]


@dataclass(frozen=True)
class PreviewMix:
    duration: float
    voices: tuple[MixVoice, ...]


def db_to_gain(db: float) -> float:
    return float(10 ** (db / 20))


def _timeline_length(plan: EncodePlan, positioned: bool) -> float:
    if positioned:
        return float(plan.effective_duration)
    if plan.source_info is not None and plan.source_info.duration > 0:
        return float(plan.source_info.duration)
    return float(max((segment.end for segment in plan.effective_segments), default=0.0))


def _source_pieces(plan: EncodePlan, positioned: bool) -> list[TimelineAudioPiece]:
    """The source's sound on the player's timeline. With moved clips that is the export's own
    output time; without them it is the source's time, which the player skips cuts in"""
    segments = plan.effective_segments
    if positioned:
        return source_audio_output_pieces(segments, plan.source_audio_segments)
    audible = plan.source_audio_segments if plan.source_audio_segments is not None else segments
    return [TimelineAudioPiece(segment.start, segment.end, segment.start) for segment in audible]


def compile_preview_mix(plan: EncodePlan) -> PreviewMix:
    """The mix the native player plays for `plan`, from the same rules as the export.

    The preview sums every source stream the export keeps, as the export does when it mixes
    them into one track (with Separate tracks it writes each as its own), and applies gains
    above 0 dB as the export does, without a limiter. Even out loudness is left out: it works
    over the whole export, so the preview plays the levels as they are set."""
    segments = plan.effective_segments
    positioned = bool(segments and segments[0].timeline_start is not None)
    duration = _timeline_length(plan, positioned)
    if not plan.audio_enabled:
        return PreviewMix(duration, ())
    voices: list[MixVoice] = []
    if plan.source_info is None or plan.source_info.has_audio:
        source_pieces = _source_pieces(plan, positioned)
        for track in plan.kept_source_tracks:
            pieces = without_ranges(source_pieces, track.mute_ranges)
            gain = db_to_gain(track.gain_db)
            voices.append(
                MixVoice(
                    plan.source,
                    track.index,
                    tuple(
                        MixPiece(
                            piece.output_start,
                            piece.output_start + piece.duration,
                            piece.source_start,
                            gain,
                        )
                        for piece in pieces
                        if piece.duration > 0
                    ),
                )
            )
    added: dict[str, list[MixPiece]] = {}
    for track, clip in audible_clips(plan):
        for piece in clip_pieces(
            track, clip, audible_placements(track, clip, segments, positioned)
        ):
            # without moved clips the player skips cuts itself, so each piece stays at its
            # source time, but fades and loop phase still follow the export's pieces
            start = piece.output_start if positioned else clip.timeline_start + piece.local_offset
            into = piece.local_offset
            if clip.loop and clip.source_duration > 0:
                into %= clip.source_duration
            added.setdefault(clip.source, []).append(
                MixPiece(
                    start=start,
                    end=start + piece.duration,
                    source_in=clip.source_in + into,
                    gain=db_to_gain(piece.gain_db),
                    # the export's afade finishes inside a piece shorter than the fade
                    fade_in=min(piece.fade_in, piece.duration),
                    fade_out=min(piece.fade_out, piece.duration),
                    loop_start=clip.source_in if clip.loop else 0.0,
                    loop_span=clip.source_duration if clip.loop else 0.0,
                )
            )
    for path, pieces in added.items():
        voices.append(MixVoice(path, 0, tuple(sorted(pieces, key=lambda piece: piece.start))))
    return PreviewMix(duration, tuple(voices))


def compile_cut_preview_mix(
    source: str, segments: list[Segment], stream_count: int, include_audio: bool, moved: bool
) -> PreviewMix:
    """A lossless cut keeps the source's own tracks untouched, so its preview is every stream at
    full level over the kept segments, as the cut will be.

    Moved clips in a cut are always in source order with no gaps, so they play back to back as
    the cut writes them; without moves the player's timeline is the source's own time."""
    placed: list[MixPiece] = []
    at = 0.0
    for segment in segments:
        if segment.end <= segment.start:
            continue
        start = at if moved else segment.start
        placed.append(MixPiece(start, start + segment.duration, segment.start, 1.0))
        at += segment.duration
    duration = at if moved else float(max((s.end for s in segments), default=0.0))
    if not include_audio or stream_count <= 0:
        return PreviewMix(duration, ())
    pieces = tuple(placed)
    return PreviewMix(
        duration, tuple(MixVoice(source, index, pieces) for index in range(stream_count))
    )
