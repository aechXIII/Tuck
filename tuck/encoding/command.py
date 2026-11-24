from __future__ import annotations

import math
import os
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
from struct import pack
from typing import TYPE_CHECKING

from ..audio_mix import (
    ClipPiece,
    audible_clips,
    audible_placements,
    clip_pieces,
    without_ranges,
)
from ..models import (
    RCM_CBR,
    RCM_CQ,
    RCM_CQP,
    RCM_CRF,
    RCM_VBR,
    AudioClip,
    AudioTrack,
    EncodePlan,
    Segment,
    SourceAudioTrack,
    TimelineAudioPiece,
    audio_independent_from_pieces,
    positioned_frame_ranges,
    segment_timeline_duration,
    source_audio_output_pieces,
)
from ..models.encoding_policy import (
    AMF_ENCODERS,
    AV1_ENCODERS,
    CAPPABLE_QUALITY_ENCODERS,
    CPU_ENCODERS,
    HEVC_ENCODERS,
    NVENC_ENCODERS,
    VAAPI_ENCODERS,
    av1_qindex,
    native_preset_for_encoder,
)
from ..motionade.comment import export_comment
from ..probe import clean_read_start
from . import filters as _filters
from .filters import build_plan_video_filters, join_video_filters
from .hardware_decoding import BLEND_DECODE_CODECS

if TYPE_CHECKING:
    from .frame_blending import TmixBlend
    from .hardware_decoding import HardwareDecode
    from .vaapi import VaapiEncodeDevice

scaler_to_ffmpeg_flag = _filters.scaler_to_ffmpeg_flag


# Even out loudness evens the whole export to a level that sits well next to other shared
# videos: -14 LUFS integrated, the level most sharing sites and players play at, with true
# peaks held 1.5 dB under full scale so the AAC encoder doesn't push them over. One pass in
# dynamic mode brings quiet stretches up and loud ones down as it goes; a measured second
# pass would only set one gain for the whole clip, which leaves a quiet mic quiet next to a
# loud game. loudnorm works at 192 kHz inside, so the output goes back to the export's rate.
LOUDNESS_TARGET = "loudnorm=I=-14:TP=-1.5:LRA=11"
# measured on 1080p game footage: keeps up with the frames being made, and shows the blur cleanly
MOTIONADE_PREVIEW_PRESET = "superfast"
MOTIONADE_PREVIEW_CRF = 16


def _source_audio(track: int) -> str:
    # tracks are always mapped by number; left to itself FFmpeg would pick the one with the
    # most channels and drop the rest
    return f"0:a:{track}"


def fmt_ffmpeg_time(seconds: float) -> str:
    if seconds < 0:
        seconds = 0.0
    return f"{seconds:.3f}"


def _segment_atrim(
    graph_parts: list[str],
    segment: Segment,
    label: str,
    *,
    stream: str,
    preserve_offset: bool = False,
) -> None:
    start = fmt_ffmpeg_time(segment.start)
    end = fmt_ffmpeg_time(segment.end)
    if preserve_offset:
        duration = fmt_ffmpeg_time(segment.duration)
        graph_parts.append(
            f"[{stream}]atrim=start={start}:end={end},asetpts=PTS-{start}/TB,"
            f"aresample=async=1:first_pts=0,apad=whole_dur={duration},"
            f"atrim=duration={duration}[{label}]"
        )
    else:
        graph_parts.append(f"[{stream}]atrim=start={start}:end={end},asetpts=PTS-STARTPTS[{label}]")


def _source_audio_chain(
    graph_parts: list[str],
    plan: EncodePlan,
    segments: list[Segment],
    source_pieces: list[TimelineAudioPiece],
    *,
    track: SourceAudioTrack,
    position: int,
    audio_independent: bool,
    blending: bool,
    output_duration: str,
) -> list[str]:
    """One source audio track with the timeline's source audio edits, as labels to mix"""
    stream = _source_audio(track.index)
    # the first output track keeps the plain labels; the others are told apart by a prefix
    prefix = f"t{position}" if position else ""
    mix_inputs: list[str] = []
    if audio_independent:
        for piece in without_ranges(source_pieces, track.mute_ranges):
            filters = [
                f"atrim=start={fmt_ffmpeg_time(piece.source_start)}:"
                f"end={fmt_ffmpeg_time(piece.source_end)}",
                "asetpts=PTS-STARTPTS",
            ]
            if blending:
                # retain silence before delayed source audio on the shared video clock
                filters[-1] = f"asetpts=PTS-{fmt_ffmpeg_time(piece.source_start)}/TB"
                filters.append("aresample=async=1:first_pts=0")
            if abs(track.gain_db) > 1e-9:
                filters.append(f"volume={track.gain_db:.2f}dB")
            filters.extend(
                [
                    f"adelay={max(0, round(piece.output_start * 1000))}:all=1",
                    "asetpts=N/SR/TB",
                    f"apad=whole_dur={output_duration}",
                    f"atrim=duration={output_duration}",
                ]
            )
            mix_label = f"{prefix}mix{len(mix_inputs)}"
            graph_parts.append(f"[{stream}]{','.join(filters)}[{mix_label}]")
            mix_inputs.append(f"[{mix_label}]")
        if not mix_inputs:
            # muted from end to end, the track is still written, as silence of the same length
            graph_parts.append(
                f"[{stream}]volume=0,asetpts=PTS-STARTPTS,apad=whole_dur={output_duration},"
                f"atrim=duration={output_duration}[{prefix}mix0]"
            )
            mix_inputs.append(f"[{prefix}mix0]")
        return mix_inputs

    source_audio_inputs: list[str] = []
    for index, segment in enumerate(segments):
        _segment_atrim(
            graph_parts,
            segment,
            f"{prefix}sa{index}",
            stream=stream,
            preserve_offset=blending,
        )
        source_audio_inputs.append(f"[{prefix}sa{index}]")
    if not source_audio_inputs:
        graph_parts.append(f"[{stream}]asetpts=PTS-STARTPTS[{prefix}sa0]")
        source_audio_inputs.append(f"[{prefix}sa0]")
    source_audio_label = f"{prefix}sa0"
    if len(source_audio_inputs) > 1:
        graph_parts.append(
            "".join(source_audio_inputs)
            + f"concat=n={len(source_audio_inputs)}:v=0:a=1[{prefix}sacat]"
        )
        source_audio_label = f"{prefix}sacat"
    source_filters: list[str] = []
    if abs(track.gain_db) > 1e-9:
        source_filters.append(f"volume={track.gain_db:.2f}dB")
    source_filters.extend(
        [
            f"apad=whole_dur={output_duration}",
            f"atrim=duration={output_duration}",
        ]
    )
    graph_parts.append(f"[{source_audio_label}]{','.join(source_filters)}[{prefix}mix0]")
    return [f"[{prefix}mix0]"]


def _mix_to(graph_parts: list[str], mix_inputs: list[str], label: str, finish: str = "") -> None:
    """Sums `mix_inputs` into one output track; `finish` runs on the sum, such as loudnorm"""
    if len(mix_inputs) == 1:
        graph_parts.append(f"{mix_inputs[0]}{finish or 'anull'}[{label}]")
    else:
        graph_parts.append(
            "".join(mix_inputs) + f"amix=inputs={len(mix_inputs)}:duration=longest:"
            f"dropout_transition=0:normalize=0{',' + finish if finish else ''}[{label}]"
        )


