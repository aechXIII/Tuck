from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from tuck.models import (
    WORKFLOW_UPSCALE,
    EncodePlan,
    PlanRequest,
    PlanValidationError,
    Profile,
    VideoInfo,
)
from tuck.models.frame_blending import FrameBlending
from tuck.models.motionade import (
    Blend,
    Deduplication,
    Interpolation,
    MaskArea,
    MotionadeSettings,
    OutputRate,
    PreBlend,
)


def test_settings_round_trip_and_leave_out_what_speed_and_tuning_set():
    settings = MotionadeSettings()
    data = settings.to_dict()

    assert MotionadeSettings.from_dict(data) == settings
    # left out, these follow Speed and Tuning, and the panel says "Set by Tuning"
    assert not {"block_size", "algorithm", "mask_area", "scene_blend"} & set(
        data["interpolation"]  # type: ignore[arg-type]
    )
    chosen = replace(settings, interpolation=Interpolation(block_size=16, scene_blend=False))
    assert MotionadeSettings.from_dict(chosen.to_dict()) == chosen


@pytest.mark.parametrize(
    "build",
    [
        lambda: Deduplication(range=4),
        lambda: Deduplication(mode="sometimes"),
        lambda: Interpolation(block_size=12),
        lambda: Interpolation(algorithm=3),
        lambda: Interpolation(fps=0),
        lambda: MaskArea(0.6, 0.0, 0.5, 0.2),
        lambda: Blend(gamma=0),
        lambda: OutputRate(500),
        lambda: MotionadeSettings(
            interpolation=Interpolation(fps=600), pre_blend=PreBlend(enabled=True)
        ),
    ],
)
def test_settings_refuse_what_the_engine_cant_take(build):
    with pytest.raises(ValueError):
        build()


def test_a_fractional_output_rate_stays_exact():
    rate = Blend(rate=OutputRate(60000, 1001)).rate
    assert rate is not None and (rate.num, rate.den) == (60000, 1001)
    assert rate.fps == pytest.approx(59.94, abs=0.001)


def test_unknown_and_newer_settings_are_refused():
    data = MotionadeSettings().to_dict()
    with pytest.raises(ValueError, match="Unknown"):
        MotionadeSettings.from_dict({**data, "focus": True})
    with pytest.raises(ValueError, match="newer Tuck"):
        MotionadeSettings.from_dict({**data, "schema_version": 2})


def test_a_motionade_profile_round_trips_and_keeps_to_compress():
    profile = Profile(
        name="Smooth replays", profile_id="smooth-replays", motionade=MotionadeSettings()
    )

    assert Profile.from_dict(profile.to_dict()) == profile
    with pytest.raises(ValueError, match="Compress"):
        Profile(
            name="Up", profile_id="up", workflow=WORKFLOW_UPSCALE, motionade=MotionadeSettings()
        )
    with pytest.raises(ValueError, match="own Frame blending"):
        Profile(
            name="Both",
            profile_id="both",
            frame_blending=FrameBlending(enabled=True),
            motionade=MotionadeSettings(),
        )


def _isolated(tmp_path: Path, monkeypatch):
    import tuck.settings as settings_mod

    for name in ("_config_dir", "_data_dir", "_cache_dir"):
        monkeypatch.setattr(settings_mod, name, lambda: tmp_path)
    return settings_mod.SettingsManager()


def test_motionade_profiles_are_saved_where_an_older_tuck_never_reads(tmp_path, monkeypatch):
    from tuck.models import _PROFILE_KNOWN

    manager = _isolated(tmp_path, monkeypatch)
    smooth = Profile(name="Smooth", profile_id="smooth", motionade=MotionadeSettings())
    manager.set_profiles([*manager.get_profiles(), smooth])
    manager.save()

    regular = json.loads((tmp_path / "profiles.json").read_text(encoding="utf-8"))
    motionade = json.loads((tmp_path / "motionade-profiles.json").read_text(encoding="utf-8"))
    # 0.7.2 refuses the whole file for one field it doesn't know
    older_fields = _PROFILE_KNOWN - {"motionade"}
    assert all(set(entry) <= older_fields for entry in regular["profiles"])
    assert [entry["profile_id"] for entry in motionade["profiles"]] == [
        "motionade-quality-18",
        "smooth",
    ]

    again = _isolated(tmp_path, monkeypatch)
    ids = [p.profile_id for p in again.get_profiles() if p.is_motionade]
    assert ids == ["motionade-quality-18", "smooth"]
    assert len(again.get_profiles()) == len(manager.get_profiles())


