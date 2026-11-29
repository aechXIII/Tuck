from __future__ import annotations

import re

import pytest

from tuck.models import Profile
from tuck.models.motionade import MotionadeSettings
from tuck.settings_code import (
    DAMAGED,
    MOTIONADE_BASELINE_V1,
    NEWER,
    NOT_A_CODE,
    motionade_code,
    profile_code,
    read_code,
)

# what chat formatting could change, and what ends a double-click selection
UNSAFE = re.compile(r"[^\w]|_")


def settings_code(settings: MotionadeSettings, name: str) -> str:
    return motionade_code(settings, name)


def read_motionade(text: str) -> tuple[str, MotionadeSettings]:
    shared = read_code(text)
    assert shared.task == "motionade"
    return shared.name, MotionadeSettings.from_dict(shared.settings)


def _tuned() -> MotionadeSettings:
    data = MotionadeSettings().to_dict()
    return MotionadeSettings.from_dict(
        {
            **data,
            "interpolation": {
                **data["interpolation"],
                "fps": 1800,
                "speed": "fast",
                "gpu_search": False,
            },
            "pre_blend": {**data["pre_blend"], "enabled": True, "fps": 1200, "frames": 5},
            "blend": {
                **data["blend"],
                "weighting": "gaussian",
                "amount": 1.4,
                "custom_weights": [1, 2, 3.5, 2, 1],
            },
            "masking": {
                **data["masking"],
                "areas": [{"x": 0.1, "y": 0.8, "width": 0.2, "height": 0.15, "name": "Ammo"}],
                "mask_image": r"C:\Users\someone\hud.png",
            },
            "sharpening": {**data["sharpening"], "enabled": True, "strength": 0.4},
        }
    )


def _shared(settings: MotionadeSettings) -> dict[str, object]:
    expected = settings.to_dict()
    expected["masking"]["mask_image"] = ""
    return expected


def test_a_code_reads_back_as_the_same_settings() -> None:
    name, settings = read_motionade(settings_code(_tuned(), "CS2 montage"))
    assert name == "CS2 montage"
    assert settings.to_dict() == _shared(_tuned())


def test_a_code_is_one_word_with_the_name_readable_in_it() -> None:
    code = settings_code(_tuned(), "CS2 montage")
    assert code.startswith("TuckCS2MontageM1")
    assert not UNSAFE.search(code)
    # the default profile is a short code, since only differences from the baseline go in
    assert len(settings_code(MotionadeSettings(), "Motionade - Quality 18")) < 32


def test_a_code_never_carries_a_file_path() -> None:
    _, settings = read_motionade(settings_code(_tuned(), "CS2 montage"))
    # a mask picture's path says where someone keeps their files
    assert settings.masking.mask_image == ""


@pytest.mark.parametrize(
    ("name", "back"),
    [
        ("Motionade - Quality 18", "Motionade Quality 18"),
        ("my_cfg x264 preset", "my cfg x264 preset"),
        ("Settings M1 for M2", "Settings M1 for M2"),
        ("Łukasz 1800fps", "Łukasz 1800fps"),
        ("4K Upscale", "4K Upscale"),
        ("1440p Upscale", "1440p Upscale"),
        ("Discord Free - 20MB", "Discord Free 20MB"),
        ("YouTube 1440p", "YouTube 1440p"),
        ("iPhone 15 Pro", "iPhone 15 Pro"),
        ("", ""),
    ],
)
def test_any_name_makes_a_word_that_reads_back(name: str, back: str) -> None:
    code = settings_code(_tuned(), name)
    assert not UNSAFE.search(code)
    read_name, settings = read_motionade(code)
    assert read_name == back
    assert settings.to_dict() == _shared(_tuned())


def test_a_long_name_is_cut_at_a_whole_word() -> None:
    code = settings_code(
        MotionadeSettings(), "Overwatch flicks with a lot of motion blur for the montage"
    )
    name, _ = read_motionade(code)
    # the next word, The, would pass 40 letters
    assert name == "Overwatch flicks with a lot of motion blur for"


