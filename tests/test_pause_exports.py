import subprocess
import sys
import threading
import time
from pathlib import Path

from tuck.encoding.runner import FFmpegEngine, _suspend_process
from tuck.models import EncodePlan, QueueState
from tuck.queue import ProcessingQueue

# a child that prints a growing number, so a test can see whether it runs
COUNTER = (
    "import sys, time\nfor i in range(100000):\n    print(i, flush=True)\n    time.sleep(0.02)\n"
)


# a Windows venv's python.exe is a launcher that runs the real interpreter as its child, and holding
# the launcher would leave the child printing; FFmpeg is one process, like the base interpreter
PYTHON = getattr(sys, "_base_executable", "") or sys.executable


def _counter() -> subprocess.Popen:
    return subprocess.Popen(
        [PYTHON, "-c", COUNTER],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )


def _arrivals(proc: subprocess.Popen) -> list[float]:
    """When each line of the child's output arrived, read by one thread for the whole test."""
    times: list[float] = []
    stdout = proc.stdout
    assert stdout is not None

    def read() -> None:
        for _line in iter(stdout.readline, ""):
            times.append(time.monotonic())

    threading.Thread(target=read, daemon=True).start()
    return times


def test_a_held_process_stops_and_carries_on_when_resumed():
    proc = _counter()
    try:
        times = _arrivals(proc)
        time.sleep(0.3)
        _suspend_process(proc, suspend=True)
        # lines written just before the hold may still be read; after that nothing new comes
        time.sleep(0.3)
        held_from = time.monotonic()
        time.sleep(0.5)
        assert [t for t in times if t >= held_from] == []
        _suspend_process(proc, suspend=False)
        time.sleep(0.4)
        assert len([t for t in times if t >= held_from]) > 3
    finally:
        proc.kill()
        proc.wait()


def test_cancel_stops_a_held_export_without_waiting_for_it():
    engine = FFmpegEngine()
    proc = _counter()
    engine._process = proc
    engine.pause()
    started = time.monotonic()
    engine.cancel()
    proc.wait(timeout=10)
    assert time.monotonic() - started < 5
    assert proc.returncode is not None


def test_the_next_pass_waits_for_resume():
    engine = FFmpegEngine()
    engine.pause()
    spawned: list[subprocess.Popen] = []
    worker = threading.Thread(
        target=lambda: spawned.append(engine._spawn_ffmpeg([sys.executable, "-c", "pass"], 0))
    )
    worker.start()
    time.sleep(0.3)
    assert spawned == []
    engine.resume()
    worker.join(timeout=5)
    assert len(spawned) == 1
    spawned[0].wait(timeout=5)


def _queue_with_held_encodes(monkeypatch) -> tuple[ProcessingQueue, threading.Event, list[str]]:
    q = ProcessingQueue()
    release = threading.Event()
    started: list[str] = []
    monkeypatch.setattr(q._engine, "pause", lambda: None)
    monkeypatch.setattr(q._engine, "resume", lambda: None)

    def fake_encode(plan, on_progress=None):
        # wake the test at once: it waits on the queue's condition, which nothing else notifies
        # until this export ends, so on a slow machine it could first see the export finished
        with q._condition:
            started.append(Path(plan.source).name)
            q._condition.notify_all()
        release.wait(30)
        out = Path(plan.output)
        out.write_bytes(b"ok")
        return out

    monkeypatch.setattr(q._engine, "encode", fake_encode)
    return q, release, started


def _plan(tmp_path: Path, name: str) -> EncodePlan:
    return EncodePlan(
        source=str(tmp_path / f"{name}.mp4"),
        output=str(tmp_path / f"{name}_out.mp4"),
        target_size=1024 * 1024,
    )


def _wait(q: ProcessingQueue, check, timeout: float = 5.0) -> None:
    with q._condition:
        assert q._condition.wait_for(check, timeout=timeout)


def test_pause_keeps_the_waiting_exports_waiting_until_resume(tmp_path, monkeypatch):
    q, release, started = _queue_with_held_encodes(monkeypatch)
    q.start()
    first = q.enqueue(_plan(tmp_path, "first"))
    second = q.enqueue(_plan(tmp_path, "second"))
    _wait(q, lambda: started == ["first.mp4"])
    assert q.pause() is True
    assert q.paused is True
    assert first.status_text == "Paused"
    release.set()
    _wait(q, lambda: first.state == QueueState.COMPLETED)
    time.sleep(0.3)
    assert started == ["first.mp4"]
    assert second.state == QueueState.PENDING
    assert q.unpause() is True
    _wait(q, lambda: second.state == QueueState.COMPLETED)
    q.stop()


def test_a_pause_with_nothing_left_doesnt_hold_a_new_export(tmp_path, monkeypatch):
    q, release, started = _queue_with_held_encodes(monkeypatch)
    q.start()
    only = q.enqueue(_plan(tmp_path, "only"))
    _wait(q, lambda: started == ["only.mp4"])
    q.pause()
    release.set()
    _wait(q, lambda: only.state == QueueState.COMPLETED)
    assert q.paused is False
    later = q.enqueue(_plan(tmp_path, "later"))
    _wait(q, lambda: later.state == QueueState.COMPLETED)
    q.stop()


def test_pause_does_nothing_with_nothing_to_hold():
    q = ProcessingQueue()
    assert q.pause() is False
    assert q.unpause() is False
