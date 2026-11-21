from __future__ import annotations

import json
import math
import os
import time
from dataclasses import replace
from fractions import Fraction

import pytest

from tuck.models import EncodePlan, PlanRequest, Profile, Segment, VideoInfo
from tuck.models.motionade import (
    WEIGHTINGS,
    Blend,
    Interpolation,
    MotionadeSettings,
    OutputRate,
    PreBlend,
    Sharpening,
    SvpStrings,
)
from tuck.motionade.chain import motionade_chain
from tuck.motionade.engine import check_engine
from tuck.motionade.sections import section_plans
from tuck.motionade.strings import parse_svp, svp_options


def _options(**interpolation: object) -> tuple[dict, dict, dict]:
    return svp_options(
        Interpolation(**interpolation),  # type: ignore[arg-type]
        Fraction(1200),
        gpu_queues=2,
        dedup=None,
    )


def test_medium_weak_on_the_gpu_matches_smoothies_interframe():
    # smoothie searches exactly, so its imports turn GPU search off
    super_options, vectors, smooth = _options(gpu_search=False)

    assert super_options == {"gpu": 1}
    assert vectors == {
        "block": {"w": 8, "overlap": 2},
        "main": {
            "search": {
                "distance": 0,
                "coarse": {"distance": -1, "trymany": True, "bad": {"sad": 2000}},
            }
        },
        "refine": [{"thsad": 250, "search": {"distance": -1, "satd": True}}],
    }
    assert smooth == {
        "gpuid": 0,
        "algo": 13,
        "mask": {"cover": 80, "area": 0, "area_sharp": 1.2},
        "scene": {"blend": True, "mode": 0, "limits": {"blocks": 50}},
        "rate": {"num": 1200, "den": 1, "abs": True},
        "gpu_qn": 2,
    }


def test_speed_and_tuning_set_the_rows_a_user_hasnt():
    _, vectors, smooth = _options(speed="faster", tuning="smooth")
    assert vectors["block"] == {"w": 16, "overlap": 1}
    assert "refine" not in vectors and "distance" not in vectors["main"]["search"]
    assert (smooth["algo"], smooth["mask"]) == (23, {"area": 150, "area_sharp": 1.2})

    _, vectors, smooth = _options(tuning="animation")
    assert vectors["block"] == {"w": 32, "overlap": 0}
    assert vectors["main"]["search"]["coarse"] == {"type": 2, "distance": -6, "satd": False}
    assert smooth["algo"] == 2

    # a row the user set wins over Speed and Tuning
    _, vectors, smooth = _options(tuning="animation", block_size=16, algorithm=23, scene_blend=True)
    assert vectors["block"]["w"] == 16
    assert smooth["algo"] == 23 and smooth["mask"]["cover"] == 80 and smooth["scene"]["blend"]


def test_without_the_gpu_the_strings_ask_for_none():
    super_options, vectors, smooth = _options(gpu=False)
    assert super_options == {"gpu": 0}
    assert vectors["block"]["w"] == 16
    assert "gpuid" not in smooth and "gpu_qn" not in smooth


def test_manual_strings_keep_their_settings_but_take_tucks_rate():
    manual = SvpStrings(
        super="{pel:1,gpu:1}",
        vectors="{block:{w:16,overlap:0}}",
        smooth='{"rate":{"num":24,"den":1},"algo":21}',
    )
    super_options, vectors, smooth = svp_options(
        Interpolation(manual=manual), Fraction(1800), gpu_queues=3, dedup=0.002
    )

    assert super_options == {"pel": 1, "gpu": 1}
    assert vectors == {"block": {"w": 16, "overlap": 0}}
    assert smooth == {
        "rate": {"num": 1800, "den": 1, "abs": True},
        "algo": 21,
        "gpu_qn": 3,
        "dedup": 0.002,
    }
    with pytest.raises(ValueError, match="couldn't read"):
        parse_svp("{block:")


def _info(**overrides: object) -> VideoInfo:
    info = VideoInfo(
        path="replay.mp4",
        duration=60,
        width=1920,
        height=1080,
        fps=60,
        video_codec="h264",
        pixel_format="yuv420p",
    )
    return replace(info, **overrides)


