from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

import tuck.free_space as free_space
from tuck.bridge import BridgeAPI
from tuck.free_space import (
    ESTIMATE_MARGIN,
    LowSpace,
    check_space,
    drive_name,
    expected_sizes,
    requested_estimate,
)
from tuck.models import (
    EncodePlan,
    GifSettings,
    Segment,
    estimate_size_from_bitrate,
)
from tuck.models.encoding_policy import RCM_CBR, RCM_CRF, WORKFLOW_UPSCALE
from tuck.sidecar.handlers import dispatch
from tuck.sidecar.protocol import Request

GB = 1024**3


@pytest.fixture(autouse=True)
def isolated_settings(tmp_path, monkeypatch):
    import tuck.settings as settings

    monkeypatch.setattr(settings, "_settings_manager", None)
    monkeypatch.setattr(settings, "_storage_root", tmp_path / "storage")


def free_bytes(monkeypatch, free: int) -> list[Path]:
    """Every drive reports this much free space; the folders asked are recorded."""
    asked: list[Path] = []

    def usage(path):
        asked.append(Path(path))
        return SimpleNamespace(total=free * 4, used=free * 3, free=free)

    monkeypatch.setattr(free_space.shutil, "disk_usage", usage)
    return asked


def size_plan(folder: Path, size: int) -> EncodePlan:
    return EncodePlan(source="in.mp4", output=str(folder / "out.mp4"), estimated_size=size)


def test_each_goal_counts_the_size_tuck_already_knows(tmp_path):
    output = str(tmp_path / "out.mp4")
    assert expected_sizes(size_plan(tmp_path, 2 * GB)) == (2 * GB, 2 * GB)

    upscale = EncodePlan(
        source="in.mp4",
        output=output,
        workflow=WORKFLOW_UPSCALE,
        rate_control_method=RCM_CBR,
        video_bitrate=40_000_000,
        audio_bitrate=192_000,
        segments=[Segment(0, 30), Segment(40, 70)],
    )
    upscale_size = estimate_size_from_bitrate(60, 40_000_000, 192_000)
    assert expected_sizes(upscale) == (upscale_size, upscale_size)

    quality = EncodePlan(source="in.mp4", output=output, rate_control_method=RCM_CRF)
    # the estimate can be well off, so it counts larger; with none, Tuck can't tell
    assert expected_sizes(quality, 1 * GB) == (GB, int(GB * ESTIMATE_MARGIN))
    assert expected_sizes(quality) is None

    gif = EncodePlan(source="in.mp4", output=output, gif=GifSettings(), estimated_size=GB)
    assert expected_sizes(gif) is None


def test_only_a_plain_positive_size_from_the_page_is_an_estimate():
    assert requested_estimate({"expected_size_bytes": 5_000_000}) == 5_000_000
    for value in (True, 0, -1, 1.5e9, "5000000", 1 << 60, None):
        assert requested_estimate({"expected_size_bytes": value}) is None
    assert requested_estimate({}) is None


def test_an_export_that_fits_is_not_asked_about(tmp_path, monkeypatch):
    free_bytes(monkeypatch, 3 * GB)

    assert check_space([(size_plan(tmp_path, 2 * GB), None)], []) is None


def test_an_export_bigger_than_the_free_space_names_the_drive_and_both_sizes(tmp_path, monkeypatch):
    asked = free_bytes(monkeypatch, 1 * GB)
    # the export's subfolder is made when it starts, so its parent is asked
    plan = size_plan(tmp_path / "Tuck exports", 2 * GB)

    low = check_space([(plan, None)], [])

    assert low == LowSpace(
        drive=drive_name(tmp_path),
        folder=str(tmp_path),
        needed_bytes=2 * GB,
        likely_bytes=2 * GB,
        free_bytes=1 * GB,
        waiting_bytes=0,
        exports=1,
    )
    assert asked == [tmp_path]


def test_exports_waiting_for_the_drive_count_for_what_they_still_have_to_write(
    tmp_path, monkeypatch
):
    free_bytes(monkeypatch, 4 * GB)
    # half written, so it still needs 1 GB of its 2 GB
    running = (size_plan(tmp_path, 2 * GB), 50.0)
    waiting = (size_plan(tmp_path, 2 * GB), 0.0)
    unknown = (
        EncodePlan(source="in.mp4", output=str(tmp_path / "q.mp4"), rate_control_method=RCM_CRF),
        0.0,
    )

    assert check_space([(size_plan(tmp_path, 2 * GB), None)], [running, unknown]) is None
    low = check_space([(size_plan(tmp_path, 2 * GB), None)], [running, waiting, unknown])

    assert low is not None
    assert (low.needed_bytes, low.waiting_bytes, low.free_bytes) == (2 * GB, 3 * GB, 4 * GB)


def test_a_batch_is_counted_together(tmp_path, monkeypatch):
    free_bytes(monkeypatch, 5 * GB)
    batch = [(size_plan(tmp_path, 2 * GB), None) for _ in range(3)]

    low = check_space(batch, [])

    assert low is not None
    assert (low.needed_bytes, low.exports) == (6 * GB, 3)