def _place_video(graph_parts: list[str], segments: list[Segment], fps: float) -> list[str]:
    # tmix produces only occupied frames; restore their shared project slots
    result = [part.replace("[vout]", "[vjoined]") for part in graph_parts]
    ranges = [(first, count) for first, count in positioned_frame_ranges(segments, fps) if count]
    frames = sum(count for _, count in ranges)
    # concat can end before its last numbered frame when a short piece loses its duration
    result.append(
        f"[vjoined]settb=1/{fps:.9f},setpts=N,tpad=stop_mode=clone:stop=1,"
        f"fps={fps:.9f}:eof_action=pass,trim=end_frame={frames}[placed_grid]"
    )
    count = len(ranges)
    if count > 1:
        result.append(f"[placed_grid]split={count}" + "".join(f"[place{i}]" for i in range(count)))
    source_cursor = 0
    project_cursor = 0
    total_frames = math.ceil(segment_timeline_duration(segments) * fps - 1e-8)
    for index, (first, frames) in enumerate(ranges):
        label = f"place{index}" if count > 1 else "placed_grid"
        filters = (
            f"trim=start_frame={source_cursor}:end_frame={source_cursor + frames},"
            f"settb=1/{fps:.9f},setpts=N"
        )
        gap = max(0, first - project_cursor)
        if gap:
            filters += f",tpad=start={gap}:start_mode=add:color=black"
        if index == count - 1 and first + frames < total_frames:
            filters += f",tpad=stop={total_frames - first - frames}:stop_mode=add:color=black"
        result.append(f"[{label}]{filters}[placed{index}]")
        source_cursor += frames
        project_cursor = first + frames
    labels = "".join(f"[placed{i}]" for i in range(count))
    result.append(labels + (f"concat=n={count}:v=1:a=0" if count > 1 else "null") + "[placed_cat]")
    result.append(f"[placed_cat]settb=1/{fps:.9f},setpts=N[vout]")
    return result


def held_start_filters(plan: EncodePlan, read_from: float = 0.0) -> list[str]:
    """Filters that show a source's first clean picture in place of the ones before it.

    A source cut without starting on a keyframe begins with pictures that lean on ones cut away
    (`plan.clean_start`). FFmpeg 7.1's HEVC decoder builds them on gray, and its H.264 and AV1
    decoders leave them out, which leaves the picture starting late or, once segments are cut
    with STARTPTS, out of step with the sound. `read_from` is where the input's reading starts,
    which the filters count as 0.
    """
    info = plan.source_info
    rate = info.decision_fps if info is not None else 0.0
    held = plan.clean_start - read_from
    if not math.isfinite(held) or rate <= 0 or held * rate <= 0.5:
        return []
    fps = Fraction(rate).limit_denominator(100_000)
    return [
        f"trim=start={held - 0.5 / rate:.6f}",
        # copies of the first picture left fill the start back to 0
        f"fps={fps.numerator}/{fps.denominator}:start_time=0",
    ]


def placed_source_video_graph(plan: EncodePlan, filters: list[str], fps: float) -> list[str]:
    parts = []
    labels = []
    held = "".join(f"{step}," for step in held_start_filters(plan))
    cursor = 0
    rate = Fraction(fps).limit_denominator(100_000)
    clock = f"settb={rate.denominator}/{rate.numerator},setpts=N"
    ranges = positioned_frame_ranges(plan.effective_segments, fps)
    last = max((index for index, (_, count) in enumerate(ranges) if count), default=-1)
    total_frames = math.ceil(plan.effective_duration * fps - 1e-8)
    for index, (segment, (first, count)) in enumerate(
        zip(plan.effective_segments, ranges, strict=True)
    ):
        if not count:
            continue
        at = segment.timeline_start
        if at is None:
            raise ValueError("Placed video requires timeline_start on every segment")
        # sample on the project grid before joining, so every source edge keeps its phase
        chain = (
            f"trim=start={segment.start:.9f}:end={segment.end:.9f},"
            f"setpts=PTS-({segment.start:.9f}-{at:.9f})/TB,"
            f"fps={rate.numerator}/{rate.denominator}:start_time={first / fps:.9f}:eof_action=pass,"
            f"{clock},tpad=stop_mode=clone:stop={count},trim=end_frame={count}"
        )
        if first > cursor:
            chain += f",tpad=start={first - cursor}:start_mode=add:color=black"
        if index == last and first + count < total_frames:
            chain += f",tpad=stop={total_frames - first - count}:stop_mode=add:color=black"
        parts.append(f"[0:v]{held}{chain}[placed_source{index}]")
        labels.append(f"[placed_source{index}]")
        cursor = first + count
    if not labels:
        count = max(1, math.ceil(plan.effective_duration * fps - 1e-8))
        parts.append(
            f"[0:v]trim=end_frame=1,{clock},drawbox=color=black:t=fill,"
            f"tpad=stop_mode=clone:stop={count},trim=end_frame={count}[placed_black]"
        )
        labels.append("[placed_black]")
    if len(labels) > 1:
        parts.append("".join(labels) + f"concat=n={len(labels)}:v=1:a=0[placed_joined]")
        joined = "[placed_joined]"
    else:
        joined = labels[0]
    parts.append(
        joined + clock + "," + (join_video_filters(filters) if filters else "null") + "[vout]"
    )
    return parts


def _imported_clip_filters(
    plan: EncodePlan,
    clip: AudioClip,
    piece: ClipPiece,
    output_duration: str,
) -> list[str]:
    local_offset = piece.local_offset
    piece_duration = piece.duration
    if clip.loop:
        loop_samples = max(
            1,
            round(clip.source_duration * max(1, plan.audio_sample_rate)),
        )
        filters = [
            f"atrim=start={fmt_ffmpeg_time(clip.source_in)}:end={fmt_ffmpeg_time(clip.source_out)}",
            "asetpts=PTS-STARTPTS",
            f"aresample={max(1, plan.audio_sample_rate)}",
            f"aloop=loop=-1:size={loop_samples}",
            f"atrim=start={fmt_ffmpeg_time(local_offset)}:duration={fmt_ffmpeg_time(piece_duration)}",
            "asetpts=PTS-STARTPTS",
        ]
    else:
        filters = [
            f"atrim=start={fmt_ffmpeg_time(clip.source_in + local_offset)}:"
            f"duration={fmt_ffmpeg_time(piece_duration)}",
            "asetpts=PTS-STARTPTS",
        ]
    if abs(piece.gain_db) > 1e-9:
        filters.append(f"volume={piece.gain_db:.2f}dB")
    fade_in = piece.fade_in
    fade_out = piece.fade_out
    if fade_in > 0:
        filters.append(f"afade=t=in:st=0:d={fmt_ffmpeg_time(min(fade_in, piece_duration))}")
    if fade_out > 0:
        fade_start = max(0.0, piece_duration - fade_out)
        filters.append(
            f"afade=t=out:st={fmt_ffmpeg_time(fade_start)}:d="
            f"{fmt_ffmpeg_time(min(fade_out, piece_duration))}"
        )
    filters.extend(
        [
            f"adelay={max(0, round(piece.output_start * 1000))}:all=1",
            f"apad=whole_dur={output_duration}",
            f"atrim=duration={output_duration}",
        ]
    )
    return filters


_NVENC_PRESET_MAP: dict[str, str] = {
    "ultrafast": "p1",
    "superfast": "p2",
    "veryfast": "p3",
    "faster": "p3",
    "fast": "p4",
    # matches the Balanced speed the app offers for NVENC
    "medium": "p5",
    "slow": "p6",
    "slower": "p7",
    "veryslow": "p7",
}


def nvenc_preset(preset: str) -> str:
    return (
        preset
        if preset in {"p1", "p2", "p3", "p4", "p5", "p6", "p7"}
        else _NVENC_PRESET_MAP.get(preset, "p5")
    )