def test_the_chain_follows_the_stages_and_says_what_to_change():
    chain = motionade_chain(MotionadeSettings(), _info())
    assert (chain.interpolation_rate, chain.blend_rate, chain.output_rate) == (1200, 1200, 60)
    # 1200 to 60 with blur amount 1 is a 20-frame window with half-weight ends
    assert len(chain.final_weights) == 21 and chain.single_blend_frames is None

    pre = MotionadeSettings(
        pre_blend=PreBlend(enabled=True, fps=600, frames=3),
        sharpening=Sharpening(enabled=True, when="before_blending"),
    )
    chain = motionade_chain(pre, _info())
    assert (chain.blend_rate, chain.blend_frames, chain.sharpen) == (600, 3, 0.35)

    for settings, message in [
        (MotionadeSettings(interpolation=Interpolation(fps=50)), "at least the recording"),
        (
            MotionadeSettings(
                interpolation=Interpolation(fps=300), blend=Blend(rate=OutputRate(480))
            ),
            "at least the output frame rate",
        ),
        (MotionadeSettings(pre_blend=PreBlend(enabled=True, fps=600, frames=4)), "odd number"),
        (MotionadeSettings(blend=Blend(gamma=2.2)), "Gamma"),
        (
            MotionadeSettings(sharpening=Sharpening(enabled=True, when="after_blending")),
            "after blending",
        ),
        (
            MotionadeSettings(
                interpolation=Interpolation(fps=7200), blend=Blend(rate=OutputRate(24))
            ),
            "Pre-blend",
        ),
    ]:
        with pytest.raises(ValueError, match=message):
            motionade_chain(settings, _info())


def test_a_multiple_follows_each_recordings_frame_rate():
    times_20 = MotionadeSettings(interpolation=Interpolation(multiple=20))

    assert motionade_chain(times_20, _info()).interpolation_rate == 1200
    chain = motionade_chain(times_20, _info(fps=240))
    assert (chain.interpolation_rate, chain.output_rate) == (4800, 240)
    # 59.94 stays exact, so 20x makes exactly 20 frames for each recorded one
    chain = motionade_chain(times_20, _info(fps=60000 / 1001))
    assert chain.interpolation_rate == Fraction(1200000, 1001)

    half = MotionadeSettings(interpolation=Interpolation(multiple=2.5))
    assert motionade_chain(half, _info()).interpolation_rate == 150
    with pytest.raises(ValueError, match=r"40x of the recording's 240 fps is 9600 fps"):
        motionade_chain(MotionadeSettings(interpolation=Interpolation(multiple=40)), _info(fps=240))


@pytest.mark.parametrize("fps", [60000 / 1001, 30000 / 1001, 90, 144, 165, 180, 360])
def test_the_default_works_at_rates_1200_doesnt_divide(fps):
    # the engine spaces its windows unevenly there, as blur does
    chain = motionade_chain(MotionadeSettings(), _info(fps=fps))
    assert chain.interpolation_rate == 1200
    assert (chain.interpolation_rate / chain.output_rate).denominator != 1
    assert sum(chain.final_weights) == pytest.approx(1)


def test_a_multiple_is_saved_only_when_set():
    times_5 = Interpolation(multiple=5)

    assert Interpolation.from_dict(times_5.to_dict()) == times_5
    assert "multiple" not in Interpolation().to_dict()
    for wrong in (0.5, 121, True, "5x"):
        with pytest.raises(ValueError, match="multiple"):
            Interpolation(multiple=wrong)  # type: ignore[arg-type]
    # Pre-blend above a multiple's rate is left to the chain, which knows the recording
    settings = MotionadeSettings(
        interpolation=Interpolation(fps=300, multiple=20),
        pre_blend=PreBlend(enabled=True, fps=600, frames=3),
    )
    assert motionade_chain(settings, _info()).blend_rate == 600


