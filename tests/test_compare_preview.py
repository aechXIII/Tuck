from __future__ import annotations

import dataclasses
import subprocess
import threading
import time
from pathlib import Path

import pytest
from conftest import wait_until

from tuck.compare_preview import (
    COMPARE_SECONDS,
    ComparePreviews,
    compare_start,
    export_window,
    motionade_preview_seconds,
    piece_plan,
)
from tuck.encoding.runner import EncodeCancelled, FFmpegEngine
from tuck.models import (
    RC_EXPLICIT_BITRATE,
    RCM_CRF,
    EncodePlan,
    PlanRequest,
    Profile,
    Segment,
    VideoInfo,
)
from tuck.models.motionade import Blend, Interpolation, MotionadeSettings, OutputRate
from tuck.planner import plan as make_plan


def test_a_window_follows_kept_footage_across_a_cut():
    # the export runs the segments back to back, so 8 s in is 8 s into the first one
    segments = [Segment(0, 10), Segment(12, 20)]

    assert export_window(segments, 8, 3) == [Segment(8, 10), Segment(12, 13)]
    assert export_window(segments, 0, 3) == [Segment(0, 3)]


def test_a_window_of_a_placed_timeline_keeps_its_gap():
    # S1 plays 0 to 5, then 2 s of black, then S2 from 7
    segments = [Segment(5, 10, timeline_start=0), Segment(12, 20, timeline_start=7)]

    assert export_window(segments, 4, 5) == [
        Segment(9, 10, timeline_start=0),
        Segment(12, 14, timeline_start=3),
    ]


def test_the_piece_starts_early_enough_to_run_its_length_near_the_end():
    assert compare_start(10, 9) == 10 - COMPARE_SECONDS
    assert compare_start(10, 2) == 2
    assert compare_start(2, 1) == 0


def _plan(**overrides: object) -> EncodePlan:
    plan = EncodePlan(
        source="clip.mp4",
        output="clip_tucked.mp4",
        segments=[Segment(0, 30)],
        video_bitrate=2_400_000,
        target_size=10 * 1024 * 1024,
        audio_bitrate=128_000,
        rate_control_method="cbr",
    )
    return dataclasses.replace(plan, **overrides)


def test_a_size_piece_is_encoded_once_at_the_whole_exports_bitrate(tmp_path):
    piece = piece_plan(_plan(), [Segment(4, 7)], tmp_path / "piece.mp4")

    # filling the size would spend far more on three seconds than the export does
    assert (piece.rate_control, piece.video_bitrate) == (RC_EXPLICIT_BITRATE, 2_400_000)
    assert piece.segments == [Segment(4, 7)]
    assert (piece.audio_enabled, piece.audio_tracks, piece.segment_part) == (False, [], None)
    assert piece.output == str(tmp_path / "piece.mp4")


def test_a_quality_piece_keeps_its_level(tmp_path):
    quality = _plan(rate_control_method=RCM_CRF, crf=28, target_size=0)

    piece = piece_plan(quality, [Segment(4, 7)], tmp_path / "piece.mp4")

    assert (piece.rate_control, piece.rate_control_method, piece.crf) == (
        quality.rate_control,
        RCM_CRF,
        28,
    )


def _source(tmp_path: Path) -> Path:
    from tuck.media_tools import find_ffmpeg

    ffmpeg = find_ffmpeg()
    assert ffmpeg
    source = tmp_path / "moving.mp4"
    command = [ffmpeg, "-y", "-v", "error", "-f", "lavfi"]
    command += ["-i", "testsrc2=size=640x360:rate=30:duration=8", "-c:v", "libx264"]
    command += ["-preset", "ultrafast", "-pix_fmt", "yuv420p", str(source)]
    subprocess.run(
        command,
        check=True,
        timeout=60,
    )
    return source


@pytest.mark.usefixtures("skip_if_no_ffmpeg")
def test_a_real_piece_is_three_seconds_of_the_export(tmp_path):
    from tuck.probe import probe

    source = _source(tmp_path)
    profile = Profile(name="Small", two_pass=False, target_size_bytes=2 * 1024 * 1024)
    plan = make_plan(
        str(source),
        profile,
        output_dir=str(tmp_path),
        request=PlanRequest(source=str(source), segments=[Segment(0, 2), Segment(4, 8)]),
        source_info=probe(str(source)),
    )
    previews = ComparePreviews(lambda: tmp_path / "cache")

    preview = previews.make(plan, at=5.0)

    # 6 s of export, so a piece asked for at 5 s starts at 3
    assert (preview.start, preview.seconds) == (3.0, 3.0)
    assert (preview.width, preview.height) == (640, 360)
    info = probe(str(preview.path))
    assert info.duration == pytest.approx(3.0, abs=0.1)
    assert not info.has_audio
    assert preview.path.parent == tmp_path / "cache" / "compare-previews"