def _tmix_time(seconds: Fraction) -> str:
    # halfway between source frames, so millisecond rounding cannot move a frame
    return f"{max(0.0, float(seconds)):.6f}"


def can_hardware_decode_blend(plan: EncodePlan, blend: TmixBlend | None) -> bool:
    """Support for an NV12 download; GPU availability is checked separately."""
    info = plan.source_info
    return bool(
        blend is not None
        and (blend.weighted or len(blend.pieces) == 1)
        and len(plan.effective_segments) == 1
        and info is not None
        and info.video_codec in BLEND_DECODE_CODECS
        and info.pixel_format == "yuv420p"
        and not info.is_hdr
        and info.display_rotation == 0
        and not build_plan_video_filters(replace(plan, apply_fps_filter=False))
    )


# the CUDA blend reads four pixels of a row at a time and keeps at most this many pictures
CUDA_BLEND_TAPS = 32


def can_blend_on_cuda(
    plan: EncodePlan, blend: TmixBlend | None, hardware_decode: HardwareDecode | None
) -> bool:
    """Whether an Equal blend can stay on the GPU from NVIDIA's decoder to its encoder.

    The FFmpeg must also have the `equal_cuda` filter, which the runner asks it for.
    """
    info = plan.source_info
    piece = blend.pieces[0] if blend is not None and len(blend.pieces) == 1 else None
    return bool(
        blend is not None
        and piece is not None
        and not blend.weighted
        and hardware_decode is not None
        and hardware_decode.backend == "cuda"
        and plan.video_encoder in NVENC_ENCODERS
        and not plan.ten_bit
        and can_hardware_decode_blend(plan, blend)
        # a placed timeline pads with black, which needs drawing the GPU route doesn't do
        and plan.effective_segments[0].timeline_start is None
        and 1 <= len(piece.weights) <= CUDA_BLEND_TAPS
        and info is not None
        and info.width % 4 == 0
        and info.height % 2 == 0
    )


def _tmix_graph(
    blend: TmixBlend,
    video_filters: list[str],
    *,
    download: bool = False,
    positioned: bool = False,
    cuda: bool = False,
    held: list[str] | None = None,
) -> list[str]:
    """Blend the selected source pictures, then join segments on the output clock.

    With `cuda` the pictures stay on the GPU: `equal_cuda` gives tmix's window and each
    rounding the CPU graph uses, half up for equal weights and FFmpeg's float sum otherwise.
    `held` comes first on the source, from `held_start_filters`.
    """
    held = held or []
    if blend.weighted:
        return _weighted_mix_graph(blend, video_filters, download=download, held=held)
    rate = blend.rate
    parts: list[str] = []
    labels: list[str] = []
    for index, piece in enumerate(blend.pieces):
        count = len(piece.weights)
        weights = " ".join(format(float(weight), ".9g") for weight in piece.weights)
        # FFmpeg parses weights as float32; nearly equal text can select its uniform fast mode
        parsed_weights = {pack("f", float(weight)) for weight in weights.split()}
        # uniform tmix rounds halves up, while mix rounds to even; odd unit sums have no ties
        same_rounding = len(parsed_weights) > 1 or (
            count % 2 == 1 and parsed_weights == {pack("f", 1.0)}
        )
        clock = [f"settb={rate.denominator}/{rate.numerator}", "setpts=N"]
        chain = [
            *held,
            *(["hwdownload", "format=nv12"] if download else []),
            f"trim=start={_tmix_time(piece.start)}:end={_tmix_time(piece.end)}",
            "setpts=PTS-STARTPTS",
        ]
        source = "[0:v]"
        kept = f"between(n,{piece.first},{piece.last})*not(mod(n-{piece.first},{piece.step}))"
        if cuda:
            uniform = len(parsed_weights) == 1
            options = ":uniform=1" if uniform else ""
            if count > 1 and piece.step > 1:
                options += f":enable='{kept}'"
            if count > 1:
                taps = " ".join(["1"] * count) if uniform else weights
                chain.append(f"equal_cuda=frames={count}:weights='{taps}'{options}")
            chain.append("select='" + kept.replace(",", "\\,") + "'")
        elif count > 1 and piece.step > 1 and same_rounding:
            samples = [f"blend{index}_sample{offset}" for offset in range(count)]
            selected = [f"blend{index}_selected{offset}" for offset in range(count)]
            # tmix fills its initial window with the first picture, including partial windows
            chain += [f"tpad=start={count - 1}:start_mode=clone", f"split={count}"]
            parts.append(source + ",".join(chain) + "".join(f"[{label}]" for label in samples))
            for offset, (sample, output) in enumerate(zip(samples, selected, strict=True)):
                first, last = piece.first + offset, piece.last + offset
                selection = (
                    f"select='between(n\\,{first}\\,{last})*not(mod(n-{first}\\,{piece.step}))'"
                )
                parts.append(f"[{sample}]{','.join([selection, *clock])}[{output}]")
            source = "".join(f"[{label}]" for label in selected)
            chain = [f"mix=inputs={count}:weights='{weights}':duration=shortest"]
        else:
            options = ""
            if count > 1 and piece.step > 1 and len(parsed_weights) == 1:
                # an even equal window keeps tmix for its half-up rounding, but mixes only the
                # pictures kept: unit weights sum exactly in float, and the tiny upward bias of
                # the scale lands every half on the same side tmix rounds it to, up to 256 taps
                weights = " ".join(["1"] * count)
                options = f":scale={(1.0 + 1e-6) / count:.12g}:enable='{kept}'"
            chain += [
                f"tmix=frames={count}:weights='{weights}'{options}",
                "select='" + kept.replace(",", "\\,") + "'",
            ]
        if cuda and (piece.lead or piece.trail):
            # tpad takes no GPU pictures; loop repeats the first and last kept ones the same way.
            # FFmpeg 7.1's loop counts `start` from one, so the last of n pictures is n
            kept_count = (piece.last - piece.first) // piece.step + 1
            if piece.lead:
                chain.append(f"loop=loop={piece.lead}:size=1:start=0")
            if piece.trail:
                chain.append(f"loop=loop={piece.trail}:size=1:start={kept_count + piece.lead}")
        elif piece.lead or piece.trail:
            chain.append(
                f"tpad=start_mode=clone:start={piece.lead}:stop_mode=clone:stop={piece.trail}"
            )
        # number the kept pictures on the output grid; fps then gives each its length
        if positioned:
            frames = (piece.last - piece.first) // piece.step + 1 + piece.lead + piece.trail
            chain += [
                *clock,
                "tpad=stop_mode=clone:stop=1",
                f"fps={rate.numerator}/{rate.denominator}:eof_action=pass",
                f"trim=end_frame={frames}",
            ]
        else:
            chain += [*clock, f"fps={rate.numerator}/{rate.denominator}"]
        parts.append(f"{source}{','.join(chain)}[blend{index}]")
        labels.append(f"[blend{index}]")
    joined = labels[0]
    if len(labels) > 1:
        parts.append("".join(labels) + f"concat=n={len(labels)}:v=1:a=0[blended]")
        joined = "[blended]"
    filters = join_video_filters(video_filters) if video_filters else "null"
    parts.append(f"{joined}{filters}[vout]")
    return parts


