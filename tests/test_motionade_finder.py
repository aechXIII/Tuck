from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tuck.motionade.finder import (
    Places,
    Shortcut,
    ShortcutFolder,
    find_settings,
    smoothie_run,
)

RECIPE = """[interpolation]
enabled: yes
fps: 1200

[frame blending]
enabled: yes
fps: 60
intensity: 1
weighting: equal
"""

windows_only = pytest.mark.skipif(
    sys.platform != "win32", reason="smoothie's shortcuts are a Windows thing"
)

BLUR = """[blur v2.45]

- blur
blur: true
blur amount: 1
blur output fps: 60
blur weighting: equal

- interpolation
interpolate: true
interpolated fps: 1200
"""


@windows_only
def test_a_shortcut_names_the_recipe_smoothie_runs_with():
    exe, recipe = smoothie_run(
        Shortcut(
            r"H:\smoothie-rs\bin\smoothie-rs.exe",
            r'--tui --recipe "H:\smoothie-rs\recipes\cs vegas.ini" -i',
            r"H:\smoothie-rs\bin",
        )
    ) or (None, None)
    assert exe == Path(r"H:\smoothie-rs\bin\smoothie-rs.exe")
    assert recipe == Path(r"H:\smoothie-rs\recipes\cs vegas.ini")


@windows_only
def test_a_shortcut_through_cmd_still_finds_smoothie():
    run = smoothie_run(
        Shortcut(
            r"C:\Windows\System32\cmd.exe",
            r'/d /k H:\smoothie-rs\bin\smoothie-rs.exe --tui --recipe "H:\r\ow.ini" -i',
            "",
        )
    )
    assert run == (Path(r"H:\smoothie-rs\bin\smoothie-rs.exe"), Path(r"H:\r\ow.ini"))


def test_other_shortcuts_and_shortcuts_without_a_recipe():
    assert smoothie_run(Shortcut(r"C:\blur\blur-gui.exe", "", "")) is None
    assert smoothie_run(Shortcut(r"C:\Windows\System32\cmd.exe", "/k dir", "")) is None
    run = smoothie_run(Shortcut(r"H:\s\bin\smoothie-rs.exe", "--tui -i", ""))
    assert run == (Path(r"H:\s\bin\smoothie-rs.exe"), None)


def test_a_bare_recipe_name_is_found_where_it_starts_or_in_smoothies_folder(tmp_path):
    root = tmp_path / "smoothie-rs"
    (root / "bin").mkdir(parents=True)
    (root / "mine.ini").write_text(RECIPE, encoding="utf-8")
    exe = str(root / "bin" / "smoothie-rs.exe")
    run = smoothie_run(Shortcut(exe, "--recipe=mine.ini", str(root / "bin")))
    assert run == (Path(exe), root / "mine.ini")


def _computer(tmp_path: Path) -> Places:
    root = tmp_path / "smoothie-rs"
    (root / "bin").mkdir(parents=True)
    (root / "recipes").mkdir()
    (root / "recipes" / "cs.ini").write_text(RECIPE, encoding="utf-8")
    (root / "recipe.ini").write_text(RECIPE, encoding="utf-8")
    # smoothie's own files and other notes aren't recipes
    (root / "defaults.ini").write_text(RECIPE, encoding="utf-8")
    (root / "encoding_presets.ini").write_text("[h264]\nx: y\n", encoding="utf-8")
    (root / "notes.ini").write_text("[general]\nname: notes\n", encoding="utf-8")
    send_to = tmp_path / "SendTo"
    send_to.mkdir()
    shortcuts = {
        send_to / "Smoothie CS.lnk": Shortcut(
            str(root / "bin" / "smoothie-rs.exe"), f'--recipe "{root / "recipes" / "cs.ini"}"', ""
        ),
        # the default recipe through a shortcut is listed by the shortcut's name only
        send_to / "Smoothie.lnk": Shortcut(
            str(root / "bin" / "smoothie-rs.exe"), f'--recipe "{root / "recipe.ini"}"', ""
        ),
        send_to / "Gone.lnk": Shortcut(
            str(root / "bin" / "smoothie-rs.exe"), f'--recipe "{root / "gone.ini"}"', ""
        ),
        send_to / "Notepad.lnk": Shortcut(r"C:\Windows\notepad.exe", "", ""),
    }
    for path in shortcuts:
        path.write_bytes(b"shortcut " + ("smoothie" if "Notepad" not in path.name else "").encode())
    blur = tmp_path / "blur" / ".blur-config.cfg"
    blur.parent.mkdir()
    blur.write_text(BLUR, encoding="utf-8")
    return Places(
        shortcut_folders=[ShortcutFolder("Send To", send_to, recursive=False)],
        read_shortcut=shortcuts.get,
        blur_configs=[blur, tmp_path / "missing" / ".blur-config.cfg"],
    )


