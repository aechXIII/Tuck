from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tuck.models import AppSettings, EncodePlan, PlanRequest, Profile, VideoInfo
from tuck.models.motionade import Interpolation, Masking, MotionadeSettings
from tuck.motionade.comment import PREFIX, export_comment, settings_from_comment
from tuck.planner_options import output_options

SMOOTH = MotionadeSettings(interpolation=Interpolation(fps=600))


def test_the_comment_reads_back_as_the_same_settings():
    comment = export_comment(SMOOTH)
    assert comment.startswith(PREFIX)
    assert settings_from_comment(comment, "replay_motionade.mp4") == SMOOTH


def test_a_mask_pictures_path_never_goes_into_the_video():
    masked = MotionadeSettings(masking=Masking(mask_image=r"C:\Users\me\masks\hud.png"))
    comment = export_comment(masked)
    assert "hud.png" not in comment and "Users" not in comment
    assert settings_from_comment(comment, "a.mp4").masking.mask_image == ""


@pytest.mark.parametrize(
    ("comment", "message"),
    [
        ("", "replay.mp4 has no Motionade settings."),
        ("Recorded with OBS", "replay.mp4 has no Motionade settings."),
        (PREFIX + '{"schema_version": 99}', "replay.mp4 was made by a newer Tuck."),
        (PREFIX + '{"focus": true}', "Couldn't read the Motionade settings in replay.mp4."),
        (PREFIX + "{not json}", "Couldn't read the Motionade settings in replay.mp4."),
    ],
)
def test_other_comments_are_refused_with_the_files_name(comment, message):
    with pytest.raises(ValueError, match=f"^{message}$"):
        settings_from_comment(comment, "replay.mp4")


def test_the_setting_is_on_until_turned_off():
    assert output_options(AppSettings())["motionade_settings_in_file"] is True
    off = AppSettings(motionade_settings_in_exports=False)
    assert output_options(off)["motionade_settings_in_file"] is False


def _plan(tmp_path: Path, motionade: MotionadeSettings | None, in_file: bool) -> EncodePlan:
    from tuck.planner import plan

    source = tmp_path / "replay.mp4"
    source.write_bytes(b"source")
    info = VideoInfo(
        path=str(source),
        duration=10,
        width=1920,
        height=1080,
        fps=60,
        video_codec="h264",
        pixel_format="yuv420p",
        color_transfer="bt709",
    )
    return plan(
        source,
        Profile(name="Smooth", two_pass=False),
        request=PlanRequest(source=str(source), motionade=motionade),
        source_info=info,
        motionade_settings_in_file=in_file,
    )


def _comment(plan: EncodePlan, tmp_path: Path) -> str | None:
    from tuck.encoding.command import build_base_cmd

    cmd = build_base_cmd("ffmpeg", plan, Path(plan.source), prepared_video=tmp_path / "f.mkv")
    return cmd[cmd.index("-metadata") + 1] if "-metadata" in cmd else None


def test_a_motionade_export_writes_its_settings_unless_turned_off(tmp_path):
    written = _plan(tmp_path, SMOOTH, in_file=True)
    assert _comment(written, tmp_path) == f"comment={export_comment(SMOOTH)}"
    # unfinished exports keep the choice
    assert EncodePlan.from_dict(written.to_dict()).motionade_settings_in_file
    assert _comment(_plan(tmp_path, SMOOTH, in_file=False), tmp_path) is None
    # other exports have no Motionade settings to write
    plain = _plan(tmp_path, None, in_file=True)
    assert not plain.motionade_settings_in_file and _comment(plain, tmp_path) is None


@pytest.mark.usefixtures("skip_if_no_ffmpeg")
def test_import_settings_reads_a_tuck_export_back(tmp_path):
    from tuck.media_tools import find_ffmpeg
    from tuck.motionade.imports import read_settings_file

    ffmpeg = find_ffmpeg()
    assert ffmpeg
    make = [ffmpeg, "-v", "error", "-f", "lavfi", "-i", "testsrc=d=0.2:s=64x64:r=30", "-y"]
    export = tmp_path / "replay_motionade.mp4"
    subprocess.run(
        [*make, "-metadata", f"comment={export_comment(SMOOTH)}", str(export)], check=True
    )
    imported = read_settings_file(export)
    assert (imported.source, imported.settings, imported.changes) == ("tuck", SMOOTH, ())

    other = tmp_path / "replay.mp4"
    subprocess.run([*make, str(other)], check=True)
    with pytest.raises(ValueError, match=r"^replay\.mp4 has no Motionade settings\.$"):
        read_settings_file(other)
