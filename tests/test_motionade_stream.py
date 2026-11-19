from __future__ import annotations

import os
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

import pytest

from tuck.encoding.command import build_base_cmd
from tuck.encoding.runner import can_stream_motionade
from tuck.models import (
    ENCODER_AUTO_COMPRESSION,
    EncodePlan,
    PlanRequest,
    Profile,
    Segment,
    VideoInfo,
)
from tuck.models.encoding_policy import (
    RC_EXPLICIT_BITRATE,
    RCM_CBR,
    RCM_CQ,
    RCM_CRF,
    WORKFLOW_COMPRESSION,
    WORKFLOW_UPSCALE,
)
from tuck.models.motionade import Interpolation, MotionadeSettings


def motionade_plan(tmp_path: Path) -> EncodePlan:
    source = tmp_path / "source.mp4"
    return EncodePlan(
        source=str(source),
        output=str(tmp_path / "output.mp4"),
        source_info=VideoInfo(
            path=str(source),
            duration=2,
            width=64,
            height=48,
            fps=300,
            video_codec="h264",
            pixel_format="yuv420p",
            has_audio=True,
            color_space="bt709",
            color_range="tv",
            color_transfer="bt709",
        ),
        target_width=64,
        target_height=48,
        target_fps=60,
        workflow=WORKFLOW_COMPRESSION,
        rate_control_method=RCM_CQ,
        two_pass=False,
        video_encoder="libx264",
        audio_bitrate=128000,
        motionade=MotionadeSettings(),
    )


def test_a_one_encode_motionade_export_streams(tmp_path):
    plan = motionade_plan(tmp_path)
    assert can_stream_motionade(plan)
    assert can_stream_motionade(replace(plan, video_encoder=ENCODER_AUTO_COMPRESSION))
    assert can_stream_motionade(
        replace(plan, rate_control=RC_EXPLICIT_BITRATE, rate_control_method=RCM_CBR)
    )
    assert can_stream_motionade(
        replace(plan, workflow=WORKFLOW_UPSCALE, rate_control_method=RCM_CBR)
    )


@pytest.mark.parametrize(
    "change",
    [
        {"two_pass": True},
        {"rate_control_method": RCM_CBR},
        {"rate_control_method": RCM_CBR, "video_encoder": ENCODER_AUTO_COMPRESSION},
        {"motionade": None},
        {"source_info": None},
    ],
)
def test_a_size_goal_or_second_pass_keeps_the_lossless_frames(tmp_path, change):
    assert not can_stream_motionade(replace(motionade_plan(tmp_path), **change))


def test_streamed_frames_get_the_same_picture_and_sound_as_made_frames(tmp_path):
    plan = motionade_plan(tmp_path)
    rate = Fraction(60)
    made = build_base_cmd("ffmpeg", plan, Path(plan.source), prepared_video=tmp_path / "m.nut")
    streamed = build_base_cmd("ffmpeg", plan, Path(plan.source), streamed_motionade=rate)
    assert (
        made[made.index("-filter_complex") + 1] == streamed[streamed.index("-filter_complex") + 1]
    )
    assert made[made.index("-map") :] == streamed[streamed.index("-map") :]
    raw = streamed.index("rawvideo")
    assert streamed[raw : streamed.index("pipe:0") + 1] == [
        "rawvideo",
        "-pix_fmt",
        "yuv420p",
        "-s",
        "64x48",
        "-framerate",
        "60/1",
        "-color_range",
        "pc",
        "-chroma_sample_location",
        "left",
        "-i",
        "pipe:0",
    ]
    assert "-progress" in made and "-progress" not in streamed


def test_streamed_frames_are_the_only_video_input(tmp_path):
    plan = motionade_plan(tmp_path)
    with pytest.raises(ValueError, match="one blended video"):
        build_base_cmd(
            "ffmpeg",
            plan,
            Path(plan.source),
            prepared_video=tmp_path / "m.nut",
            streamed_motionade=Fraction(60),
        )
    with pytest.raises(ValueError, match="Motionade settings"):
        build_base_cmd(
            "ffmpeg",
            replace(plan, motionade=None),
            Path(plan.source),
            streamed_motionade=Fraction(60),
        )


ENGINE = os.environ.get("TUCK_MOTIONADE_ENGINE", "")


@pytest.mark.skipif(not ENGINE or os.name != "nt", reason="needs Motionade's engine on Windows")
@pytest.mark.usefixtures("skip_if_no_ffmpeg")
@pytest.mark.parametrize(
    "segments, duration",
    [
        ([Segment(0.5, 2.0)], 1.5),
        ([Segment(0.5, 1.5, timeline_start=0), Segment(2.0, 2.5, timeline_start=1.25)], 1.75),
    ],
)
def test_a_real_quality_export_streams_its_frames_into_the_file(
    tmp_path, monkeypatch, segments, duration
):
    import subprocess

    from tuck.encoding import runner
    from tuck.media_tools import find_ffmpeg
    from tuck.motionade import job
    from tuck.planner import plan
    from tuck.probe import probe

    ffmpeg = find_ffmpeg()
    assert ffmpeg
    source = tmp_path / "moving.mp4"
    command = [
        ffmpeg,
        "-y",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=640x360:rate=60:d=3",
    ]
    command += ["-f", "lavfi", "-i", "sine=frequency=300:d=3", "-shortest", "-c:v", "libx264"]
    command += ["-pix_fmt", "yuvj420p", "-c:a", "aac", str(source)]
    subprocess.run(command, check=True, timeout=60)
    handed: list[list[str] | None] = []
    prepare = job.prepare_motionade

    def spy(*args, final_command=None, **kwargs):
        handed.append(final_command)
        return prepare(*args, final_command=final_command, **kwargs)

    monkeypatch.setattr(job, "prepare_motionade", spy)
    export = plan(
        source,
        Profile(
            name="Quality", two_pass=False, rate_control_method=RCM_CRF, crf=18, keep_audio=True
        ),
        output_dir=str(tmp_path),
        request=PlanRequest(
            source=str(source),
            segments=segments,
            motionade=MotionadeSettings(interpolation=Interpolation(fps=600)),
        ),
        source_info=probe(str(source)),
    )

    result = runner.FFmpegEngine().encode(export)

    assert len(handed) == 1 and handed[0] is not None
    out = probe(str(result))
    assert out.duration == pytest.approx(duration, abs=0.05)
    assert out.fps == pytest.approx(60) and out.has_audio and out.color_range == "pc"