def test_a_code_is_found_inside_a_pasted_message() -> None:
    code = settings_code(_tuned(), "CS2 montage")
    name, _ = read_motionade(f"Tuck is great, try my settings:\n> {code}\nlet me know")
    assert name == "CS2 montage"


@pytest.mark.parametrize("damage", ["change", "name", "cut", "extra"])
def test_a_damaged_code_is_refused_rather_than_read_wrong(damage: str) -> None:
    code = settings_code(_tuned(), "CS2 montage")
    if damage == "change":
        code = code[:-6] + ("2" if code[-6] != "2" else "3") + code[-5:]
    elif damage == "name":
        code = code.replace("Montage", "Montaje")
    elif damage == "cut":
        code = code[:-8]
    else:
        code += "9"
    with pytest.raises(ValueError, match=re.escape(DAMAGED)):
        read_motionade(code)


def test_other_text_and_newer_codes_say_why(monkeypatch) -> None:
    import tuck.settings_code as codes

    with pytest.raises(ValueError, match=re.escape(NOT_A_CODE)):
        read_code("[interpolation]\nfps: 1200 and Tuck is nice")
    monkeypatch.setattr(codes, "VERSION", 2)
    later = settings_code(_tuned(), "CS2 montage")
    monkeypatch.setattr(codes, "VERSION", 1)
    # its check passes with its own marker, so it isn't taken for a damaged code
    with pytest.raises(ValueError, match=re.escape(NEWER)):
        read_code(later)


def test_old_codes_keep_their_meaning_when_defaults_change() -> None:
    # codes hold differences from a fixed baseline, so a code of every baseline value is the
    # baseline whatever MotionadeSettings() becomes later
    _, settings = read_motionade(
        settings_code(MotionadeSettings.from_dict(MOTIONADE_BASELINE_V1), "Base")
    )
    assert settings.to_dict() == MOTIONADE_BASELINE_V1


def _compress(**changes: object) -> Profile:
    base = Profile(name="x").to_dict()
    return Profile.from_dict(
        {
            **base,
            "profile_id": "mine",
            "name": "Discord 10 MB",
            "target_size_bytes": 10 * 1024 * 1024,
            "video_encoder": "h264_nvenc",
            "preset": "p6",
            "keep_audio": True,
            "frame_blending": {**base["frame_blending"], "enabled": True, "curve": "gaussian"},
            **changes,
        }
    )


def _profile_without_id(profile: Profile) -> dict[str, object]:
    data = profile.to_dict()
    for key in ("profile_id", "name", "schema_version"):
        data.pop(key)
    return data


def test_a_compress_code_reads_back_as_the_same_export_settings() -> None:
    code = profile_code(_compress(), "Discord 10 MB")
    assert code.startswith("TuckDiscord10MBC1") and not UNSAFE.search(code)
    assert len(code) < 48
    shared = read_code(code)
    assert (shared.task, shared.name, shared.changes) == ("compression", "Discord 10 MB", ())
    assert shared.settings == _profile_without_id(_compress())


def test_an_upscale_code_is_an_upscale_code() -> None:
    upscale = _compress(
        workflow="upscale",
        video_encoder="libx264",
        preset="slow",
        rate_control_method="crf",
        crf=18,
        two_pass=False,
    )
    shared = read_code(profile_code(upscale, "4K YouTube"))
    assert shared.task == "upscale"
    assert shared.settings == _profile_without_id(upscale)


def test_a_lut_travels_by_name_and_stays_off() -> None:
    path = "C:\\Users\\someone\\LUTs\\Kodak 2383.cube"
    lut = {"enabled": True, "strength": 0.8, "path": path, "name": "Kodak 2383"}
    code = profile_code(_compress(lut=lut), "Film")
    shared = read_code(code)
    assert shared.settings["lut"] == {"enabled": False, "strength": 0.8, "path": "", "name": ""}
    assert shared.changes == ("Uses the LUT Kodak 2383, which isn't in the code.",)