def test_motionade_profiles_from_a_newer_tuck_stay_untouched(tmp_path, monkeypatch):
    from tuck.settings import ProfilesUnreadableError

    newer = '{"version": 2, "profiles": []}'
    (tmp_path / "motionade-profiles.json").write_text(newer, encoding="utf-8")
    manager = _isolated(tmp_path, monkeypatch)

    # Compress and Upscale's profiles still load, and their changes still save
    assert manager.get_profiles() and not any(p.is_motionade for p in manager.get_profiles())
    first = manager.get_profiles()[0]
    manager.set_profiles([replace(first, name="Renamed"), *manager.get_profiles()[1:]])
    manager.save()
    assert "Renamed" in (tmp_path / "profiles.json").read_text(encoding="utf-8")
    manager.set_profiles(
        [*manager.get_profiles(), Profile(name="M", profile_id="m", motionade=MotionadeSettings())]
    )
    with pytest.raises(ProfilesUnreadableError):
        manager.save()
    assert (tmp_path / "motionade-profiles.json").read_text(encoding="utf-8") == newer


def test_motionade_starts_with_a_profile_on_the_gpu_at_quality_18(tmp_path, monkeypatch):
    from tuck.models import ENCODER_AUTO_FAST, RCM_CQ

    manager = _isolated(tmp_path, monkeypatch)

    [profile] = [p for p in manager.get_profiles() if p.is_motionade]
    assert (profile.name, profile.video_encoder) == ("Motionade - Quality 18", ENCODER_AUTO_FAST)
    assert (profile.rate_control_method, profile.cq, profile.crf) == (RCM_CQ, 18, 18)
    assert profile.two_pass is False and profile.keep_audio is True
    # a file left empty by an earlier build starts from it again
    (tmp_path / "motionade-profiles.json").write_text(
        '{"version": 1, "profiles": []}', encoding="utf-8"
    )
    again = _isolated(tmp_path, monkeypatch)
    assert [p.profile_id for p in again.get_profiles() if p.is_motionade] == [profile.profile_id]


@pytest.mark.parametrize("motionade_file", [None, '{"version": 1, "profiles": []}'])
def test_motionade_keeps_its_starting_profile_after_an_upgrade(
    tmp_path, monkeypatch, motionade_file
):
    from tuck.models import DEFAULT_PROFILES, PROFILE_SCHEMA_VERSION

    # 0.7.x left a profiles.json and no Motionade file; an earlier build may have left it empty
    older = {"version": PROFILE_SCHEMA_VERSION, "profiles": [p.to_dict() for p in DEFAULT_PROFILES]}
    (tmp_path / "profiles.json").write_text(json.dumps(older), encoding="utf-8")
    if motionade_file is not None:
        (tmp_path / "motionade-profiles.json").write_text(motionade_file, encoding="utf-8")
    manager = _isolated(tmp_path, monkeypatch)

    manager.set_setting("remember_edits", False)
    manager.save()

    assert [p.profile_id for p in manager.get_profiles() if p.is_motionade] == [
        "motionade-quality-18"
    ]
    saved = json.loads((tmp_path / "motionade-profiles.json").read_text(encoding="utf-8"))
    assert [entry["profile_id"] for entry in saved["profiles"]] == ["motionade-quality-18"]