def _weighted_mix_graph(
    blend: TmixBlend, video_filters: list[str], *, download: bool, held: list[str]
) -> list[str]:
    """A weighted blend in the source's YUV planes, or in RGB, where `video_filters` already end
    in the conversion back to YUV."""
    clock = [f"settb={blend.rate.denominator}/{blend.rate.numerator}", "setpts=N"]
    branches = sum(sum(weight > 0 for weight in piece.weights) for piece in blend.pieces)
    first = blend.pieces[0]
    # every piece shares one trim, from the first source frame its numbering counts
    chain = [*held, f"trim=start={_tmix_time(first.start)}:end={_tmix_time(first.end)}"]
    if download:
        chain += ["hwdownload", "format=nv12"]
    if not blend.rgb_matrix:
        chain.append("format=yuv420p")
    elif blend.rgb_matrix == "rgb":
        chain.append("format=gbrp")
    else:
        # software decoding gives planar YUV, so a downloaded picture is made planar first
        range_name = "pc" if blend.color_range == "pc" else "tv"
        chain += [
            *(["format=yuv420p"] if download else []),
            # the same pixels as the frame-by-frame path's PyAV conversion, checked to the bit
            f"scale=in_color_matrix={blend.rgb_matrix}:in_range={range_name}:out_range=pc"
            ":flags=bilinear",
            "format=gbrp",
        ]
    decode, encode = (
        _linear_light_luts(blend.linear_transfer) if blend.linear_transfer else ("", "")
    )
    if decode:
        chain += ["format=gbrp16le", decode]
    chain.append(f"split={branches}")
    parts = ["[0:v]" + ",".join(chain) + "".join(f"[weighted{n}]" for n in range(branches))]
    branch = 0
    outputs = []
    for index, piece in enumerate(blend.pieces):
        inputs = []
        weights = []
        for offset, weight in enumerate(piece.weights):
            if not weight:
                continue
            first = piece.first - len(piece.weights) + 1 + offset
            last = piece.last - len(piece.weights) + 1 + offset
            label = f"weighted{index}_{offset}"
            select = f"select='between(n\\,{first}\\,{last})*not(mod(n-{first}\\,{piece.step}))'"
            parts.append(f"[weighted{branch}]{','.join([select, *clock])}[{label}]")
            inputs.append(f"[{label}]")
            weights.append(str(int(weight)))
            branch += 1
        chain = []
        if len(inputs) > 1:
            chain.append(
                f"mix=inputs={len(inputs)}:weights='{' '.join(weights)}':duration=shortest"
            )
        chain += [*clock, f"fps={blend.rate.numerator}/{blend.rate.denominator}:eof_action=pass"]
        label = f"weighted_result{index}"
        parts.append("".join(inputs) + ",".join(chain) + f"[{label}]")
        outputs.append(f"[{label}]")
    chain = []
    if len(outputs) > 1:
        chain.append(f"concat=n={len(outputs)}:v=1:a=0")
    # setpts clears frame duration; restore it after joining so MP4 keeps the last picture
    chain += [*clock, f"fps={blend.rate.numerator}/{blend.rate.denominator}:eof_action=pass"]
    if encode:
        chain += [encode, "format=gbrp"]
    if blend.rgb_matrix:
        chain += video_filters
    else:
        chain += [
            "setsar=1/1",
            *video_filters,
            "format=yuv420p",
            "setparams=colorspace=bt709:color_trc=bt709:color_primaries=bt709:"
            + ("range=full" if blend.color_range == "pc" else "range=limited"),
        ]
    parts.append("".join(outputs) + ",".join(chain) + "[vout]")
    return parts


def _linear_light_luts(transfer: str) -> tuple[str, str]:
    """16-bit tables that undo and restore the transfer, as the frame-by-frame path does in floats.

    swscale widens 8 bits to 16 with a dither of up to about 33 steps either way, and narrows by
    cutting after a dither below 192, so the tables read the 8-bit value back by rounding and
    write whole 8-bit values times 256: both come out exact (checked on FFmpeg 7.1.1).
    """
    x, y = "(round(val/256)/255)", "(val/maxval)"
    if transfer == "iec61966-2-1":
        decode = f"if(lte({x},0.04045),{x}/12.92,pow(({x}+0.055)/1.055,2.4))"
        encode = f"if(lte({y},0.0031308),{y}*12.92,1.055*pow({y},1/2.4)-0.055)"
    elif transfer == "linear":
        decode, encode = x, y
    else:
        decode = f"if(lt({x},0.081),{x}/4.5,pow(({x}+0.099)/1.099,1/0.45))"
        encode = f"if(lt({y},0.018),{y}*4.5,1.099*pow({y},0.45)-0.099)"

    def lut(formula: str) -> str:
        return "lutrgb=" + ":".join(f"{plane}='{formula}'" for plane in "rgb")

    return lut(f"round(maxval*{decode})"), lut(f"256*round(255*clip({encode},0,1))")


def _motionade_export_filters(plan: EncodePlan, video_filters: list[str]) -> list[str]:
    """Motionade's frames to the export: they are full-range BT.709 YUV, which NUT doesn't tag,
    and go back to the recording's own range, as every export keeps it."""
    info = plan.source_info
    ratio = info.sample_aspect_ratio if info else "1:1"
    sar = (
        Fraction(ratio.replace(":", "/"))
        if ratio not in {"N/A", "0:1", "", "unknown"}
        else Fraction(1)
    )
    if not Fraction(1, 1_000_000) <= sar <= 1_000_000:
        raise ValueError("Motionade needs a supported positive sample aspect ratio")
    if info and info.display_rotation in {90, 270}:
        sar = 1 / sar
    filters = [
        "setparams=range=full:colorspace=bt709:color_trc=bt709:color_primaries=bt709",
        f"setsar={sar.numerator}/{sar.denominator}:max=1000000",
        *video_filters,
    ]
    full = info is not None and (info.color_range == "pc" or info.pixel_format.startswith("yuvj"))
    if not full:
        filters += ["scale=out_range=tv", "setparams=range=limited"]
    return filters


def _motionade_picture_filters(plan: EncodePlan) -> str:
    return join_video_filters(
        _motionade_export_filters(
            plan, build_plan_video_filters(replace(plan, apply_fps_filter=False))
        )
    )


def _motionade_frames_input(plan: EncodePlan, ffmpeg: str, rate: Fraction) -> list[str]:
    """An FFmpeg reading Motionade's raw frames from its input."""
    return [ffmpeg, "-hide_banner", "-loglevel", "error", *_motionade_raw_input(plan, rate)]


def _motionade_raw_input(plan: EncodePlan, rate: Fraction) -> list[str]:
    info = plan.source_info
    if info is None:
        raise ValueError("Motionade needs the recording's details")
    return [
        "-f",
        "rawvideo",
        "-pix_fmt",
        "yuv420p",
        "-s",
        f"{info.width}x{info.height}",
        "-framerate",
        f"{rate.numerator}/{rate.denominator}",
        "-color_range",
        "pc",
        "-chroma_sample_location",
        "left",
        "-i",
        "pipe:0",
    ]


def motionade_still_command(
    plan: EncodePlan, ffmpeg: str, rate: Fraction, output: Path
) -> list[str]:
    """An FFmpeg that turns one of Motionade's frames into the picture a preview shows first."""
    return [
        *_motionade_frames_input(plan, ffmpeg, rate),
        "-an",
        "-vf",
        _motionade_picture_filters(plan),
        "-frames:v",
        "1",
        "-c:v",
        "png",
        "-pix_fmt",
        "rgb24",
        "-compression_level",
        "1",
        "-f",
        "image2",
        "-update",
        "1",
        "-y",
        str(output),
    ]