class _Engine(FFmpegEngine):
    """Writes a piece at once, or, when told to block, waits until it is canceled."""

    def __init__(self, started: threading.Event, block: bool) -> None:
        super().__init__()
        self.started = started
        self.block = block

    def encode(self, plan, on_progress=None):  # type: ignore[override]
        del on_progress
        self.started.set()
        if self.block:
            wait_until(self._cancel_event.is_set, timeout=5, what="cancel")
            raise EncodeCancelled("stopped")
        Path(plan.output).write_bytes(b"piece")
        return Path(plan.output)


def test_a_new_piece_stops_the_one_being_made(tmp_path):
    started = threading.Event()
    engines = iter([_Engine(started, block=True), _Engine(threading.Event(), block=False)])
    previews = ComparePreviews(lambda: tmp_path, engine_factory=lambda: next(engines))
    failures: list[BaseException] = []

    def first() -> None:
        try:
            previews.make(_plan(), at=0)
        except BaseException as exc:
            failures.append(exc)

    thread = threading.Thread(target=first)
    thread.start()
    assert started.wait(5)
    second = previews.make(_plan(), at=10)
    thread.join(5)

    assert len(failures) == 1 and isinstance(failures[0], EncodeCancelled)
    assert second.start == 10
    assert list((tmp_path / "compare-previews").glob("*.mp4")) == [second.path]


def test_the_bridge_waits_for_exports_and_reaches_the_page(tmp_path, monkeypatch):
    from tuck import settings as settings_mod
    from tuck.bridge import BridgeAPI
    from tuck.sidecar import handlers
    from tuck.sidecar.server import MEDIA_METHODS

    monkeypatch.setattr(settings_mod, "_config_dir", lambda: tmp_path)
    monkeypatch.setattr(settings_mod, "_data_dir", lambda: tmp_path)
    monkeypatch.setattr(settings_mod, "_cache_dir", lambda: tmp_path)
    api = BridgeAPI()
    api._settings.load()
    monkeypatch.setattr(api._queue, "snapshot", lambda: ([], object(), []))

    busy = api.make_compare_preview({"plan": {"source": "clip.mp4"}, "at": 0, "_request_id": 4})

    assert busy == {
        "ok": False,
        "code": "export_running",
        "error": "Tuck makes the preview once the exports finish.",
        "_request_id": 4,
    }
    assert api.cancel_compare_preview() == {"ok": True, "cancelled": False}
    assert api.compare_preview_progress() == {
        "ok": True,
        "piece": 0,
        "start": 0.0,
        "seconds": 0.0,
        "chunk_seconds": 0.0,
        "made": 0,
        "total": 0,
        "still_url": None,
        "chunks": [],
        "rendering": False,
    }
    assert api.stop_compare_preview() == {"ok": True, "cancelled": False}
    for method in (
        "make_compare_preview",
        "compare_preview_progress",
        "stop_compare_preview",
        "cancel_compare_preview",
    ):
        assert method in handlers._HANDLERS
    assert "make_compare_preview" in MEDIA_METHODS
    assert "cancel_compare_preview" not in MEDIA_METHODS
    # the count is asked for while the media workers are busy making the piece
    assert "compare_preview_progress" not in MEDIA_METHODS
    assert handlers._domain_code("make_compare_preview", None, "export_running") == "EXPORT_RUNNING"
    assert handlers._domain_code("make_compare_preview", None, "cancelled") == "CANCELLED"


@pytest.mark.parametrize("at", [None, True, -1, "3"])
def test_the_bridge_needs_a_place_in_the_export(tmp_path, monkeypatch, at):
    from tuck import settings as settings_mod
    from tuck.bridge import BridgeAPI

    monkeypatch.setattr(settings_mod, "_config_dir", lambda: tmp_path)
    monkeypatch.setattr(settings_mod, "_data_dir", lambda: tmp_path)
    monkeypatch.setattr(settings_mod, "_cache_dir", lambda: tmp_path)
    api = BridgeAPI()
    api._settings.load()
    monkeypatch.setattr(api._queue, "snapshot", lambda: ([], None, []))

    result = api.make_compare_preview({"plan": {"source": "clip.mp4"}, "at": at})

    assert result["ok"] is False and result["code"] == "failed"
    assert "where in the export" in str(result["error"])