def test_a_task_letter_in_the_name_finds_the_right_split() -> None:
    shared = read_code(profile_code(_compress(), "C1 grind U2 M1"))
    assert (shared.task, shared.name) == ("compression", "C1 grind U2 M1")


def test_the_bridge_makes_a_code_and_reads_it_back_for_the_page(tmp_path, monkeypatch) -> None:
    import tuck.settings as settings_mod
    from tuck.bridge import BridgeAPI

    for name in ("_config_dir", "_data_dir", "_cache_dir"):
        monkeypatch.setattr(settings_mod, name, lambda: tmp_path)
    api = BridgeAPI()

    made = api.settings_code("motionade", _tuned().to_dict(), "CS2 montage")
    assert made["ok"]
    answer = api.import_settings_code(f"here: {made['code']}")
    assert answer["ok"] and answer["source"] == "code" and answer["task"] == "motionade"
    assert answer["file"] == "CS2 montage" and answer["changes"] == []
    assert MotionadeSettings.from_dict(answer["settings"]).interpolation.fps == 1800

    # the page sends the profile the card would save
    page_profile = {
        "name": "Discord 10 MB",
        "workflow": "compression",
        "target_size_mb": 10,
        "video_encoder": "h264_nvenc",
        "preset": "p6",
        "rate_control_method": "cbr",
        "two_pass": False,
        "keep_audio": True,
    }
    made = api.settings_code("compression", page_profile, "Discord 10 MB")
    answer = api.import_settings_code(made["code"])
    assert answer["task"] == "compression" and answer["file"] == "Discord 10 MB"
    assert answer["settings"]["video_encoder"] == "h264_nvenc"
    assert answer["settings"]["target_size_bytes"] == 10 * 1024 * 1024

    # settings the page sends are untrusted like any other bridge payload
    refused = {"ok": False, "error": "These settings can't be shared."}
    assert api.settings_code("motionade", {"schema_version": 1, "blend": "x"}, "Bad") == refused
    assert api.settings_code("upscale", page_profile, "Wrong task") == refused
    assert api.settings_code("join", page_profile, "No such task") == refused
    assert api.import_settings_code("TuckBadM1abc") == {"ok": False, "error": DAMAGED}
    nameless = api.import_settings_code(settings_code(MotionadeSettings(), ""))
    assert nameless["file"] == "Shared settings"


def test_a_saved_profile_gives_its_code_under_its_own_name(tmp_path, monkeypatch) -> None:
    import tuck.settings as settings_mod
    from tuck.bridge import BridgeAPI

    for name in ("_config_dir", "_data_dir", "_cache_dir"):
        monkeypatch.setattr(settings_mod, name, lambda: tmp_path)
    api = BridgeAPI()
    created = api.create_profile(
        {
            "name": "Discord 10 MB",
            "workflow": "compression",
            "target_size_mb": 10,
            "video_encoder": "h264_nvenc",
            "preset": "p6",
            "rate_control_method": "cbr",
            "two_pass": False,
        }
    )
    assert created["ok"]
    made = api.profile_settings_code(created["profile_id"])
    assert made["ok"] and made["code"].startswith("TuckDiscord10MBC1")
    shared = read_code(made["code"])
    assert shared.settings["video_encoder"] == "h264_nvenc"
    assert api.profile_settings_code("gone") == {
        "ok": False,
        "error": "That profile is gone. Reopen Settings and try again.",
    }


@pytest.mark.parametrize(
    "mangle",
    [
        lambda c: c[:10] + "\u200b" + c[10:],
        lambda c: c[:9] + "\n" + c[9:],
        lambda c: c[:24] + "\n" + c[24:],
        lambda c: c[:24] + " " + c[24:],
        lambda c: f"||{c}||",
        lambda c: f"https://tuck.video/s/{c}",
    ],
    ids=[
        "invisible character",
        "wrapped in the name",
        "wrapped",
        "space where it wrapped",
        "spoiler",
        "link",
    ],
)
def test_what_chat_apps_do_to_a_code_doesnt_stop_it(mangle) -> None:
    code = profile_code(_compress(), "YouTube 1440p")
    assert read_code(mangle(code)).name == "YouTube 1440p"


