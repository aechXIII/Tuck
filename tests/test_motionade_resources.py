from __future__ import annotations

from fractions import Fraction

import pytest

from tuck.motionade.resources import (
    GIB,
    LOW_MEMORY,
    MEMORY_UNREAD,
    MEMORY_UNREAD_EXIT,
    MIB,
    MIN_CACHE,
    MemoryGuard,
    MemorySnapshot,
    MotionadeMemoryError,
    ResourceBudget,
    describe_budget,
    device_bytes,
    plan_resources,
)


def _plan(snapshot: MemorySnapshot, width: int = 2560, height: int = 1440) -> ResourceBudget:
    return plan_resources(
        snapshot,
        width,
        height,
        width * height * 3 // 2,
        Fraction(300),
        Fraction(60),
        21,
        max_workers=11,
        refined_search=True,
        gpu_search=True,
    )


@pytest.mark.parametrize(
    ("height", "windows", "workers", "slots", "refined", "searched", "measured"),
    [
        # peaks of whole exports measured on an RTX 4080 SUPER on 5 Dec, in GiB
        (1440, 21, 2, 1, True, True, 1.57),
        (1440, 21, 11, 4, True, True, 2.49),
        (1440, 41, 5, 2, True, True, 2.24),
        (1440, 11, 8, 4, True, True, 2.11),
        (1440, 21, 8, 4, False, False, 1.65),
        (1440, 21, 8, 4, True, False, 1.79),
        (1080, 21, 2, 1, True, True, 1.16),
        (1080, 41, 2, 1, False, False, 1.15),
    ],
)
def test_the_graphics_memory_estimate_keeps_room_over_measured_exports(
    height, windows, workers, slots, refined, searched, measured
):
    width = height * 16 // 9
    estimate = device_bytes(
        width * height,
        width * height * 3 // 2,
        windows,
        workers,
        slots,
        refined_search=refined,
        gpu_search=searched,
    )
    assert 1.4 <= estimate / (measured * GIB) <= 2.0


def test_an_8_gb_card_with_another_editor_open_still_gets_its_render_workers():
    # a 1080p Medium export that 0.8.0 refused with 3.5 GiB of graphics memory free
    budget = _plan(MemorySnapshot(16 * GIB, 24 * GIB, 7 * GIB // 2), 1920, 1080)
    assert budget.short_of is None
    assert budget.workers >= 2


def test_too_little_graphics_memory_starts_with_the_fewest_workers():
    budget = _plan(MemorySnapshot(64 * GIB, 64 * GIB, GIB))
    assert budget.workers == 2
    assert budget.gpu_slots == 1
    assert budget.short_of == "graphics memory"


def test_too_little_memory_starts_with_the_fewest_workers_and_the_smallest_cache():
    budget = _plan(MemorySnapshot(4 * GIB, 64 * GIB, 16 * GIB))
    assert (budget.workers, budget.cache_bytes) == (2, MIN_CACHE)
    assert budget.short_of == "memory"


def test_too_little_commit_starts_with_the_fewest_workers():
    budget = _plan(MemorySnapshot(64 * GIB, 5 * GIB, 16 * GIB))
    assert (budget.workers, budget.cache_bytes) == (2, MIN_CACHE)
    assert budget.short_of == "commit"


def test_commit_counts_the_graphics_buffers_at_one_and_a_half_times():
    budget = _plan(MemorySnapshot(64 * GIB, 64 * GIB, 16 * GIB))
    assert budget.short_of is None
    assert budget.commit_bytes - budget.host_bytes == pytest.approx(budget.gpu_bytes * 1.5, abs=1)


def test_almost_no_free_memory_is_still_refused():
    with pytest.raises(MotionadeMemoryError) as refused:
        _plan(MemorySnapshot(GIB, 64 * GIB, 16 * GIB))
    assert str(refused.value) == (
        "Not enough memory left to start (1 GB, it needs 2 GB). Close other apps and try again."
    )
    assert "1.00 GiB memory, 64.00 GiB commit available" in refused.value.detail


def test_the_refusal_names_the_lower_of_memory_and_commit_rounded_down():
    with pytest.raises(MotionadeMemoryError, match=r"left to start \(1\.9 GB, it needs 2 GB\)"):
        _plan(MemorySnapshot(64 * GIB, int(1.99 * GIB), 16 * GIB))


def test_memory_running_low_stops_the_export_in_plain_words():
    guard = MemoryGuard(snapshot=lambda: MemorySnapshot(100 * MIB, 8 * GIB, None))
    for _ in range(2):
        with pytest.raises(MotionadeMemoryError) as stopped:
            guard.check()
        assert str(stopped.value) == LOW_MEMORY
        assert stopped.value.detail == "Available system memory fell below 256 MiB"


def test_unreadable_memory_stops_the_export_with_its_own_exit_code():
    def unreadable() -> MemorySnapshot:
        raise OSError("counter missing")

    with pytest.raises(MotionadeMemoryError) as stopped:
        MemoryGuard(snapshot=unreadable).check()
    assert str(stopped.value) == MEMORY_UNREAD
    assert stopped.value.exit_code == MEMORY_UNREAD_EXIT
    assert stopped.value.detail.endswith("counter missing")


def test_the_log_line_names_what_was_short():
    snapshot = MemorySnapshot(64 * GIB, 64 * GIB, GIB)
    line = describe_budget(snapshot, _plan(snapshot))
    assert line.startswith("Motionade memory plan: 2 workers, 1 GPU slot, 4096 MiB frame cache")
    assert "of 1.0 GiB free" in line
    assert line.endswith("short of graphics memory, so it starts with the fewest workers")
