"""A video cut without starting on a keyframe exports with its first clean picture shown in place
of the pictures before it, which lean on pictures that were cut away. A trimmed export reads from
a real keyframe even when the file flags every picture as one."""

from __future__ import annotations

import os
import subprocess
from fractions import Fraction
from pathlib import Path

import av
import numpy as np
import pytest

from tuck.encoding.command import build_base_cmd, held_start_filters
from tuck.encoding.gif import build_gif_command
from tuck.engine import FFmpegEngine
from tuck.media_tools import find_ffmpeg
from tuck.models import RCM_CRF, EncodePlan, PlanRequest, Profile, Segment, VideoInfo
from tuck.models.gif import GifSettings
from tuck.motionade.job import _decode_filters
from tuck.planner import plan as make_plan
from tuck.probe import clean_read_start, clean_start, probe

_NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
_RATE = 30
# keyframes every second, so a copy from 1.4 s reaches its first keyframe 0.6 s in
_CUT_AT = 1.4
_CLEAN = 0.6
_HOLD = ["trim=start=0.583333", "fps=30/1:start_time=0"]


def _ffmpeg(ffmpeg: str, args: list[str]) -> bool:
    result = subprocess.run(
        [ffmpeg, "-y", "-v", "error", *args],
        capture_output=True,
        timeout=60,
        creationflags=_NO_WINDOW,
    )
    return result.returncode == 0


def _recording_and_cut(tmp_path: Path, encoder: str) -> tuple[Path, Path]:
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        pytest.skip("FFmpeg is unavailable")
    recording = tmp_path / f"{encoder}.mp4"
    if encoder == "libx265":
        keyframes = ["-x265-params", "keyint=30:min-keyint=30:scenecut=0:bframes=2:log-level=error"]
        keyframes += ["-tag:v", "hvc1"]
    else:
        keyframes = ["-g", "30", "-keyint_min", "30", "-sc_threshold", "0", "-bf", "2"]
    made = _ffmpeg(
        ffmpeg,
        [
            *("-f", "lavfi", "-i", f"testsrc2=size=320x240:rate={_RATE}:duration=3"),
            *("-f", "lavfi", "-i", "sine=sample_rate=48000:duration=3"),
            *("-c:v", encoder, "-preset", "ultrafast", *keyframes, "-pix_fmt", "yuv420p"),
            *("-c:a", "aac", "-shortest", str(recording)),
        ],
    )
    if not made:
        pytest.skip(f"FFmpeg cannot encode with {encoder}")
    cut = tmp_path / f"{encoder}_cut.mp4"
    # copied from a picture between keyframes, as some clip tools do
    copied = ["-i", str(recording), "-ss", str(_CUT_AT), "-c", "copy", "-copyinkf", str(cut)]
    if not _ffmpeg(ffmpeg, copied):
        pytest.skip("FFmpeg cannot copy the cut clip")
    return recording, cut


def _without_keyframe_table(source: Path) -> Path:
    """A copy without the video's `stss`, which MP4 readers take as every picture a keyframe."""
    data = bytearray(source.read_bytes())
    offset = 0
    while offset + 8 <= len(data):
        size = int.from_bytes(data[offset : offset + 4], "big")
        if size < 8:
            break
        if data[offset + 4 : offset + 8] == b"moov":
            at = data.find(b"stss", offset, offset + size)
            assert at > 0, "the video has no keyframe table to take out"
            data[at : at + 4] = b"free"
            copy = source.with_name(f"{source.stem}_all_keyframes.mp4")
            copy.write_bytes(bytes(data))
            return copy
        offset += size
    raise AssertionError("no moov box")


def _pictures(path: Path) -> tuple[float, list[np.ndarray]]:
    """When the video starts and its pictures in gray."""
    with av.open(str(path)) as container:
        stream = container.streams.video[0]
        assert stream.start_time is not None and stream.time_base is not None
        start = float(stream.start_time * stream.time_base)
        pictures = [
            frame.to_ndarray(format="gray").astype(np.int16) for frame in container.decode(stream)
        ]
    return start, pictures


def _plan(clean: float, segments: list[Segment], **changes: object) -> EncodePlan:
    info = VideoInfo(
        path="clip.mp4", duration=3.0, width=320, height=240, fps=_RATE, video_codec="hevc"
    )
    plan = EncodePlan(
        source="clip.mp4",
        output="out.mp4",
        source_info=info,
        target_width=320,
        target_height=240,
        target_fps=_RATE,
        clean_start=clean,
        segments=segments,
    )
    for name, value in changes.items():
        setattr(plan, name, value)
    return plan