def test_exports_without_a_known_size_are_never_asked_about(tmp_path, monkeypatch):
    asked = free_bytes(monkeypatch, 0)
    quality = EncodePlan(
        source="in.mp4", output=str(tmp_path / "out.mp4"), rate_control_method=RCM_CRF
    )

    assert check_space([(quality, None)], []) is None
    assert asked == []


def test_a_drive_that_cannot_be_asked_never_stops_the_export(tmp_path, monkeypatch):
    def broken(path):
        raise OSError("device not ready")

    monkeypatch.setattr(free_space.shutil, "disk_usage", broken)

    assert check_space([(size_plan(tmp_path, 2 * GB), None)], []) is None


@pytest.mark.skipif(os.name != "nt", reason="Windows drive names")
def test_windows_drives_are_named_without_the_long_path_prefix():
    assert drive_name(Path("C:/Videos")) == "C:"
    assert drive_name(Path("\\\\?\\D:\\Videos")) == "D:"
    assert drive_name(Path("\\\\?\\UNC\\nas\\clips\\Videos")) == "\\\\nas\\clips"
    assert drive_name(Path("\\\\nas\\clips\\Videos")) == "\\\\nas\\clips"


@pytest.mark.skipif(os.name == "nt", reason="Linux mount points")
def test_the_root_drive_has_no_short_name_and_others_go_by_their_mount_point(tmp_path):
    assert drive_name(Path("/")) == ""
    mount = tmp_path
    while not os.path.ismount(mount):
        mount = mount.parent
    assert drive_name(tmp_path) == ("" if mount == mount.parent else str(mount))


def bridge_with_plan(
    tmp_path, monkeypatch, plan: EncodePlan
) -> tuple[BridgeAPI, dict[str, object]]:
    source = tmp_path / "in.mp4"
    source.write_bytes(b"video")
    api = BridgeAPI()
    # planning needs a real video; the space check only needs the plan it makes
    monkeypatch.setattr(api, "_build_plan", lambda *args, **kwargs: plan)
    queued: list[EncodePlan] = []
    monkeypatch.setattr(
        api._queue,
        "enqueue",
        lambda plan, **kwargs: queued.append(plan) or SimpleNamespace(id=f"item-{len(queued)}"),
    )
    return api, {"source": str(source), "queued": queued}


def test_adding_an_export_that_wont_fit_asks_first_and_queues_nothing(tmp_path, monkeypatch):
    free_bytes(monkeypatch, 1 * GB)
    api, request = bridge_with_plan(tmp_path, monkeypatch, size_plan(tmp_path, 2 * GB))
    queued = request.pop("queued")

    response = api.enqueue_with_options(request)

    assert response["ok"] is False
    assert response["code"] == "low_space"
    assert response["space"]["needed_bytes"] == 2 * GB
    assert response["space"]["free_bytes"] == 1 * GB
    assert queued == []

    # Export anyway sends it again with the person's answer
    assert api.enqueue_with_options({**request, "allow_low_space": True})["ok"] is True
    assert len(queued) == 1


def test_a_quality_export_is_checked_with_the_estimate_the_page_sent(tmp_path, monkeypatch):
    free_bytes(monkeypatch, 1 * GB)
    quality = EncodePlan(
        source="in.mp4", output=str(tmp_path / "out.mp4"), rate_control_method=RCM_CRF
    )
    api, request = bridge_with_plan(tmp_path, monkeypatch, quality)
    request.pop("queued")

    assert api.enqueue_with_options(request)["ok"] is True
    refused = api.enqueue_with_options({**request, "expected_size_bytes": GB})
    assert refused["code"] == "low_space"
    assert refused["space"]["needed_bytes"] == int(GB * ESTIMATE_MARGIN)
    assert refused["space"]["likely_bytes"] == GB


def test_compress_all_asks_once_for_the_whole_batch_before_adding_any(tmp_path, monkeypatch):
    free_bytes(monkeypatch, 3 * GB)
    api, request = bridge_with_plan(tmp_path, monkeypatch, size_plan(tmp_path, 2 * GB))
    queued = request.pop("queued")

    response = api.enqueue_batch([dict(request), dict(request)])

    assert response["code"] == "low_space"
    assert (response["space"]["needed_bytes"], response["space"]["exports"]) == (4 * GB, 2)
    assert queued == []

    answered = [{**request, "allow_low_space": True}, {**request, "allow_low_space": True}]
    assert api.enqueue_batch(answered)["count"] == 2


def test_the_sidecar_hands_the_page_the_code_and_the_sizes():
    space = LowSpace(
        drive="C:",
        folder="C:\\Videos",
        needed_bytes=2 * GB,
        likely_bytes=2 * GB,
        free_bytes=GB,
        waiting_bytes=0,
        exports=1,
    ).to_dict()

    class FullDriveApi:
        def enqueue_with_options(
            self, request: dict[str, object], work: object = None
        ) -> dict[str, object]:
            return {
                "ok": False,
                "code": "low_space",
                "error": "Not enough space on C:",
                "space": space,
            }

    response = dispatch(
        FullDriveApi(),
        Request(
            request_id="request-1",
            method="enqueue_with_options",
            params={"request": {"source": "C:/in.mp4"}},
        ),
    )

    assert response.ok is False
    assert response.error is not None
    assert response.error.code == "LOW_SPACE"
    assert response.error.message == "Not enough space on C:"
    assert response.error.details["space"] == space