def test_every_task_keeps_its_last_profile(tmp_path, monkeypatch):
    from tuck.profile_service import ProfileService

    manager = _isolated(tmp_path, monkeypatch)
    keep = manager.get_profiles()[0]
    smooth = Profile(name="Smooth", profile_id="smooth", motionade=MotionadeSettings())
    manager.set_profiles([keep, smooth])
    manager.save()
    service = ProfileService(manager)

    refused = {"ok": False, "error": "Cannot delete the last profile"}
    assert service.delete(str(keep.profile_id)) == refused
    assert service.delete("smooth") == refused
    manager.set_profiles([keep, smooth, replace(smooth, name="Other", profile_id="other")])
    assert service.delete("smooth")["ok"] is True
    assert [p.profile_id for p in manager.get_profiles()] == [keep.profile_id, "other"]


def _info(**overrides: object) -> VideoInfo:
    info = VideoInfo(
        path="replay.mp4",
        duration=10,
        width=2560,
        height=1440,
        fps=60,
        video_codec="h264",
        pixel_format="yuv420p",
        color_transfer="bt709",
    )
    return replace(info, **overrides)


def _plan(
    tmp_path: Path, info: VideoInfo, motionade: MotionadeSettings, **profile: object
) -> EncodePlan:
    from tuck.planner import plan

    source = tmp_path / "replay.mp4"
    source.write_bytes(b"source")
    return plan(
        source,
        Profile(name="Smooth", two_pass=False, **profile),  # type: ignore[arg-type]
        request=PlanRequest(source=str(source), motionade=motionade),
        source_info=info,
    )


def test_motionade_sets_the_files_rate_and_name(tmp_path):
    sharp = MotionadeSettings(blend=Blend(enabled=False, rate=OutputRate(120)))

    result = _plan(tmp_path, _info(), sharp)

    # made frames can go above the recording's rate
    assert (result.target_fps, result.apply_fps_filter) == (120, False)
    assert result.motionade == sharp
    assert not result.frame_blending.enabled
    assert Path(result.output).name == "replay_motionade.mp4"
    assert EncodePlan.from_dict(result.to_dict()).motionade == sharp


def test_motionade_keeps_the_recordings_rate_and_names_it(tmp_path):
    from tuck.planner import plan

    source = tmp_path / "replay.mp4"
    source.write_bytes(b"source")
    result = plan(
        source,
        Profile(name="Smooth", two_pass=False),
        request=PlanRequest(source=str(source), motionade=MotionadeSettings()),
        source_info=_info(fps=59.94),
        motionade_suffix="_motionade_{fps}",
    )

    assert result.target_fps == pytest.approx(59.94)
    assert Path(result.output).name == "replay_motionade_59.94.mp4"


def test_motionade_names_its_exports_with_the_suffix_from_settings(tmp_path):
    from tuck.models import AppSettings
    from tuck.planner import plan
    from tuck.planner_options import output_options

    source = tmp_path / "replay.mp4"
    source.write_bytes(b"source")
    named = AppSettings(motionade_suffix="_smooth_{fps}", compression_suffix="_small")
    result = plan(
        source,
        Profile(name="Smooth", two_pass=False),
        request=PlanRequest(source=str(source), motionade=MotionadeSettings()),
        source_info=_info(),
        **output_options(named),
    )
    assert Path(result.output).name == "replay_smooth_60.mp4"
    assert output_options(AppSettings())["motionade_suffix"] == "_motionade"


@pytest.mark.parametrize(
    ("info", "message"),
    [
        (_info(color_transfer="smpte2084"), "SDR"),
        (_info(pixel_format="yuv420p10le"), "8-bit"),
        (_info(width=5120, height=2880), "4096 x 2160"),
    ],
)
def test_motionade_refuses_what_it_cant_take_with_a_reason(tmp_path, info, message):
    with pytest.raises(PlanValidationError, match=message) as refused:
        _plan(tmp_path, info, MotionadeSettings())
    assert refused.value.field == "motionade"


def test_motionade_refuses_rates_it_cant_make_before_the_export(tmp_path):
    # 40x of a 240 fps recording is more than the engine makes, which the chain says
    too_many = MotionadeSettings(interpolation=Interpolation(multiple=40))
    with pytest.raises(PlanValidationError, match="Lower the multiple") as refused:
        _plan(tmp_path, _info(fps=240), too_many)
    assert refused.value.field == "motionade"