def test_clean_start_is_the_first_keyframe_of_a_clip_cut_between_keyframes(tmp_path):
    recording, cut = _recording_and_cut(tmp_path, "libx264")
    assert clean_start(cut) == pytest.approx(_CLEAN, abs=0.05)
    assert clean_start(recording) == 0.0
    # a cut that keeps the keyframe before it and hides the pictures up to the cut
    hidden = tmp_path / "edit_list.mp4"
    ffmpeg = find_ffmpeg()
    assert ffmpeg
    assert _ffmpeg(ffmpeg, ["-ss", str(_CUT_AT), "-i", str(recording), "-c", "copy", str(hidden)])
    assert clean_start(hidden) == 0.0
    assert clean_start(tmp_path / "missing.mp4") == 0.0


def test_the_hold_counts_from_where_the_input_is_read():
    plan = _plan(_CLEAN, [Segment(0, 3.0)])
    assert held_start_filters(plan) == _HOLD
    assert held_start_filters(plan, read_from=0.2) == ["trim=start=0.383333", _HOLD[1]]
    # read from the keyframe on, every picture can be decoded
    assert held_start_filters(plan, read_from=_CLEAN) == []
    assert held_start_filters(_plan(0.0, [Segment(0, 3.0)])) == []


def test_each_way_an_export_reads_the_source_holds_the_first_clean_picture():
    whole = build_base_cmd("ffmpeg", _plan(_CLEAN, [Segment(0, 3.0)]), Path("clip.mp4"))
    assert whole[whole.index("-vf") + 1].startswith(",".join(_HOLD))

    trimmed = build_base_cmd("ffmpeg", _plan(_CLEAN, [Segment(0.2, 3.0)]), Path("clip.mp4"))
    assert trimmed[trimmed.index("-ss") + 1] == "0.200"
    assert trimmed[trimmed.index("-vf") + 1].startswith("trim=start=0.383333,fps=30/1")

    past = build_base_cmd("ffmpeg", _plan(_CLEAN, [Segment(1.0, 3.0)]), Path("clip.mp4"))
    assert "trim=start" not in " ".join(past)

    cut = build_base_cmd(
        "ffmpeg", _plan(_CLEAN, [Segment(0, 1.0), Segment(1.5, 3.0)]), Path("clip.mp4")
    )
    graph = cut[cut.index("-filter_complex") + 1]
    assert graph.count(f"[0:v]{','.join(_HOLD)},trim=start=") == 2

    placed = _plan(_CLEAN, [Segment(0, 1.0, timeline_start=0.5)])
    graph = build_base_cmd("ffmpeg", placed, Path("clip.mp4"))
    assert f"[0:v]{','.join(_HOLD)},trim=start=0.000000000" in " ".join(graph)


def test_a_gif_holds_the_first_clean_picture_in_segments_read_before_it():
    plan = _plan(_CLEAN, [Segment(0.2, 1.0), Segment(1.5, 3.0)], gif=GifSettings(width=320, fps=15))
    assert plan.gif is not None
    cmd = build_gif_command("ffmpeg", plan, plan.gif, Path("out.gif"), width=320, fps=15)
    graph = cmd[cmd.index("-filter_complex") + 1]
    assert "[0:v]trim=start=0.383333,fps=30/1:start_time=0,setpts=PTS-STARTPTS[seg0]" in graph
    assert "[1:v]setpts=PTS-STARTPTS[seg1]" in graph


def test_motionade_counts_source_pictures_from_the_first_one_decoded():
    info = VideoInfo(
        path="clip.mp4",
        duration=3.0,
        width=320,
        height=240,
        fps=_RATE,
        video_codec="hevc",
        pixel_format="yuv420p",
        color_space="bt709",
        color_range="tv",
    )
    rate = Fraction(_RATE)
    held = _decode_filters(info, rate, 0, 72, 0, leading=18, origin=18)
    assert held.startswith("trim=start=0.583333,tpad=start=18:start_mode=clone,")
    assert not _decode_filters(info, rate, 0, 90, 0).startswith("trim=start")