def test_find_lists_shortcuts_by_name_then_smoothies_folder_then_blur(tmp_path):
    found = find_settings(_computer(tmp_path))
    assert [(f.tool, f.name, f.where, f.path.name) for f in found] == [
        ("smoothie", "Smoothie CS", "Send To", "cs.ini"),
        ("smoothie", "Smoothie", "Send To", "recipe.ini"),
        ("blur", "blur", "blur's settings", ".blur-config.cfg"),
    ]


def test_smoothies_folder_is_found_through_its_shortcuts(tmp_path):
    places = _computer(tmp_path)
    (tmp_path / "smoothie-rs" / "aim.ini").write_text(RECIPE, encoding="utf-8")
    found = find_settings(places)
    assert ("aim", "smoothie's folder") in [(f.name, f.where) for f in found]


def test_a_file_of_the_other_tool_is_left_out(tmp_path):
    places = _computer(tmp_path)
    places.blur_configs[0].write_text(RECIPE, encoding="utf-8")
    assert [f.tool for f in find_settings(places)] == ["smoothie", "smoothie"]


@pytest.fixture
def api(tmp_path, monkeypatch):
    import tuck.bridge as bridge_mod
    import tuck.settings as settings_mod
    from tuck.bridge import BridgeAPI

    for name in ("_config_dir", "_data_dir", "_cache_dir"):
        monkeypatch.setattr(settings_mod, name, lambda: tmp_path / "data")
    # every BridgeAPI shares one settings manager, so another test's profiles would carry over
    monkeypatch.setattr(settings_mod, "_settings_manager", None)
    places = _computer(tmp_path)
    monkeypatch.setattr(bridge_mod, "default_places", lambda: places)
    return BridgeAPI()


def test_found_settings_become_motionade_profiles_with_the_export_settings_in_use(api):
    answer = api.find_motionade_settings()
    assert answer["ok"]
    first = answer["found"][0]
    assert (first["name"], first["file"], first["imported"]) == ("Smoothie CS", "cs.ini", False)
    base = next(p for p in api._settings.get_profiles() if p.is_motionade)

    added = api.add_motionade_profiles(
        [{"path": first["path"], "name": first["name"]}], base.profile_id
    )
    assert added["ok"]
    profile = next(
        p for p in api._settings.get_profiles() if p.profile_id == added["profile_ids"][0]
    )
    assert profile.name == "Smoothie CS" and profile.is_motionade
    assert (profile.video_encoder, profile.cq) == (base.video_encoder, base.cq)
    assert profile.motionade is not None and profile.motionade.interpolation.fps == 1200
    # a name that's a profile now is marked, so it isn't added twice
    assert api.find_motionade_settings()["found"][0]["imported"] is True


@pytest.mark.parametrize(
    "items",
    [
        [],
        "cs.ini",
        [{"path": "cs.ini"}],
        [{"path": "cs.ini", "name": "  "}],
        [{"path": "cs.ini", "name": "x", "extra": 1}],
    ],
)
def test_adding_refuses_anything_but_named_files(api, items):
    assert api.add_motionade_profiles(items, "") == {
        "ok": False,
        "error": "Expected files to import",
    }


def test_adding_reads_each_file_again(api, tmp_path):
    notes = tmp_path / "smoothie-rs" / "notes.ini"
    before = len(api._settings.get_profiles())
    answer = api.add_motionade_profiles([{"path": str(notes), "name": "Notes"}], "")
    assert answer == {"ok": False, "error": "notes.ini isn't a smoothie recipe or a blur config."}
    assert len(api._settings.get_profiles()) == before