def motionade_preview_command(
    plan: EncodePlan,
    ffmpeg: str,
    rate: Fraction,
    chunk_frames: int,
    total_frames: int,
    quick: Path,
    frames: Path,
) -> list[str]:
    """An FFmpeg that takes Motionade's frames as they are made and cuts them into chunks of two
    kinds: `quick`, which a player can show right away, and `frames`, the lossless copy an export
    encodes. Both are numbered file patterns, and the chunks end on the same frames."""
    frame_rate = f"{rate.numerator}/{rate.denominator}"
    cuts = ",".join(str(at) for at in range(chunk_frames, total_frames, chunk_frames))
    # the segment muxer needs a list, and a cut past the end never happens
    cuts = cuts or str(total_frames + 1)
    return [
        *_motionade_frames_input(plan, ffmpeg, rate),
        "-filter_complex",
        f"[0:v]split=2[kept][shown];[shown]{_motionade_picture_filters(plan)}[out]",
        "-map",
        "[out]",
        "-an",
        "-r",
        frame_rate,
        "-fps_mode",
        "cfr",
        "-c:v",
        "libx264",
        "-preset",
        MOTIONADE_PREVIEW_PRESET,
        "-crf",
        str(MOTIONADE_PREVIEW_CRF),
        # a chunk can only be shown once the encoder has let go of its last frames
        "-tune",
        "zerolatency",
        "-pix_fmt",
        "yuv420p",
        "-colorspace",
        "bt709",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        # every chunk has to start on a picture that needs no earlier one
        "-force_key_frames",
        f"expr:eq(mod(n,{chunk_frames}),0)",
        "-f",
        "segment",
        "-segment_frames",
        cuts,
        "-segment_format",
        "mp4",
        "-segment_format_options",
        "movflags=+faststart",
        "-reset_timestamps",
        "1",
        "-y",
        str(quick),
        "-map",
        "[kept]",
        "-an",
        "-r",
        frame_rate,
        "-enc_time_base",
        f"{rate.denominator}/{rate.numerator}",
        "-fps_mode",
        "cfr",
        "-c:v",
        "ffv1",
        "-level",
        "3",
        "-pix_fmt",
        "yuv420p",
        # as in the worker's own copy: NUT keeps no range tag
        "-color_range",
        "pc",
        "-f",
        "segment",
        "-segment_frames",
        cuts,
        "-segment_format",
        "nut",
        "-reset_timestamps",
        "1",
        "-y",
        str(frames),
    ]


def _rgb_export_filters(plan: EncodePlan, video_filters: list[str]) -> list[str]:
    """RGB pictures to the export: the source's shape, the export's filters, then BT.709 or 601."""
    info = plan.source_info
    ratio = info.sample_aspect_ratio if info else "1:1"
    sar = (
        Fraction(ratio.replace(":", "/"))
        if ratio not in {"N/A", "0:1", "", "unknown"}
        else Fraction(1)
    )
    if not Fraction(1, 1_000_000) <= sar <= 1_000_000:
        raise ValueError("Frame blending requires a supported positive sample aspect ratio")
    if info and info.display_rotation in {90, 270}:
        sar = 1 / sar
    filters = [f"setsar={sar.numerator}/{sar.denominator}:max=1000000", *video_filters]
    # the tone-map chain already ends in BT.709 SDR; converting that to another matrix
    # or tagging it with the source's HDR colors would misdescribe the picture
    tone_mapped = plan.tone_map_hdr and info is not None
    matrix = (
        "bt709" if tone_mapped or (info is not None and info.color_space == "bt709") else "bt601"
    )
    # a full-range recording stays full range, as in every other export; tone mapping ends in
    # limited BT.709, and an RGB source becomes limited YUV, as an export without blending makes it
    full = bool(
        info is not None
        and not tone_mapped
        and (info.color_range == "pc" or info.pixel_format.startswith("yuvj"))
        and not info.pixel_format.startswith(("rgb", "bgr", "gbr", "argb", "abgr", "0rgb", "0bgr"))
    )
    filters.append(f"scale=out_color_matrix={matrix}:out_range={'pc' if full else 'tv'}")
    if info is not None:
        tags = [
            f"colorspace={'bt709' if matrix == 'bt709' else 'smpte170m'}",
            f"range={'full' if full else 'limited'}",
        ]
        if tone_mapped:
            tags += ["color_trc=bt709", "color_primaries=bt709"]
        else:
            if info.color_transfer not in {"unknown", "unspecified", ""}:
                tags.append(f"color_trc={info.color_transfer}")
            if info.color_primaries not in {"unknown", "unspecified", ""}:
                tags.append(f"color_primaries={info.color_primaries}")
        filters.append("setparams=" + ":".join(tags))
    return filters


# VBR aims at the average bitrate the size budget allows and lets busy scenes borrow from quiet
# ones. The cap stops one scene spiking far past what players and upload sites buffer: 1.5x
# leaves room for motion without the size swings a 2x peak can cause, and a buffer twice the
# cap (three seconds at the average rate) lets the encoder spread those bits out smoothly
VBR_MAXRATE_FACTOR = 1.5
VBR_BUFSIZE_FACTOR = 2.0
_FALLBACK_BITRATE = 2_000_000


def vbr_limits(bitrate: int) -> tuple[int, int]:
    """The peak rate and buffer size for capped VBR at this average bitrate."""
    maxrate = int(bitrate * VBR_MAXRATE_FACTOR)
    return maxrate, int(maxrate * VBR_BUFSIZE_FACTOR)


def _cap_args(plan: EncodePlan) -> list[str]:
    """A quality level's peak: a buffer as large as the cap keeps each second near it, where a
    buffer twice the cap let single seconds reach 1.6 times it (x264, 5 Nov)."""
    if not plan.bitrate_cap:
        return []
    return ["-maxrate", str(plan.bitrate_cap), "-bufsize", str(plan.bitrate_cap)]