def test_a_placed_timeline_keeps_its_gaps_as_black():
    plan = EncodePlan(
        source="replay.mp4",
        output="out.mp4",
        segments=[Segment(10, 12, timeline_start=1), Segment(20, 21, timeline_start=4)],
        source_info=_info(),
    )

    sections = list(section_plans(plan, Fraction(60)))

    # a second of black, S1's 2 seconds, a second of black, then S2's second
    assert [(s.gap_before, s.first_frame, s.frame_count) for s in sections] == [
        (60, 60, 120),
        (60, 240, 60),
    ]
    assert sections[0].plan.segments == [Segment(10.0, 12)]


def test_segments_never_moved_play_back_to_back():
    plan = EncodePlan(
        source="replay.mp4",
        output="out.mp4",
        segments=[Segment(10, 12), Segment(20, 21)],
        source_info=_info(),
    )

    sections = list(section_plans(plan, Fraction(60)))

    assert [(s.gap_before, s.first_frame, s.frame_count) for s in sections] == [
        (0, 0, 120),
        (0, 120, 60),
    ]


def test_an_engine_whose_files_changed_is_refused(tmp_path):
    for name in ("open_svpflow.dll", "svpflow1_vs.dll", "svpflow2_vs.dll"):
        (tmp_path / name).write_bytes(b"engine")
    import hashlib

    digest = hashlib.sha256(b"engine").hexdigest()
    manifest = {
        "schema": 1,
        "engine": "open-svpflow",
        "abi": 5,
        "sha256": dict.fromkeys(("open_svpflow.dll", "svpflow1_vs.dll", "svpflow2_vs.dll"), digest),
    }
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    assert check_engine(tmp_path) == (tmp_path, "")
    (tmp_path / "svpflow2_vs.dll").write_bytes(b"changed")
    assert check_engine(tmp_path)[1] == "Motionade's engine files are damaged. Reinstall Tuck."
    assert "isn't in this build" in check_engine(tmp_path / "missing")[1]
    # an engine with an older interface is refused before anything loads
    older = {**manifest, "abi": 2}
    (tmp_path / "manifest.json").write_text(json.dumps(older), encoding="utf-8")
    assert (
        check_engine(tmp_path)[1]
        == "Motionade's engine is from another version of Tuck. Reinstall Tuck."
    )


ENGINE = os.environ.get("TUCK_MOTIONADE_ENGINE", "")


@pytest.mark.skipif(not ENGINE or os.name != "nt", reason="needs Motionade's engine on Windows")
@pytest.mark.usefixtures("skip_if_no_ffmpeg")
def test_a_real_motionade_export_keeps_its_length_rate_range_and_sound(tmp_path):
    import subprocess

    from tuck.encoding.runner import FFmpegEngine
    from tuck.media_tools import find_ffmpeg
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
    info = probe(str(source))
    export = plan(
        source,
        Profile(name="Smooth", two_pass=False, target_size_bytes=2 * 1024 * 1024, keep_audio=True),
        output_dir=str(tmp_path),
        request=PlanRequest(
            source=str(source),
            segments=[Segment(0.5, 1.5, timeline_start=0), Segment(2.0, 2.5, timeline_start=1.25)],
            motionade=MotionadeSettings(interpolation=Interpolation(fps=600)),
        ),
        source_info=info,
    )

    result = FFmpegEngine().encode(export)

    out = probe(str(result))
    # 1 s, a quarter second of black, then half a second
    assert out.duration == pytest.approx(1.75, abs=0.05)
    assert out.fps == pytest.approx(60) and out.has_audio and out.color_range == "pc"


