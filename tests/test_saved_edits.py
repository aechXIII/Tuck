"""Each video's edits kept between runs: the store, the bridge and the sidecar's checks."""

from __future__ import annotations

import os
import time

import pytest

from tuck import saved_edits
from tuck.bridge import BridgeAPI
from tuck.sidecar.handlers import dispatch
from tuck.sidecar.protocol import Request

EDITS = {"version": 1, "segments": [{"start": 1, "end": 4}], "markers": [2.5]}


@pytest.fixture(autouse=True)
def isolated_settings(tmp_path, monkeypatch):
    import tuck.settings as settings

    monkeypatch.setattr(settings, "_settings_manager", None)
    monkeypatch.setattr(settings, "_storage_root", tmp_path)
    saved_edits._pruned.clear()


@pytest.fixture
def video(tmp_path):
    path = tmp_path / "Replay.mp4"
    path.write_bytes(b"video")
    return path


def test_edits_come_back_for_the_same_file(tmp_path, video):
    folder = tmp_path / "edits"
    saved_edits.save(str(video), EDITS, folder)
    assert saved_edits.load(str(video), folder) == EDITS
    # the name's case doesn't matter where the file system ignores it
    if os.name == "nt":
        assert saved_edits.load(str(video).upper(), folder) == EDITS


def test_a_changed_file_starts_fresh_and_loses_its_old_entry(tmp_path, video):
    folder = tmp_path / "edits"
    saved_edits.save(str(video), EDITS, folder)
    video.write_bytes(b"a re-recorded video")
    assert saved_edits.load(str(video), folder) is None
    assert not list(folder.glob("*.json"))


def test_a_newer_tucks_entry_is_left_alone(tmp_path, video):
    folder = tmp_path / "edits"
    saved_edits.save(str(video), EDITS, folder)
    entry = next(folder.glob("*.json"))
    entry.write_text(entry.read_text(encoding="utf-8").replace('"schema":1', '"schema":2'), "utf-8")
    assert saved_edits.load(str(video), folder) is None
    assert entry.exists()


def test_none_forgets_and_bad_edits_are_refused(tmp_path, video):
    folder = tmp_path / "edits"
    saved_edits.save(str(video), EDITS, folder)
    saved_edits.save(str(video), None, folder)
    assert saved_edits.load(str(video), folder) is None
    with pytest.raises(ValueError, match="object"):
        saved_edits.save(str(video), ["not", "an", "object"], folder)
    with pytest.raises(ValueError, match="too large"):
        saved_edits.save(str(video), {"markers": [0.5] * 200_000}, folder)
    # a file that is gone has nothing to keep
    saved_edits.save(str(video.with_name("gone.mp4")), EDITS, folder)
    assert not list(folder.glob("*.json"))


def test_entries_unused_for_months_are_removed(tmp_path, video):
    folder = tmp_path / "edits"
    saved_edits.save(str(video), EDITS, folder)
    old = next(folder.glob("*.json"))
    months = time.time() - (saved_edits.MAX_AGE_DAYS + 1) * 86_400
    os.utime(old, (months, months))
    saved_edits._pruned.clear()
    assert saved_edits.load(str(video), folder) is None
    assert not old.exists()


def test_the_bridge_keeps_edits_only_while_the_setting_is_on(video):
    api = BridgeAPI()
    assert api.get_settings()["remember_edits"] is True
    assert api.save_edits(str(video), EDITS) == {"ok": True}
    assert api.load_saved_edits(str(video)) == {"ok": True, "edits": EDITS}
    assert api.save_settings({"remember_edits": False})["ok"] is True
    assert api.load_saved_edits(str(video)) == {"ok": True, "edits": None}
    assert api.save_settings({"remember_edits": True})["ok"] is True
    assert api.clear_saved_edits(str(video)) == {"ok": True}
    assert api.load_saved_edits(str(video)) == {"ok": True, "edits": None}


class _Api:
    def __init__(self) -> None:
        self.calls: list[tuple[str, object]] = []

    def save_edits(self, path: str, edits: object) -> dict[str, object]:
        self.calls.append(("save_edits", (path, edits)))
        return {"ok": True}


def _request(params: dict[str, object]) -> Request:
    return Request(request_id="edits", method="save_edits", params=params)


def test_the_sidecar_takes_an_object_or_null_and_nothing_else():
    api = _Api()
    assert dispatch(api, _request({"path": "C:/a.mp4", "edits": EDITS})).ok
    assert dispatch(api, _request({"path": "C:/a.mp4", "edits": None})).ok
    assert not dispatch(api, _request({"path": "C:/a.mp4", "edits": [1]})).ok
    assert not dispatch(api, _request({"path": "C:/a.mp4"})).ok
    assert api.calls == [("save_edits", ("C:/a.mp4", EDITS)), ("save_edits", ("C:/a.mp4", None))]