def _rate_control_args(plan: EncodePlan) -> list[str]:
    encoder = plan.video_encoder
    rc_method = plan.rate_control_method
    bitrate = plan.video_bitrate if plan.video_bitrate > 0 else _FALLBACK_BITRATE
    maxrate, bufsize = vbr_limits(bitrate)
    if plan.bitrate_cap and encoder not in CAPPABLE_QUALITY_ENCODERS:
        raise ValueError(f"{encoder} can't cap a quality level's bitrate")
    if encoder in VAAPI_ENCODERS:
        preset = native_preset_for_encoder(plan.preset, encoder)
        # FFmpeg clamps this speed/quality choice to the driver's supported range
        args = ["-compression_level", str({"speed": 7, "balanced": 4, "quality": 1}[preset])]
        if rc_method in (RCM_CQ, RCM_CQP):
            return [
                *args,
                "-rc_mode",
                "CQP",
                "-qp",
                str(plan.cq if rc_method == RCM_CQ else plan.qp),
            ]
        if rc_method == RCM_CBR:
            return [
                *args,
                "-rc_mode",
                "CBR",
                "-b:v",
                str(bitrate),
                "-maxrate",
                str(bitrate),
                "-bufsize",
                str(bitrate),
            ]
        if rc_method == RCM_VBR:
            return [
                *args,
                "-rc_mode",
                "VBR",
                "-b:v",
                str(bitrate),
                "-maxrate",
                str(maxrate),
                "-bufsize",
                str(bufsize),
            ]
        raise ValueError("VAAPI encoding requires CQP, CQ, CBR, or VBR rate control")
    if encoder in CPU_ENCODERS:
        args = ["-preset", plan.preset]
        if plan.tune:
            args += ["-tune", plan.tune]
        if rc_method == RCM_CRF:
            return [*args, "-crf", str(plan.crf), *_cap_args(plan)]
        if rc_method == RCM_CBR:
            return [
                *args,
                *("-b:v", str(bitrate), "-minrate", str(bitrate)),
                *("-maxrate", str(bitrate), "-bufsize", str(bitrate)),
            ]
        if rc_method == RCM_VBR:
            # with two passes x264 and x265 spend the average well; without, the cap and
            # buffer keep a single pass from drifting far from it
            return [
                *args,
                *("-b:v", str(bitrate), "-maxrate", str(maxrate), "-bufsize", str(bufsize)),
            ]
        return args
    if encoder in NVENC_ENCODERS:
        args = ["-preset", nvenc_preset(plan.preset)]
        if rc_method == RCM_CQ:
            args += ["-rc", "vbr", "-cq", str(plan.cq)]
            if plan.bitrate_cap:
                return [*args, *_cap_args(plan)]
            if plan.video_bitrate > 0:
                args += ["-b:v", str(plan.video_bitrate), "-maxrate", str(plan.video_bitrate * 2)]
            return args
        if rc_method == RCM_CQP:
            if plan.bitrate_cap:
                # constant QP has no peak; NVENC's quality-targeted VBR keeps the level and the cap
                return [*args, "-rc", "vbr", "-cq", str(plan.qp), *_cap_args(plan)]
            # AV1's constant QP takes its 0 to 255 quantizer
            qp = av1_qindex(plan.qp) if encoder in AV1_ENCODERS else plan.qp
            return [*args, "-rc", "constqp", "-qp", str(qp)]
        if rc_method == RCM_CBR:
            return [*args, "-rc", "cbr", "-b:v", str(bitrate)]
        if rc_method == RCM_VBR:
            return [
                *args,
                *("-rc", "vbr", "-b:v", str(bitrate)),
                *("-maxrate", str(maxrate), "-bufsize", str(bufsize)),
            ]
        return args
    if encoder in AMF_ENCODERS:
        args = ["-usage", "transcoding"]
        if rc_method in (RCM_CQ, RCM_CQP) and encoder in AV1_ENCODERS:
            # AMF's AV1 takes the 0 to 255 quantizer and has no B-frames
            level = str(av1_qindex(plan.cq))
            return [*args, "-rc", "cqp", "-qp_i", level, "-qp_p", level]
        if rc_method in (RCM_CQ, RCM_CQP):
            return [
                *args,
                *("-rc", "cqp", "-qp_i", str(plan.cq)),
                *("-qp_p", str(plan.cq), "-qp_b", str(plan.cq)),
            ]
        if rc_method == RCM_CBR:
            return [*args, "-rc", "cbr", "-b:v", str(bitrate)]
        if rc_method == RCM_VBR:
            # AMF has no plain "vbr"; its peak-constrained mode is the capped VBR used above
            return [
                *args,
                *("-rc", "vbr_peak", "-b:v", str(bitrate)),
                *("-maxrate", str(maxrate), "-bufsize", str(bufsize)),
            ]
        return args
    return []


def vaapi_upload_format(plan: EncodePlan) -> str:
    return "p010" if plan.ten_bit else "nv12"


def keyframe_interval(plan: EncodePlan) -> int:
    """Frames between keyframes at the export's frame rate, or 0 for the encoder's own."""
    if plan.keyframe_seconds <= 0:
        return 0
    fps = plan.target_fps or (plan.source_info.fps if plan.source_info is not None else 0.0)
    if fps <= 0:
        return 0
    return max(1, round(plan.keyframe_seconds * fps))


def _picture_args(plan: EncodePlan) -> list[str]:
    encoder = plan.video_encoder
    if plan.ten_bit and encoder not in HEVC_ENCODERS:
        raise ValueError("10-bit color needs an H.265 encoder")
    args: list[str] = []
    if encoder not in VAAPI_ENCODERS:
        # VAAPI takes its format from the upload, the others from here
        if not plan.ten_bit:
            pixel_format = "yuv420p"
        elif encoder in CPU_ENCODERS:
            pixel_format = "yuv420p10le"
        else:
            pixel_format = "p010le"
        args += ["-pix_fmt", pixel_format]
    if plan.ten_bit and encoder not in CPU_ENCODERS:
        # x265 picks Main 10 from the pixel format; the hardware encoders need telling
        args += ["-profile:v", "main10"]
    interval = keyframe_interval(plan)
    if interval:
        args += ["-g", str(interval)]
    return args