def test_any_name_comes_back_even_forty_one_letter_words() -> None:
    # the most a name can need to put its spaces and lowercase words back
    name = " ".join("abcdefghijklmnopqrstuvwxyzabcdefghijklmn")
    assert read_code(profile_code(_compress(), name)).name == name


def test_a_name_the_capitals_already_spell_costs_nothing() -> None:
    plain = profile_code(_compress(), "Valorant Clips")
    shaped = profile_code(_compress(), "valorant clips")
    # the second has to say its words start lowercase; the first says nothing extra
    assert len(shaped) > len(plain)
    assert read_code(plain).name == "Valorant Clips"


def _api(tmp_path, monkeypatch):
    import tuck.settings as settings_mod
    from tuck.bridge import BridgeAPI

    for name in ("_config_dir", "_data_dir", "_cache_dir"):
        monkeypatch.setattr(settings_mod, name, lambda: tmp_path)
    # each test starts from its own empty data folder, not another test's profiles
    monkeypatch.setattr(settings_mod, "_settings_manager", None)
    return BridgeAPI()


def test_a_pasted_code_becomes_a_profile_of_its_own(tmp_path, monkeypatch) -> None:
    api = _api(tmp_path, monkeypatch)
    code = profile_code(_compress(), "Valorant clips")
    added = api.add_settings_code(f"try this {code}", "")
    assert added["ok"] and added["added"] and added["task"] == "compression"
    profile = next(p for p in api._settings.get_profiles() if p.profile_id == added["profile_id"])
    assert profile.name == "Valorant clips" and profile.video_encoder == "h264_nvenc"


def test_a_code_for_a_profile_you_have_selects_yours(tmp_path, monkeypatch) -> None:
    api = _api(tmp_path, monkeypatch)
    first = api.add_settings_code(profile_code(_compress(), "Valorant clips"), "")
    count = len(api._settings.get_profiles())
    again = api.add_settings_code(profile_code(_compress(), "Valorant clips"), "")
    assert again == {**first, "added": False}
    assert len(api._settings.get_profiles()) == count


def test_a_taken_name_gets_the_next_number(tmp_path, monkeypatch) -> None:
    api = _api(tmp_path, monkeypatch)
    api.add_settings_code(profile_code(_compress(), "CS2 Montage"), "")
    other = api.add_settings_code(
        profile_code(_compress(target_size_bytes=8 * 1024 * 1024), "CS2 Montage"), ""
    )
    third = api.add_settings_code(
        profile_code(_compress(target_size_bytes=9 * 1024 * 1024), "CS2 Montage"), ""
    )
    assert (other["name"], third["name"]) == ("CS2 Montage 2", "CS2 Montage 3")


def test_a_damaged_code_adds_nothing(tmp_path, monkeypatch) -> None:
    api = _api(tmp_path, monkeypatch)
    count = len(api._settings.get_profiles())
    code = profile_code(_compress(), "Valorant clips")
    damaged = code[:-4] + ("2" if code[-4] != "2" else "3") + code[-3:]
    assert api.add_settings_code(damaged, "") == {"ok": False, "error": DAMAGED}
    assert len(api._settings.get_profiles()) == count


def test_a_motionade_code_keeps_the_export_settings_in_use(tmp_path, monkeypatch) -> None:
    api = _api(tmp_path, monkeypatch)
    base = next(p for p in api._settings.get_profiles() if p.is_motionade)
    added = api.add_settings_code(settings_code(_tuned(), "Smooth 1800"), base.profile_id)
    assert added["ok"] and added["task"] == "motionade"
    profile = next(p for p in api._settings.get_profiles() if p.profile_id == added["profile_id"])
    assert (
        profile.is_motionade
        and profile.cq == base.cq
        and profile.video_encoder == base.video_encoder
    )
    assert profile.motionade is not None and profile.motionade.interpolation.fps == 1800
