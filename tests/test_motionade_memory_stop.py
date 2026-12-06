from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from tuck.encoding import runner
from tuck.models import EncodePlan, VideoInfo
from tuck.models.motionade import Blend, MotionadeSettings, OutputRate
from tuck.motionade import job, worker
from tuck.motionade.resources import (
    LOW_MEMORY,
    LOW_MEMORY_EXIT,
    MEMORY_UNREAD,
    MEMORY_UNREAD_EXIT,
    MotionadeMemoryError,
)


def test_a_memory_stop_wins_over_the_reads_that_failed_after_it():
    stop = MotionadeMemoryError(LOW_MEMORY, "Available system memory fell below 256 MiB")
    assert worker._first_failure([ValueError("first"), stop, IndexError("later")]) is stop
    other = worker._first_failure([ValueError("SVP received an invalid source frame stride")])
    assert (
        isinstance(other, RuntimeError)
        and str(other) == "SVP received an invalid source frame stride"
    )


@pytest.mark.parametrize("exit_code", [LOW_MEMORY_EXIT, MEMORY_UNREAD_EXIT])
def test_the_worker_exits_with_the_memory_code(tmp_path: Path, exit_code: int):
    payload = tmp_path / "job.json"
    payload.write_text("{}", encoding="utf-8")
    script = (
        "from tuck.motionade import worker\n"
        "from tuck.motionade.resources import MotionadeMemoryError\n"
        "def render(_payload):\n"
        f"    raise MotionadeMemoryError('stopped', 'Available system memory fell', {exit_code})\n"
        "worker.render = render\n"
        "worker.main()\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", script, str(payload)], capture_output=True, text=True, timeout=60
    )
    assert done.returncode == exit_code
    assert "MotionadeMemoryError: stopped" in done.stderr
    assert done.stderr.rstrip().endswith("Memory stop: Available system memory fell")


@pytest.mark.parametrize(
    ("exit_code", "message"), [(LOW_MEMORY_EXIT, LOW_MEMORY), (MEMORY_UNREAD_EXIT, MEMORY_UNREAD)]
)
def test_a_memory_stop_reaches_the_export_without_its_traceback(
    tmp_path: Path, monkeypatch, exit_code: int, message: str
):
    payload = tmp_path / "job.json"
    payload.write_text("{}", encoding="utf-8")
    popen = subprocess.Popen
    fake = (
        "import sys\n"
        "sys.stderr.write('Traceback (most recent call last):\\n')\n"
        "sys.stderr.write('MotionadeMemoryError: Available system memory fell below 256 MiB\\n')\n"
        f"sys.exit({exit_code})\n"
    )

    def start(_command, **kwargs):
        return popen([sys.executable, "-c", fake], **kwargs)

    monkeypatch.setattr(job.subprocess, "Popen", start)
    with pytest.raises(MotionadeMemoryError) as stopped:
        job._run_worker(payload, tmp_path / "frames.nut", 10, lambda: None, lambda _: None)
    assert str(stopped.value) == message
    assert "Traceback" in stopped.value.detail
    assert "fell below 256 MiB" in stopped.value.detail


def test_the_export_keeps_the_details_for_copy_details(tmp_path: Path, monkeypatch):
    source = tmp_path / "source.mp4"
    plan = EncodePlan(
        source=str(source),
        output=str(tmp_path / "output.mp4"),
        source_info=VideoInfo(
            path=str(source),
            duration=2,
            width=1920,
            height=1080,
            fps=300,
            video_codec="h264",
            pixel_format="yuv420p",
        ),
        motionade=MotionadeSettings(blend=Blend(rate=OutputRate(60))),
    )

    def prepare(*_args, **_kwargs):
        raise MotionadeMemoryError(LOW_MEMORY, "Available system memory fell below 256 MiB")

    monkeypatch.setattr(job, "prepare_motionade", prepare)
    with pytest.raises(runner.EncodeError) as failed:
        runner.FFmpegEngine()._make_motionade_frames(
            plan, tmp_path / "frames.nut", "ffmpeg", 2.0, None, 1
        )
    assert str(failed.value) == LOW_MEMORY
    assert failed.value.stderr == "Available system memory fell below 256 MiB"