def _motionade_plan() -> EncodePlan:
    info = VideoInfo(
        path="clip.mp4",
        duration=30,
        width=1920,
        height=1080,
        fps=60,
        video_codec="h264",
        pixel_format="yuv420p",
    )
    return dataclasses.replace(_plan(), motionade=MotionadeSettings(), source_info=info)


def _write_chunk(output: Path, index: int) -> None:
    (output.parent / f"quick-{index:03d}.mp4").write_bytes(b"picture")
    (output.parent / f"frames-{index:03d}.nut").write_bytes(b"lossless")


def _fake_engine(monkeypatch, make) -> None:
    monkeypatch.setattr("tuck.compare_preview.find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr("tuck.motionade.job.prepare_motionade", make)


def _finished(previews: ComparePreviews) -> None:
    wait_until(lambda: not previews.progress().rendering)


def test_motionade_previews_go_on_past_the_first_chunk(tmp_path, monkeypatch):
    seen = {}
    first_shown = threading.Event()

    def make(plan, output, _check, progress, ffmpeg, *, final_command, still):
        seen.update(plan=plan, output=output, command=final_command, still=still)
        (output.parent / "made-still.png").write_bytes(b"first")
        still.ready()
        _write_chunk(output, 0)
        _write_chunk(output, 1)
        progress(0.25)
        assert first_shown.wait(5)
        for index in range(2, 5):
            _write_chunk(output, index)
        progress(1.0)

    _fake_engine(monkeypatch, make)
    (tmp_path / "compare-previews" / ".compare-old").mkdir(parents=True)
    previews = ComparePreviews(lambda: tmp_path)

    first = previews.make(_motionade_plan(), 2.0, piece=7)

    assert first.path.name == "quick-000.mp4" and (first.start, first.seconds) == (2.0, 3.0)
    running = previews.progress()
    assert (running.piece, running.made, running.total) == (7, 225, 900)
    assert (running.start, running.seconds, running.chunk_seconds) == (2.0, 15.0, 3.0)
    assert running.rendering and [chunk.index for chunk in running.chunks] == [0]
    assert running.still is not None and running.still.read_bytes() == b"first"
    assert seen["still"].index == 0 and seen["plan"].audio_enabled is False
    assert "-segment_frames" in seen["command"] and seen["command"][-1] == str(seen["output"])
    assert seen["command"].count("pipe:0") == 1
    assert "libx264" in seen["command"] and "ffv1" in seen["command"]
    assert not (tmp_path / "compare-previews" / ".compare-old").exists()

    first_shown.set()
    _finished(previews)
    done = previews.progress()
    assert [(chunk.index, chunk.start) for chunk in done.chunks] == [
        (0, 2.0),
        (1, 5.0),
        (2, 8.0),
        (3, 11.0),
        (4, 14.0),
    ]


def test_stopping_keeps_what_is_ready_and_cancel_removes_it(tmp_path, monkeypatch):
    def make(_plan, output, check, progress, _ffmpeg, *, final_command, still):
        _write_chunk(output, 0)
        _write_chunk(output, 1)
        progress(0.25)
        while True:
            check()
            time.sleep(0.01)

    _fake_engine(monkeypatch, make)
    previews = ComparePreviews(lambda: tmp_path)
    first = previews.make(_motionade_plan(), 2.0)

    assert previews.stop_rendering() is True
    _finished(previews)
    assert first.path.exists() and len(previews.progress().chunks) == 1

    previews.cancel()
    assert list((tmp_path / "compare-previews").iterdir()) == []


def test_a_preview_nobody_is_watching_stops_by_itself(tmp_path, monkeypatch):
    def make(_plan, output, check, progress, _ffmpeg, *, final_command, still):
        _write_chunk(output, 0)
        _write_chunk(output, 1)
        progress(0.25)
        while True:
            check()
            time.sleep(0.01)

    _fake_engine(monkeypatch, make)
    monkeypatch.setattr("tuck.compare_preview.ABANDONED_SECONDS", 0.05)
    previews = ComparePreviews(lambda: tmp_path)
    previews.make(_motionade_plan(), 2.0)
    render = previews._render
    assert render is not None

    render._thread.join(5)

    assert not render._thread.is_alive()


def test_a_failure_before_the_first_chunk_reaches_the_page(tmp_path, monkeypatch):
    def make(*_args, **_kwargs):
        raise ValueError("The engine stopped")

    _fake_engine(monkeypatch, make)

    with pytest.raises(ValueError, match="The engine stopped"):
        ComparePreviews(lambda: tmp_path).make(_motionade_plan(), 2.0)


def test_the_picture_near_the_end_is_the_one_at_the_playhead(tmp_path, monkeypatch):
    seen = {}

    def make(plan, output, _check, _progress, _ffmpeg, *, final_command, still):
        seen.update(index=still.index, seconds=plan.effective_duration)
        _write_chunk(output, 0)

    _fake_engine(monkeypatch, make)

    # the preview starts at 27 to run its 3 s, so 29 is 2 s into it
    ComparePreviews(lambda: tmp_path).make(_motionade_plan(), 29.0)

    assert seen == {"index": 120, "seconds": 3.0}


def test_encoding_a_chunk_uses_its_frames_until_the_motion_changes(tmp_path, monkeypatch):
    made = []

    class Encoder(FFmpegEngine):
        def encode(self, plan, on_progress=None):  # type: ignore[override]
            made.append((self.motionade_frames, plan.effective_segments))
            Path(plan.output).write_bytes(b"encoded")
            return Path(plan.output)

    def make(_plan, output, _check, _progress, _ffmpeg, *, final_command, still):
        for index in range(5):
            _write_chunk(output, index)

    _fake_engine(monkeypatch, make)
    previews = ComparePreviews(lambda: tmp_path, engine_factory=Encoder)
    plan = _motionade_plan()
    previews.make(plan, 2.0)
    _finished(previews)

    encoded = previews.make(plan, 0, encoded=True, chunk=2)

    assert encoded.path.read_bytes() == b"encoded" and encoded.kept_with_render
    assert (encoded.start, encoded.seconds) == (8.0, 3.0)
    assert made[0][0].name == "frames-002.nut" and made[0][1] == [Segment(8.0, 11.0)]
    # a smaller size is the same frames
    previews.make(dataclasses.replace(plan, video_bitrate=500_000), 0, encoded=True, chunk=0)
    assert made[1][0].name == "frames-000.nut"
    # other motion settings aren't, and a chunk that isn't made can't be encoded
    other = dataclasses.replace(
        plan, motionade=MotionadeSettings(interpolation=Interpolation(fps=600))
    )
    with pytest.raises(EncodeCancelled):
        previews.make(other, 0, encoded=True, chunk=0)
    with pytest.raises(EncodeCancelled):
        previews.make(plan, 0, encoded=True, chunk=9)


@pytest.mark.parametrize(
    ("fps", "free", "seconds"),
    [
        (60, 10**12, 15.0),  # 1080p60 fits the whole length
        (240, 10**12, 9.0),  # 1080p240 is about 150 MB a second
        (60, 10**9, 12.0),  # half the free space is the limit
        (240, 10**6, 3.0),  # the first chunk is always made
    ],
)
def test_the_preview_length_keeps_its_frames_to_a_sensible_size(fps, free, seconds):
    plan = _motionade_plan()
    settings = MotionadeSettings(blend=Blend(rate=OutputRate(fps, 1)))
    plan = dataclasses.replace(plan, motionade=settings)

    assert motionade_preview_seconds(plan, 30.0, free) == seconds
    assert motionade_preview_seconds(plan, 2.0, free) == 2.0


def test_closing_tuck_stops_the_render_and_removes_its_frames(tmp_path, monkeypatch):
    def make(_plan, output, check, progress, _ffmpeg, *, final_command, still):
        _write_chunk(output, 0)
        _write_chunk(output, 1)
        progress(0.25)
        while True:
            check()
            time.sleep(0.01)

    _fake_engine(monkeypatch, make)
    previews = ComparePreviews(lambda: tmp_path)
    previews.make(_motionade_plan(), 2.0)
    render = previews._render
    assert render is not None

    previews.shut_down()

    assert not render._thread.is_alive()
    assert not (tmp_path / "compare-previews").exists()
