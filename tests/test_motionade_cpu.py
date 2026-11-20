"""Motionade's engine is built for x86-64-v3, so Tuck checks the processor before offering it."""

from __future__ import annotations

from pathlib import Path

import pytest

from tuck.motionade import engine

V3 = "fpu sse2 avx avx2 bmi1 bmi2 f16c fma movbe abm xsave"


@pytest.fixture(autouse=True)
def fresh_check():
    engine.cpu_runs_engine.cache_clear()
    yield
    engine.cpu_runs_engine.cache_clear()


def _linux(monkeypatch, cpuinfo: str | None) -> list[str]:
    asked: list[str] = []
    monkeypatch.setattr(engine.sys, "platform", "linux")

    def read(path: Path, *args: object, **kwargs: object) -> str:
        if path.as_posix() != "/proc/cpuinfo":
            raise AssertionError(path)
        if cpuinfo is None:
            raise OSError("no cpuinfo")
        return cpuinfo

    monkeypatch.setattr(engine.Path, "read_text", read)
    monkeypatch.setattr(engine, "_numpy_says_v3", lambda: asked.append("numpy") or True)
    return asked


def test_linux_reads_every_x86_64_v3_flag(monkeypatch):
    _linux(monkeypatch, f"processor\t: 0\nflags\t\t: {V3}\n")
    assert engine.cpu_runs_engine()


def test_linux_without_avx2_cant_run_the_engine(monkeypatch):
    _linux(monkeypatch, f"flags\t\t: {V3.replace(' avx2', '')}\n")
    assert not engine.cpu_runs_engine()


def test_linux_asks_numpy_when_cpuinfo_says_nothing(monkeypatch):
    asked = _linux(monkeypatch, None)
    assert engine.cpu_runs_engine() and asked == ["numpy"]


@pytest.mark.parametrize(
    ("windows", "numpy", "runs"), [(True, False, True), (False, True, True), (False, False, False)]
)
def test_windows_trusts_its_yes_and_checks_a_no_with_numpy(monkeypatch, windows, numpy, runs):
    asked: list[str] = []
    monkeypatch.setattr(engine.sys, "platform", "win32")
    monkeypatch.setattr(engine, "_windows_reports_avx2", lambda: windows)
    monkeypatch.setattr(engine, "_numpy_says_v3", lambda: asked.append("numpy") or numpy)
    assert engine.cpu_runs_engine() is runs
    # an ordinary start never loads NumPy for this
    assert asked == ([] if windows else ["numpy"])


def test_an_older_processor_gets_the_reason_instead_of_the_engine(monkeypatch):
    monkeypatch.setattr(engine, "cpu_runs_engine", lambda: False)
    if engine.sys.platform not in {"linux", "win32"}:
        pytest.skip("Motionade runs on Windows and Linux")
    assert engine.find_engine() == (None, engine.CPU_REASON)
    assert "AVX2" in engine.CPU_REASON
