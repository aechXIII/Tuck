from __future__ import annotations

from tuck.encoding.runner import FramesRate, after_frames
from tuck.models.progress import EncodeProgress, EncodeStage


def test_frames_a_second_come_from_the_last_two_seconds():
    now = [0.0]
    rate = FramesRate(lambda: now[0])

    assert rate.note(0) is None
    now[0] = 0.1
    # too soon to say
    assert rate.note(10) is None
    now[0] = 1.0
    assert rate.note(100) == 100.0
    # the window keeps the last note from two seconds back
    now[0] = 3.0
    assert rate.note(500) == 200.0
    # so a slowdown shows within two seconds
    now[0] = 5.0
    assert rate.note(600) == 50.0


def test_the_encode_fills_the_bar_after_the_frames():
    seen: list[EncodeProgress | float] = []
    report = after_frames(seen.append, 3)
    assert report is not None

    report(EncodeProgress(percent=50.0, stage=EncodeStage.PASS_1))
    report(0.0)
    report(100.0)

    first = seen[0]
    assert isinstance(first, EncodeProgress)
    assert (round(first.percent, 6), first.segments) == (round(100 / 3 + 50 * 2 / 3, 6), 3)
    assert [round(p, 6) for p in seen[1:] if isinstance(p, float)] == [round(100 / 3, 6), 100.0]
    assert after_frames(None, 2) is None


def test_making_frames_is_its_own_stage():
    progress = EncodeProgress(percent=25.0, stage=EncodeStage.FRAMES, fps=240.0, segments=2)

    assert progress.status_text() == "Making frames"
    assert progress.to_dict()["segments"] == 2
    assert progress.to_dict()["stage"] == "frames"