def test_the_bridge_reads_motionade_and_checks_the_mask_picture(tmp_path):
    from tuck.bridge_validation import parse_plan_request

    source = tmp_path / "replay.mp4"
    source.write_bytes(b"source")
    settings = MotionadeSettings().to_dict()

    request = parse_plan_request({"source": str(source), "motionade": settings}, str)
    assert request.motionade == MotionadeSettings()

    masked = {**settings, "masking": {**settings["masking"], "mask_image": "C:/notes.txt"}}  # type: ignore[dict-item]
    with pytest.raises(PlanValidationError, match="PNG, JPEG or BMP") as refused:
        parse_plan_request({"source": str(source), "motionade": masked}, str)
    assert refused.value.field == "motionade"
    with pytest.raises(ValueError, match="own Frame blending"):
        parse_plan_request(
            {"source": str(source), "motionade": settings, "frame_blending": {"enabled": True}},
            str,
        )


def test_an_unfinished_motionade_export_has_a_kind_older_tucks_skip():
    from tuck.queue_store import _saved_export, export_record

    plan = EncodePlan(
        source="replay.mp4", output="replay_motionade.mp4", motionade=MotionadeSettings()
    )
    record = export_record("a1b2c3d4e5f6", plan, "2026-11-17T20:00:00", running=False)

    assert record["kind"] == "motionade"
    assert _saved_export(record).plan.motionade == MotionadeSettings()  # type: ignore[union-attr]
    with pytest.raises(ValueError):
        _saved_export({**record, "kind": "encode"})


def test_without_its_engine_motionade_says_so_and_makes_nothing(tmp_path, monkeypatch):
    from tuck.motionade.job import prepare_motionade

    monkeypatch.setenv("TUCK_MOTIONADE_ENGINE", str(tmp_path / "missing"))
    plan = EncodePlan(
        source="replay.mp4",
        output="out.mp4",
        motionade=MotionadeSettings(),
        source_info=_info(),
    )
    output = tmp_path / "frames.nut"

    with pytest.raises(ValueError, match="isn't in this build"):
        prepare_motionade(plan, output, lambda: None, lambda _: None, "ffmpeg")
    assert not output.exists()


def test_the_page_learns_whether_motionade_can_run_and_its_last_profile(tmp_path, monkeypatch):
    from tuck import settings as settings_mod
    from tuck.bridge import BridgeAPI
    from tuck.motionade.engine import engine_status

    for name in ("_config_dir", "_data_dir", "_cache_dir"):
        monkeypatch.setattr(settings_mod, name, lambda: tmp_path)
    monkeypatch.setenv("TUCK_MOTIONADE_ENGINE", str(tmp_path / "missing"))
    engine_status.cache_clear()
    api = BridgeAPI()
    api._settings.load()

    assert api.get_settings()["motionade_available"] is False
    assert api.save_settings({"last_task": "motionade", "last_motionade_profile_id": "smooth"})[
        "ok"
    ]
    stored = api.get_settings()
    assert (stored["last_task"], stored["last_motionade_profile_id"]) == ("motionade", "smooth")
    engine_status.cache_clear()


def test_the_plan_preview_names_what_speed_and_tuning_set():
    from tuck.bridge_serialization import plan_preview_dict

    plan = EncodePlan(
        source="replay.mp4",
        output="out.mp4",
        motionade=MotionadeSettings(interpolation=Interpolation(tuning="animation")),
        source_info=_info(),
    )

    preview = plan_preview_dict(plan)["motionade"]

    assert preview["set_by"]["block_size"] == {"value": 32, "by": "Tuning"}
    assert preview["set_by"]["algorithm"] == {"value": 2, "by": "Tuning"}
    assert json.loads(preview["strings"]["smooth"])["rate"]["num"] == 1200
    assert plan_preview_dict(replace(plan, motionade=None))["motionade"] is None