@pytest.mark.parametrize("encoder", ["libx265", "libx264"])
@pytest.mark.parametrize("segments", [None, [Segment(0, 0.9), Segment(1.0, 1.5)]])
def test_an_export_of_a_cut_clip_starts_with_its_first_clean_picture(tmp_path, encoder, segments):
    # FFmpeg 7.1's HEVC decoder shows the pictures before the keyframe built on gray, and its
    # H.264 decoder leaves them out, so the picture started late or out of step with the sound
    _, cut = _recording_and_cut(tmp_path, encoder)
    info = probe(cut)
    # a quality level, since one-pass x264 at this small clip's bitrate can start on a flat
    # picture of its own
    profile = Profile(name="Cut", preset="ultrafast", rate_control_method=RCM_CRF, crf=18)
    plan = make_plan(
        cut,
        profile,
        output=tmp_path / "out.mp4",
        request=PlanRequest(segments=segments) if segments else None,
        source_info=info,
    )
    assert plan.clean_start == pytest.approx(_CLEAN, abs=0.05)

    start, pictures = _pictures(FFmpegEngine().encode(plan))
    assert start == pytest.approx(0, abs=0.02)
    assert len(pictures) == pytest.approx(plan.effective_duration * _RATE, abs=2)
    first = pictures[0]
    assert first.std() > 20, "the first picture is flat gray"
    # it is the keyframe's picture, held until the video moves on
    keyframe = round(plan.clean_start * _RATE)
    assert np.abs(first - pictures[keyframe]).mean() < 3
    assert np.abs(first - pictures[keyframe + 2]).mean() > 3


def test_clean_start_goes_by_picture_type_when_every_picture_is_flagged(tmp_path):
    # FFmpeg reads H.264 keyframes from the pictures themselves, but without the table it
    # flags every HEVC picture; the real keyframe is the open GOP's CRA, shown just before 0.6 s
    _, cut = _recording_and_cut(tmp_path, "libx265")
    assert 0.45 < clean_start(_without_keyframe_table(cut)) < 0.65


@pytest.mark.parametrize("encoder", ["libx265", "libx264"])
def test_a_trim_is_read_from_the_real_keyframe_before_it(tmp_path, encoder):
    recording, _ = _recording_and_cut(tmp_path, encoder)
    flagged = _without_keyframe_table(recording)
    # FFmpeg's own jump lands on a real keyframe when only those are flagged
    assert clean_read_start(recording, _CUT_AT) == _CUT_AT
    # the keyframe at 1 s, by its decode time, since the B-frames shown before it decode after it
    assert 0.85 <= clean_read_start(flagged, _CUT_AT) <= 1.0
    # in the first second the only real keyframe is the first picture
    assert clean_read_start(flagged, 0.4) == 0.0
    # the keyframe at 1 s is decoded before 0.97 s but shown after it, so it can't give the
    # pictures shown in between
    assert clean_read_start(flagged, 0.97) == 0.0
    assert clean_read_start(tmp_path / "missing.mp4", _CUT_AT) == _CUT_AT


def test_a_gif_segment_is_read_from_the_real_keyframe_before_it(tmp_path):
    recording, _ = _recording_and_cut(tmp_path, "libx264")
    flagged = _without_keyframe_table(recording)
    plan = _plan(0.0, [Segment(_CUT_AT, 2.4)], source=str(flagged), gif=GifSettings(fps=15))
    assert plan.gif is not None
    cmd = build_gif_command("ffmpeg", plan, plan.gif, Path("out.gif"), width=320, fps=15)
    read_from = float(cmd[cmd.index("-ss") + 1])
    assert 0.85 <= read_from <= 1.0
    assert float(cmd[cmd.index("-t") + 1]) == pytest.approx(2.4 - read_from, abs=1e-5)
    graph = cmd[cmd.index("-filter_complex") + 1]
    assert f"[0:v]trim=start={_CUT_AT - read_from:.6f},setpts=PTS-STARTPTS[seg0]" in graph


@pytest.mark.parametrize("encoder", ["libx265", "libx264"])
def test_a_trimmed_export_of_a_clip_flagged_everywhere_starts_at_the_trim(tmp_path, encoder):
    # some recordings flag every picture as a keyframe, so FFmpeg's jump to the trim landed
    # between real ones: HEVC started gray and H.264 started late
    recording, _ = _recording_and_cut(tmp_path, encoder)
    flagged = _without_keyframe_table(recording)
    plan = make_plan(
        flagged,
        Profile(name="Trim", preset="ultrafast", rate_control_method=RCM_CRF, crf=18),
        output=tmp_path / "out.mp4",
        request=PlanRequest(trim_start=_CUT_AT, trim_end=2.4),
        source_info=probe(flagged),
    )
    start, pictures = _pictures(FFmpegEngine().encode(plan))
    assert start == pytest.approx(0, abs=0.02)
    assert len(pictures) == pytest.approx(_RATE, abs=1)
    first = pictures[0]
    assert first.std() > 20, "the first picture is flat gray"
    # the recording's picture at the trim, not one before or after it
    _, source = _pictures(recording)
    at = round(_CUT_AT * _RATE)
    differences = [float(np.abs(first - source[at + shift]).mean()) for shift in (-1, 0, 1)]
    assert differences[1] == min(differences)
