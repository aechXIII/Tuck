from __future__ import annotations

import json
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

import pytest

from tuck.models import EncodePlan, VideoInfo
from tuck.models.motionade import (
    Blend,
    Interpolation,
    MotionadeSettings,
    OutputRate,
    SvpStrings,
)
from tuck.motionade import job
from tuck.motionade.resources import GIB, MIB, MemorySnapshot, plan_resources
from tuck.motionade.strings import gpu_search, set_by, svp_options


def _vectors(interpolation: Interpolation) -> dict[str, object]:
    return svp_options(interpolation, Fraction(1200), gpu_queues=2, dedup=None)[1]


def test_speed_turns_gpu_search_on_for_medium_only():
    medium = Interpolation()
    assert gpu_search(medium) and _vectors(medium)["exact"] is False
    assert set_by(medium)["gpu_search"] == {"value": True, "by": "Speed"}
    for speed in ("fast", "faster", "fastest"):
        other = replace(medium, speed=speed)
        assert not gpu_search(other) and "exact" not in _vectors(other)
        assert set_by(other)["gpu_search"]["value"] is False
    assert not gpu_search(replace(medium, tuning="animation"))
    assert not gpu_search(replace(medium, gpu=False))


def test_a_set_gpu_search_wins_over_speed():
    assert not gpu_search(Interpolation(gpu_search=False))
    assert "exact" not in _vectors(Interpolation(gpu_search=False))
    assert gpu_search(Interpolation(speed="fast", gpu_search=True))
    assert not gpu_search(Interpolation(gpu=False, gpu_search=True))


def test_gpu_search_is_saved_only_when_set():
    assert "gpu_search" not in Interpolation().to_dict()
    saved = Interpolation(gpu_search=False).to_dict()
    assert saved["gpu_search"] is False
    assert Interpolation.from_dict(saved).gpu_search is False
    with pytest.raises(ValueError, match="GPU search"):
        Interpolation(gpu_search=1)  # type: ignore[arg-type]


def test_manual_strings_keep_their_own_search():
    manual = Interpolation(
        manual=SvpStrings(super="{gpu:1}", vectors="{refine:[{thsad:250}]}", smooth="{algo:13}")
    )
    assert "exact" not in _vectors(manual)


def test_the_gpu_search_keeps_more_video_memory_for_the_same_workers():
    snapshot = MemorySnapshot(64 * GIB, 64 * GIB, 16 * GIB)
    exact, gpu = (
        plan_resources(
            snapshot,
            2560,
            1440,
            2560 * 1440 * 3 // 2,
            Fraction(300),
            Fraction(60),
            1,
            refined_search=True,
            gpu_search=searched,
        )
        for searched in (False, True)
    )
    assert gpu.workers == exact.workers
    # a quarter of a GiB and an eighth per slot at 1440p, with the planner's margin
    extra = (256 + 128 * gpu.gpu_slots) * MIB * 5 / 4
    assert gpu.gpu_bytes - exact.gpu_bytes == pytest.approx(extra, abs=1)


def _vectors_sent(
    tmp_path: Path, monkeypatch, vram: int, platform: str = "win32", **interpolation: object
) -> dict[str, object]:
    source = tmp_path / "source.mp4"
    plan = EncodePlan(
        source=str(source),
        output=str(tmp_path / "output.mp4"),
        source_info=VideoInfo(
            path=str(source),
            duration=2,
            width=2560,
            height=1440,
            fps=300,
            video_codec="h264",
            pixel_format="yuv420p",
        ),
        motionade=MotionadeSettings(
            interpolation=Interpolation(**interpolation),  # type: ignore[arg-type]
            blend=Blend(rate=OutputRate(60)),
        ),
    )
    payloads: list[dict[str, object]] = []
    monkeypatch.setattr(job, "find_engine", lambda: (tmp_path / "engine", ""))
    monkeypatch.setattr(job, "source_origin_tick", lambda *_: 0)
    monkeypatch.setattr(job, "_direct_decode", lambda *_, **__: None)
    monkeypatch.setattr(
        job, "read_memory_snapshot", lambda **_: MemorySnapshot(64 * GIB, 64 * GIB, vram)
    )
    monkeypatch.setattr(job.sys, "platform", platform)
    # the render workers follow the core count; 16 cores, as on a desktop, make the search's
    # extra memory cost a worker on a 12 GiB card, where a 4-core runner would have room to spare
    monkeypatch.setattr("os.cpu_count", lambda: 16)

    def run_worker(payload_path, *_):
        payloads.append(json.loads(Path(payload_path).read_text(encoding="utf-8")))

    monkeypatch.setattr(job, "_run_worker", run_worker)
    job.prepare_motionade(plan, tmp_path / "frames.nut", lambda: None, lambda _: None, "ffmpeg")
    motion = payloads[0]["motion"]
    assert isinstance(motion, dict)
    return json.loads(motion["vectors"])


def test_a_medium_export_asks_the_engine_for_the_gpu_search(tmp_path, monkeypatch):
    assert _vectors_sent(tmp_path, monkeypatch, 16 * GIB)["exact"] is False


def test_a_card_short_of_memory_keeps_its_workers_and_the_exact_search(tmp_path, monkeypatch):
    # at 1440p a card with 5 GiB free would go from 11 render workers to 7 for the search
    assert "exact" not in _vectors_sent(tmp_path, monkeypatch, 5 * GIB)


def test_a_card_too_small_for_any_plan_keeps_the_gpu_search(tmp_path, monkeypatch):
    # both plans start with the fewest workers here, and on a full card the exact search was
    # the one that slowed down most
    assert _vectors_sent(tmp_path, monkeypatch, 2 * GIB)["exact"] is False


def test_linux_keeps_the_exact_search(tmp_path, monkeypatch):
    vectors = _vectors_sent(tmp_path, monkeypatch, 16 * GIB, "linux", fps=900, gpu_search=True)
    assert "exact" not in vectors
