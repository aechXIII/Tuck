from pathlib import Path
from threading import Event

import pytest
from media.cut_fixtures import create_source, find_tools

from tuck.cutting.mp4_index import index_timeline
from tuck.cutting.timeline import scan_timeline


@pytest.fixture(scope="module")
def tools():
    found = find_tools()
    if found is None:
        pytest.skip("FFmpeg is required")
    return found


@pytest.mark.parametrize(
    ("variant", "options"),
    [
        ("closed", {}),
        ("closed", {"b_frames": 0}),
        ("closed", {"audio": False}),
        ("closed", {"offset": 2}),
        ("multiple_audio", {}),
        ("subtitle", {}),
        ("open_gop", {}),
        ("vfr", {}),
        ("hevc", {}),
    ],
)
def test_the_index_gives_the_same_timeline_as_reading_every_packet(
    tools, tmp_path, variant, options
):
    try:
        source = create_source(
            tools, tmp_path / "source.mp4", duration=6, variant=variant, **options
        )
    except RuntimeError as exc:
        pytest.skip(f"this FFmpeg can't make the {variant} clip: {exc}")
    fast = index_timeline(str(source), Event())
    # a layout the reader doesn't know gives way to the full scan, never to a different answer
    if fast is not None:
        assert fast == scan_timeline(str(source), Event())


def test_a_plain_recording_is_read_from_its_index(tools, tmp_path, monkeypatch):
    source = create_source(tools, tmp_path / "source.mp4", duration=6)
    read = 0
    opened = Path.open

    def counting(self, mode="r", *args, **kwargs):
        handle = opened(self, mode, *args, **kwargs)
        if self == source and "b" in mode:
            raw_read = handle.read

            def read_counted(size=-1):
                nonlocal read
                data = raw_read(size)
                read += len(data)
                return data

            handle.read = read_counted
        return handle

    monkeypatch.setattr(Path, "open", counting)
    timeline = index_timeline(str(source), Event())
    assert timeline is not None
    assert timeline.video.keyframes
    # the index and the start of each keyframe, not the pictures
    assert read < source.stat().st_size / 4


def test_a_fragmented_mp4_is_left_to_the_full_scan(tools, tmp_path):
    source = create_source(tools, tmp_path / "source.mp4", duration=4)
    fragmented = tmp_path / "fragmented.mp4"
    tools.run(
        [
            "-v",
            "error",
            "-y",
            "-i",
            str(source),
            "-c",
            "copy",
            "-movflags",
            "frag_keyframe+empty_moov",
            str(fragmented),
        ]
    )
    assert index_timeline(str(fragmented), Event()) is None


def test_matroska_is_left_to_the_full_scan(tools, tmp_path):
    source = create_source(tools, tmp_path / "source.mkv", duration=4)
    assert index_timeline(str(source), Event()) is None


def _video_packets(path):
    from tuck.media_libraries import load_media_libraries

    load_media_libraries()
    import av

    with av.open(str(path)) as container:
        return [(p.pos, p.size, p.is_keyframe) for p in container.demux(video=0) if p.size]


def _flip(path, position):
    import os

    stat = path.stat()
    with path.open("r+b") as file:
        file.seek(position)
        byte = file.read(1)
        file.seek(position)
        file.write(bytes([byte[0] ^ 0xFF]))
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))


def test_an_mp4_is_signed_by_what_a_cut_depends_on(tools, tmp_path):
    from tuck.cutting.analysis import source_identity
    from tuck.cutting.mp4_index import FINGERPRINT_PREFIX

    source = create_source(tools, tmp_path / "source.mp4", duration=6)
    first = source_identity(source, Event())
    assert first.signature.startswith(FINGERPRINT_PREFIX)
    packets = _video_packets(source)
    # a picture between keyframes is copied as it is, so changing it doesn't change the plan
    between = next(pos for pos, size, key in packets if not key and size > 32)
    _flip(source, between + 16)
    assert source_identity(source, Event()) == first
    # the start of a keyframe decides whether a cut may begin there
    keyframe = next(pos for pos, _, key in packets[1:] if key)
    _flip(source, keyframe + 4)
    assert source_identity(source, Event()) != first


def test_a_plan_saved_with_a_whole_file_hash_is_checked_the_same_way(tools, tmp_path):
    import hashlib
    from dataclasses import replace

    from tuck.cutting.analysis import HASH_PIECE_BYTES, source_identity

    source = create_source(tools, tmp_path / "source.mp4", duration=4)
    data = source.read_bytes()
    pieces = b"".join(
        hashlib.sha256(data[start : start + HASH_PIECE_BYTES]).digest()
        for start in range(0, len(data), HASH_PIECE_BYTES)
    )
    saved = replace(source_identity(source, Event()), signature=hashlib.sha256(pieces).hexdigest())
    # an export saved by an earlier Tuck still matches after the update
    assert source_identity(source, Event(), saved) == saved


def test_other_files_are_still_hashed_whole(tools, tmp_path):
    from tuck.cutting.analysis import source_identity
    from tuck.cutting.mp4_index import FINGERPRINT_PREFIX

    source = create_source(tools, tmp_path / "source.mkv", duration=4)
    assert not source_identity(source, Event()).signature.startswith(FINGERPRINT_PREFIX)