def build_base_cmd(
    ffmpeg: str,
    plan: EncodePlan,
    source: Path,
    *,
    include_audio: bool = True,
    prepared_video: Path | None = None,
    blend: TmixBlend | None = None,
    hardware_decode: HardwareDecode | None = None,
    streamed_video: bool = False,
    streamed_motionade: Fraction | None = None,
    vaapi_device: VaapiEncodeDevice | None = None,
    cuda_blend: bool = False,
) -> list[str]:
    vaapi = plan.video_encoder in VAAPI_ENCODERS
    if vaapi and vaapi_device is None:
        raise ValueError("VAAPI encoding requires a probed render device")
    if streamed_video and (prepared_video is not None or blend is not None):
        raise ValueError("An export can use only one blended video input")
    if streamed_video and (plan.source_info is None or plan.target_fps <= 0):
        raise ValueError("Streamed blending needs source dimensions and a positive output rate")
    if streamed_motionade is not None:
        if prepared_video is not None or blend is not None or streamed_video:
            raise ValueError("An export can use only one blended video input")
        if plan.motionade is None:
            raise ValueError("Streamed Motionade frames need the export's Motionade settings")
        prepared_video = Path("pipe:0")
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "info", "-nostats"]
    if streamed_motionade is None:
        # explicit progress records are flushed independently of console status output; the
        # Motionade worker counts frames itself and keeps FFmpeg's messages for a failure
        cmd += ["-progress", "pipe:2"]
    if vaapi_device is not None and vaapi:
        cmd += vaapi_device.init_args

    segments = plan.effective_segments
    single_segment = len(segments) == 1
    positioned = bool(segments and segments[0].timeline_start is not None)
    # both blending paths put video on the output frame grid from the source clock
    blending = prepared_video is not None or blend is not None or streamed_video
    placement_fps = (
        plan.target_fps
        if blending or plan.apply_fps_filter or plan.source_info is None
        else plan.source_info.fps
    )
    if (
        prepared_video is not None
        or not can_hardware_decode_blend(plan, blend)
        or plan.source_info is None
        or hardware_decode is None
        or hardware_decode.codec != plan.source_info.video_codec
    ):
        hardware_decode = None
    # an Equal blend on CUDA keeps the pictures on the GPU for NVENC; `cuda_blend` says the
    # FFmpeg has the filter
    cuda_blend = cuda_blend and can_blend_on_cuda(plan, blend, hardware_decode)
    trim_start = float(segments[0].start) if single_segment else 0.0
    trim_end = float(segments[0].end) if single_segment else 0.0
    trim_duration = float(segments[0].duration) if single_segment else 0.0

    project_imported_clips = audible_clips(plan)
    imported_clips = project_imported_clips if include_audio and plan.audio_enabled else []
    source_has_audio = plan.source_info is None or plan.source_info.has_audio
    source_pieces = source_audio_output_pieces(segments, plan.source_audio_segments)
    kept_tracks = plan.kept_source_tracks
    # a muted stretch splits a track's pieces apart, so each piece is placed on its own
    muted_stretches = any(track.mute_ranges for track in kept_tracks)
    audio_independent = (
        positioned
        or muted_stretches
        or (
            plan.source_audio_segments is not None
            and audio_independent_from_pieces(source_pieces, segments)
        )
    )
    mix_tracks = plan.mix_audio_tracks and len(kept_tracks) > 1
    loudness = plan.even_out_loudness
    finish = f"{LOUDNESS_TARGET},aresample={max(1, plan.audio_sample_rate)}" if loudness else ""
    source_audio_active = bool(
        include_audio
        and plan.audio_enabled
        and source_has_audio
        and kept_tracks
        and (plan.audio_bitrate > 0 or plan.copy_audio)
        and (plan.source_audio_segments is None or bool(source_pieces))
    )
    source_gain_edits = any(abs(track.gain_db) > 1e-9 for track in kept_tracks)
    audio_filters_required = bool(imported_clips) or bool(
        source_audio_active
        and (
            len(segments) > 1
            or source_gain_edits
            or audio_independent
            or blending
            or mix_tracks
            or loudness
        )
    )
    timeline_audio_edits = bool(
        plan.audio_enabled
        and (
            project_imported_clips
            or (
                source_has_audio
                and (source_gain_edits or mix_tracks or loudness or muted_stretches)
            )
            or (source_audio_active and audio_independent)
        )
    )
    filtered_timeline = len(segments) > 1 or timeline_audio_edits or blending or positioned
    # only a single piece of the source keeps its subtitles in time with the picture, and the
    # analysis pass (include_audio off) writes nothing to carry them into
    subtitle_track = (
        plan.source_info.text_subtitle_track
        if include_audio and single_segment and not positioned and plan.source_info is not None
        else None
    )

    seek = blend.seek if blend is not None else None
    # the sound is read from the start, so its decoding (AAC priming included) is unchanged
    separate_source_audio = seek is not None and source_audio_active
    # where an unfiltered export reads the source from, which its filters count as 0, and how
    # much of that reading comes before the trim
    read_from = 0.0
    skip = 0.0
    if seek is not None:
        # -copyts keeps the clock of a read from the start, which the graph's trims use
        cmd += ["-copyts", "-start_at_zero", "-ss", _tmix_time(seek)]
    elif not filtered_timeline and single_segment and trim_start > 0.001:
        read_from = clean_read_start(source, trim_start)
        if read_from >= trim_start:
            read_from = trim_start
            cmd += ["-ss", fmt_ffmpeg_time(trim_start)]
        else:
            # FFmpeg's jump to the trim would land on a picture flagged as a keyframe that
            # isn't one, so the reading starts at a real keyframe and skips to the trim
            if read_from > 0:
                cmd += ["-ss", f"{read_from:.6f}"]
            skip = trim_start - read_from
    if hardware_decode is not None:
        # retry a decoder failure instead of publishing an export with dropped pictures
        cmd += hardware_decode.input_args
    if seek is not None:
        # a problem decoding from the keyframe is retried from the start of the video
        if hardware_decode is None:
            cmd += ["-xerror"]
        cmd += ["-abort_on", "empty_output_stream"]
    if blend is not None and blend.weighted:
        cmd += ["-filter_complex_threads", str(min(16, os.cpu_count() or 1))]
    if separate_source_audio:
        cmd += ["-an"]
    cmd += ["-i", str(source)]
    if separate_source_audio:
        cmd += ["-vn", "-i", str(source)]
    source_inputs = 2 if separate_source_audio else 1
    imported_inputs: list[tuple[int, AudioTrack, AudioClip]] = []
    for track, clip in imported_clips:
        cmd += ["-i", clip.source]
        imported_inputs.append((len(imported_inputs) + source_inputs, track, clip))

    input_count = source_inputs + len(imported_inputs)
    if streamed_motionade is not None:
        cmd += _motionade_raw_input(plan, streamed_motionade)
        input_count += 1
    elif prepared_video is not None:
        cmd += ["-i", str(prepared_video)]
        input_count += 1
    elif streamed_video:
        cmd += ["-f", "nut", "-i", "pipe:0"]
        input_count += 1

    subtitle_map = ""
    if subtitle_track is not None:
        if filtered_timeline and trim_start > 0.001:
            # the filter graph trims the picture itself, so the subtitles come from a second
            # reading of the source that is seeked and cut to the same piece
            cmd += ["-ss", fmt_ffmpeg_time(trim_start), "-t", fmt_ffmpeg_time(trim_duration)]
            cmd += ["-i", str(source)]
            subtitle_map = f"{input_count}:s:{subtitle_track}?"
        else:
            subtitle_map = f"0:s:{subtitle_track}?"

    if skip > 0:
        # after every input, so it drops the start of each stream written
        cmd += ["-ss", f"{skip:.6f}"]
    if not filtered_timeline and (
        single_segment
        and trim_duration > 0.001
        and (
            trim_start > 0.001
            or (
                plan.source_info is not None
                and trim_end > 0
                and trim_end < float(plan.source_info.duration) - 0.001
            )
        )
    ):
        cmd += ["-t", fmt_ffmpeg_time(trim_duration)]

    filtered_audio = False
    video_filters = build_plan_video_filters(
        replace(plan, apply_fps_filter=False) if blending else plan
    )
    if filtered_timeline:
        graph_parts: list[str] = []
        combined_source_concat = False
        if positioned and not blending:
            graph_parts.extend(placed_source_video_graph(plan, video_filters, placement_fps))
        elif prepared_video is not None and plan.motionade is not None:
            # Motionade's frames are exactly the export's, so no duration cuts them short
            video_chain = join_video_filters(_motionade_export_filters(plan, video_filters))
            graph_parts.append(f"[{len(imported_inputs) + 1}:v]{video_chain}[vout]")
        elif prepared_video is not None or streamed_video:
            video_chain = join_video_filters(_rgb_export_filters(plan, video_filters))
            graph_parts.append(f"[{len(imported_inputs) + 1}:v]{video_chain}[vout]")
            cmd += ["-t", fmt_ffmpeg_time(plan.effective_duration)]
        elif blend is not None:
            if blend.rgb_matrix:
                # the RGB blend ends the way the frame-by-frame path's encode does
                video_filters = _rgb_export_filters(plan, video_filters)
            elif not blend.weighted and plan.source_info is not None and not plan.tone_map_hdr:
                # tmix and mix make new pictures without the source's transfer and primaries
                info = plan.source_info
                tags = [
                    f"{key}={value}"
                    for key, value in (
                        ("color_trc", info.color_transfer),
                        ("color_primaries", info.color_primaries),
                    )
                    if value not in {"unknown", "unspecified", "reserved", ""}
                ]
                if tags:
                    video_filters = [*video_filters, "setparams=" + ":".join(tags)]
            graph_parts.extend(
                _tmix_graph(
                    blend,
                    video_filters,
                    download=hardware_decode is not None and not cuda_blend,
                    positioned=positioned,
                    cuda=cuda_blend,
                    # a seeked read starts on a clean keyframe, past any pictures to hold
                    held=held_start_filters(plan) if seek is None else [],
                )
            )
            if blend.weighted and not positioned:
                # allow the last held picture its full tick instead of clipping it at audio EOF
                frames = sum(
                    (piece.last - piece.first) // piece.step + 1 + piece.lead + piece.trail
                    for piece in blend.pieces
                )
                cmd += ["-t", fmt_ffmpeg_time(float(frames / blend.rate))]
                cmd += ["-fps_mode", "passthrough"]
            else:
                cmd += ["-t", fmt_ffmpeg_time(plan.effective_duration)]
        else:
            video_inputs: list[str] = []
            combined_source_concat = bool(
                source_audio_active
                and len(segments) > 1
                and not imported_inputs
                and not source_gain_edits
                and not audio_independent
                and not mix_tracks
                and not loudness
            )
            source_audio_inputs: list[str] = []
            held = "".join(f"{step}," for step in held_start_filters(plan))
            for index, segment in enumerate(segments):
                start = fmt_ffmpeg_time(segment.start)
                end = fmt_ffmpeg_time(segment.end)
                graph_parts.append(
                    f"[0:v]{held}trim=start={start}:end={end},setpts=PTS-STARTPTS[v{index}]"
                )
                video_inputs.append(f"[v{index}]")
                if combined_source_concat:
                    _segment_atrim(
                        graph_parts,
                        segment,
                        f"a{index}",
                        stream=_source_audio(kept_tracks[0].index),
                    )
                    source_audio_inputs.append(f"[a{index}]")

            if not video_inputs:
                graph_parts.append(f"[0:v]{held}setpts=PTS-STARTPTS[v0]")
                video_inputs.append("[v0]")

            if len(segments) > 1:
                video_concat_output = "vcat" if video_filters else "vout"
                if combined_source_concat:
                    concat_inputs = "".join(
                        video_inputs[index] + source_audio_inputs[index]
                        for index in range(len(video_inputs))
                    )
                    graph_parts.append(
                        concat_inputs
                        + f"concat=n={len(segments)}:v=1:a=1[{video_concat_output}][aout]"
                    )
                    filtered_audio = True
                else:
                    graph_parts.append(
                        "".join(video_inputs)
                        + f"concat=n={len(segments)}:v=1:a=0[{video_concat_output}]"
                    )
                if video_filters:
                    graph_parts.append(
                        f"[{video_concat_output}]{join_video_filters(video_filters)}[vout]"
                    )
            else:
                source_label = "v0"
                if video_filters:
                    graph_parts.append(f"[{source_label}]{join_video_filters(video_filters)}[vout]")
                else:
                    graph_parts.append(f"[{source_label}]null[vout]")

        # a separate reading of the sound gets a graph of its own: FFmpeg feeds a shared graph
        # from one reading at a time, and pausing the picture's cost more than the seek saved
        audio_parts = [] if separate_source_audio else graph_parts
        mix_inputs: list[str] = []
        # the other source tracks, each its own output track after the first
        extra_audio_labels: list[str] = []
        output_duration = fmt_ffmpeg_time(plan.effective_duration)
        if combined_source_concat:
            # the first track rides along with the video concat; the others get the same cuts
            for position, track in enumerate(kept_tracks[1:], start=1):
                cut_inputs: list[str] = []
                for index, segment in enumerate(segments):
                    label = f"t{position}a{index}"
                    _segment_atrim(audio_parts, segment, label, stream=_source_audio(track.index))
                    cut_inputs.append(f"[{label}]")
                audio_parts.append(
                    "".join(cut_inputs) + f"concat=n={len(cut_inputs)}:v=0:a=1[aout{position}]"
                )
                extra_audio_labels.append(f"[aout{position}]")
        elif source_audio_active and audio_filters_required:
            for position, track in enumerate(kept_tracks):
                track_inputs = _source_audio_chain(
                    audio_parts,
                    plan,
                    segments,
                    source_pieces,
                    track=track,
                    position=position,
                    audio_independent=audio_independent,
                    blending=blending,
                    output_duration=output_duration,
                )
                if position == 0 or mix_tracks:
                    mix_inputs.extend(track_inputs)
                else:
                    _mix_to(audio_parts, track_inputs, f"aout{position}", finish)
                    extra_audio_labels.append(f"[aout{position}]")

        # added audio is mixed into the first track only
        for input_index, track, clip in imported_inputs:
            for piece in clip_pieces(
                track, clip, audible_placements(track, clip, segments, positioned)
            ):
                mix_label = f"mix{len(mix_inputs)}"
                clip_filters = _imported_clip_filters(plan, clip, piece, output_duration)
                audio_parts.append(f"[{input_index}:a:0]{','.join(clip_filters)}[{mix_label}]")
                mix_inputs.append(f"[{mix_label}]")

        if mix_inputs:
            _mix_to(audio_parts, mix_inputs, "aout", finish)
            filtered_audio = True

        if positioned:
            if blend is not None:
                graph_parts = _place_video(graph_parts, segments, placement_fps)
            frames = math.ceil(plan.effective_duration * placement_fps - 1e-8)
            # keep every owned picture when FFmpeg rounds the output time limit to a frame
            cmd += ["-t", f"{frames / placement_fps:.9f}", "-r", f"{placement_fps:.9f}"]
        if vaapi:
            # upload only after all software filters, including the blend's final color tags
            graph_parts = [part.replace("[vout]", "[vsoftware]") for part in graph_parts]
            graph_parts.append(f"[vsoftware]format={vaapi_upload_format(plan)},hwupload[vout]")
        cmd += ["-filter_complex", ";".join(graph_parts)]
        if separate_source_audio and audio_parts:
            # the source's sound comes from its second, unseeked reading
            cmd += ["-filter_complex", ";".join(audio_parts).replace("[0:a:", "[1:a:")]
        cmd += ["-map", "[vout]"]
        if filtered_audio:
            cmd += ["-map", "[aout]"]
            for label in extra_audio_labels:
                cmd += ["-map", label]
        if subtitle_map and prepared_video is None and blend is None:
            # subtitles read from the start of the source would run on past the trimmed
            # picture; the blending paths already end the output at the piece's length
            cmd += ["-t", fmt_ffmpeg_time(trim_duration)]
    else:
        video_filters = [*held_start_filters(plan, read_from), *video_filters]
        # explicit maps, so FFmpeg's own stream choice can't swap tracks or pick subtitles
        cmd += ["-map", "0:v:0"]
        if source_audio_active:
            for track in kept_tracks:
                cmd += ["-map", f"{_source_audio(track.index)}?"]
        if vaapi:
            video_filters += [f"format={vaapi_upload_format(plan)}", "hwupload"]
        if video_filters:
            cmd += ["-vf", join_video_filters(video_filters)]
    if subtitle_map:
        # every encode is written as MP4 (the runner's result.mp4), and mov_text is the
        # only subtitle format MP4 holds as text
        cmd += ["-map", subtitle_map, "-c:s", "mov_text"]

    picture = _picture_args(plan)
    if cuda_blend:
        # NVENC reads the CUDA pictures as they are
        picture[picture.index("-pix_fmt") + 1] = "cuda"
    cmd += ["-c:v", plan.video_encoder, *_rate_control_args(plan), *picture]
    if plan.tone_map_hdr:
        # the tone-mapped picture is BT.709 SDR, so say so instead of keeping the HDR tags
        cmd += ["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709"]
        cmd += ["-color_range", "tv"]

    if not include_audio or not plan.audio_enabled:
        cmd += ["-an"]
    elif filtered_audio:
        audio_bitrate = plan.audio_bitrate if plan.audio_bitrate > 0 else 128_000
        cmd += ["-c:a", "aac", "-b:a", str(audio_bitrate)]
        cmd += ["-ac", str(plan.audio_channels)]
        cmd += ["-ar", str(plan.audio_sample_rate)]
    elif not source_audio_active:
        cmd += ["-an"]
    elif plan.copy_audio:
        cmd += ["-c:a", "copy"]
    elif plan.audio_bitrate > 0:
        cmd += ["-c:a", "aac", "-b:a", str(plan.audio_bitrate)]
        cmd += ["-ac", str(plan.audio_channels)]
        cmd += ["-ar", str(plan.audio_sample_rate)]
    else:
        cmd += ["-an"]

    if plan.motionade is not None and plan.motionade_settings_in_file:
        cmd += ["-metadata", f"comment={export_comment(plan.motionade)}"]
    cmd += ["-movflags", "+faststart"]
    return cmd