@pytest.mark.skipif(not ENGINE or os.name != "nt", reason="needs Motionade's engine on Windows")
@pytest.mark.usefixtures("skip_if_no_ffmpeg")
def test_a_real_compare_piece_is_a_playable_video_of_the_export(tmp_path):
    import subprocess

    import av

    from tuck.compare_preview import ComparePreviews
    from tuck.media_tools import find_ffmpeg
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
        "testsrc2=size=640x360:rate=60:d=5",
    ]
    subprocess.run([*command, "-c:v", "libx264", "-pix_fmt", "yuv420p", str(source)], check=True)
    export = plan(
        source,
        Profile(name="Smooth", two_pass=False, target_size_bytes=2 * 1024 * 1024),
        output_dir=str(tmp_path),
        request=PlanRequest(
            source=str(source), motionade=MotionadeSettings(interpolation=Interpolation(fps=600))
        ),
        source_info=probe(str(source)),
    )

    previews = ComparePreviews(lambda: tmp_path)
    piece = previews.make(export, 1.0)

    made = probe(str(piece.path))
    assert made.video_codec == "h264" and made.fps == pytest.approx(60)
    assert made.duration == pytest.approx(3, abs=0.05) and not made.has_audio
    # the run goes on to the end of the video: 4 s from 1 s in, a chunk of 3 and one of 1
    deadline = time.monotonic() + 60
    while previews.progress().rendering and time.monotonic() < deadline:
        time.sleep(0.05)
    progress = previews.progress()
    assert [chunk.seconds for chunk in progress.chunks] == pytest.approx([3, 1])
    assert probe(str(progress.chunks[1].path)).duration == pytest.approx(1, abs=0.05)
    # the picture shown first is the piece's own frame at the playhead, in the same colors
    still = progress.still
    assert still is not None
    # through FFmpeg, which reads the piece's color tags as a player does
    frame = tmp_path / "frame.png"
    command = [ffmpeg, "-y", "-v", "error", "-i", str(piece.path), "-frames:v", "1", str(frame)]
    subprocess.run(command, check=True)
    with av.open(str(still)) as image, av.open(str(frame)) as video:
        picture = next(image.decode(video=0)).to_ndarray(format="rgb24").astype(int)
        first = next(video.decode(video=0)).to_ndarray(format="rgb24").astype(int)
    assert picture.shape == first.shape
    assert abs(picture - first).mean() < 6

    # a chunk's second step is the export's own encode of the same frames, at its small size
    encoded = previews.make(export, 0, encoded=True, chunk=0)
    out = probe(str(encoded.path))
    assert out.fps == pytest.approx(60) and out.duration == pytest.approx(3, abs=0.05)
    assert encoded.path.stat().st_size < piece.path.stat().st_size
    previews.cancel()


@pytest.mark.parametrize("weighting", WEIGHTINGS)
def test_both_blends_take_every_weighting(weighting):
    settings = MotionadeSettings(
        pre_blend=PreBlend(enabled=True, fps=600, frames=9, weighting=weighting),
        blend=Blend(weighting=weighting),
    )
    chain = motionade_chain(settings, _info())
    assert chain.blend_curve == weighting
    assert sum(chain.final_weights) == pytest.approx(1)


def test_the_newest_and_oldest_gaussians_lean_to_opposite_ends():
    def weights(weighting: str) -> tuple[float, ...]:
        return motionade_chain(
            MotionadeSettings(blend=Blend(weighting=weighting)), _info()
        ).final_weights

    newest, oldest, centered = (
        weights("gaussian_newest"),
        weights("gaussian_oldest"),
        weights("gaussian"),
    )
    # rising toward the newest frame; the window's last frame counts only its half inside it
    assert list(newest[:-1]) == sorted(newest[:-1])
    assert newest == pytest.approx(oldest[::-1])
    # the centered one peaks in the middle, as it always has
    assert max(centered) == centered[len(centered) // 2]


def test_pre_blend_weights_follow_blurs_formulas():
    from tuck.motionade.worker import blend_weights

    def check(curve: str, expected: list[float]) -> None:
        total = sum(expected)
        assert list(blend_weights(len(expected), curve)) == pytest.approx(
            [v / total for v in expected]
        )

    check("ascending", [1, 2, 3, 4, 5])
    check("descending", [5, 4, 3, 2, 1])
    check("triangular", [1, 2, 3, 2, 1])
    # an odd Vegas window is all ones, the same as Equal
    check("vegas", [1, 1, 1, 1, 1])
    newest = [math.exp(-0.5 * (x - 2) ** 2) for x in (0, 0.5, 1, 1.5, 2)]
    check("gaussian_newest", newest)
    check("gaussian_oldest", newest[::-1])
    with pytest.raises(ValueError, match="unknown pre-blend weighting"):
        blend_weights(5, "pyramid")
