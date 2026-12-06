import os
import sys
import time
from threading import Event

import pytest
from conftest import wait_until
from media.cut_fixtures import create_source, find_tools

from tuck.cutting import change_record
from tuck.cutting.change_record import RECORD_PREFIX, change_signature


@pytest.fixture
def media_tools():
    tools = find_tools()
    if tools is None:
        pytest.skip("FFmpeg and ffprobe are required")
    return tools


@pytest.fixture
def settled(monkeypatch):
    """Files count as settled 20 ms after their last change instead of 2 s."""
    monkeypatch.setattr(change_record, "RECENT_NS", 20_000_000)

    def wait(path):
        # past the last write by more than the coarsest clock tick, so the next write moves the
        # change time; Windows' st_ctime is the creation time, so the wait starts from now too
        stat = path.stat()
        until = max(time.time_ns(), stat.st_ctime_ns, stat.st_mtime_ns) + 60_000_000
        while time.time_ns() < until:
            time.sleep(0.01)

    return wait


def _change_in_place(path, offset):
    stat = path.stat()
    with path.open("r+b") as file:
        file.seek(offset)
        byte = file.read(1)
        file.seek(offset)
        file.write(bytes([byte[0] ^ 1]))
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))


def _recorded(path):
    signature = change_signature(path)
    if signature is None:
        pytest.skip("this drive keeps no change record")
    return signature


def test_an_edit_that_keeps_the_size_and_time_changes_the_record(tmp_path, settled):
    path = tmp_path / "source.mkv"
    path.write_bytes(os.urandom(64 * 1024))
    settled(path)
    first = _recorded(path)
    assert first.startswith(RECORD_PREFIX)
    assert change_signature(path) == first
    stat = path.stat()
    _change_in_place(path, 1000)
    assert (path.stat().st_size, path.stat().st_mtime_ns) == (stat.st_size, stat.st_mtime_ns)
    settled(path)
    assert change_signature(path) != first


def test_a_file_written_just_now_is_read_whole(tmp_path):
    # its change time could still be shared by the next write
    path = tmp_path / "source.mkv"
    path.write_bytes(b"video")
    assert change_signature(path) is None


@pytest.mark.skipif(sys.platform != "win32", reason="Windows tells when a file is being written")
def test_a_file_still_being_written_is_read_whole(tmp_path, settled):
    path = tmp_path / "recording.mkv"
    path.write_bytes(b"video")
    settled(path)
    _recorded(path)
    with path.open("ab"):
        assert change_signature(path) is None


def test_an_mkv_is_checked_from_its_change_record_without_hashing(
    media_tools, tmp_path, monkeypatch, settled
):
    from tuck.cutting import analysis

    path = create_source(media_tools, tmp_path / "source.mkv", duration=6, gop=30)
    settled(path)
    _recorded(path)

    def no_hash(*_args, **_kwargs):
        pytest.fail("the video was hashed although its drive keeps a change record")

    monkeypatch.setattr(analysis, "SigningReader", no_hash)
    monkeypatch.setattr(analysis, "_piece_digest", no_hash)
    result = analysis.analyze_source(path, Event(), lambda _: None, ffprobe=media_tools.ffprobe)
    assert result.identity.signature.startswith(RECORD_PREFIX)
    assert len(result.keyframes) == 6
    assert analysis.source_identity(path, Event(), result.identity) == result.identity
    # given the identity a plan saved, as an export that reads the keyframes again does
    again = analysis.analyze_source(
        path, Event(), lambda _: None, result.identity, ffprobe=media_tools.ffprobe
    )
    assert again.identity == result.identity
    _change_in_place(path, path.stat().st_size // 2)
    settled(path)
    assert analysis.source_identity(path, Event(), result.identity) != result.identity
    with pytest.raises(analysis.CutAnalysisError, match="changed"):
        analysis.analyze_source(
            path, Event(), lambda _: None, result.identity, ffprobe=media_tools.ffprobe
        )


def test_an_edit_during_the_scan_is_caught_even_when_undone(
    media_tools, tmp_path, monkeypatch, settled
):
    from tuck.cutting import analysis

    path = create_source(media_tools, tmp_path / "source.mkv", duration=6, gop=30)
    settled(path)
    _recorded(path)
    middle = path.stat().st_size // 2
    edited = False
    real = analysis._scan

    def scan_with_edits(*args, **kwargs):
        nonlocal edited
        result = real(*args, **kwargs)
        # changed and changed back while the keyframes were read: the bytes are the same
        # again, but nothing can tell which of them the scan saw
        _change_in_place(path, middle)
        _change_in_place(path, middle)
        edited = True
        return result

    def no_hash(*_args, **_kwargs):
        pytest.fail("a video whose record went missing was hashed to find it changed")

    monkeypatch.setattr(analysis, "_scan", scan_with_edits)
    monkeypatch.setattr(analysis, "_piece_digest", no_hash)
    with pytest.raises(analysis.CutAnalysisError, match="changed"):
        analysis.analyze_source(path, Event(), lambda _: None, ffprobe=media_tools.ffprobe)
    assert edited


def test_an_mkv_opened_again_is_found_by_its_change_record(media_tools, tmp_path, settled):
    from tuck.cutting.analysis import analyze_source
    from tuck.cutting.service import CutAnalysisService

    path = create_source(media_tools, tmp_path / "source.mkv", duration=3)
    settled(path)
    _recorded(path)
    calls = []

    def scan(source, cancel, progress, known):
        calls.append(known)
        return analyze_source(source, cancel, progress, known, ffprobe=media_tools.ffprobe)

    service = CutAnalysisService(scanner=scan)

    def run(work_id):
        service.start(path, work_id)
        wait_until(lambda: service.get(path).status in {"ready", "failed"}, timeout=10)
        return service.get(path)

    try:
        first = run("one")
        assert first.status == "ready" and len(calls) == 1
        assert calls[0] is not None and calls[0].signature.startswith(RECORD_PREFIX)
        assert run("two").analysis is first.analysis and len(calls) == 1
        # unlike a size and time lookup, an edit that keeps both is read again
        _change_in_place(path, path.stat().st_size // 2)
        settled(path)
        second = run("three")
        assert second.status == "ready" and len(calls) == 2
        assert first.analysis is not None and second.analysis is not None
        assert second.analysis.identity != first.analysis.identity
    finally:
        service.close()
