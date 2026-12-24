import sys
import threading
import time

import pytest

import sampleprof
from sampleprof.analyze import function_stats
from sampleprof.model import Frame, Profile, ProfileError
from sampleprof.sampler import MAX_WALK_DEPTH, Sampler, _strip_internal, validate_rate

from .conftest import spin

# Timing note: Windows timers tick about every 15 ms and CI machines are
# noisy, so these tests assert orderings and loose bounds, never exact rates.


def hot_function(seconds):
    return spin(seconds)


def cool_function(seconds):
    return spin(seconds)


def main_thread_stats(profile):
    """Per-function stats of the main thread only.

    Other tests may have left a thread behind; in wall mode it would be
    sampled too and would dilute every share.
    """
    mine = [s for s in profile.stacks if s.thread == "MainThread"]
    only = Profile(meta=profile.meta, frames=profile.frames, stacks=mine)
    return only.total_seconds, function_stats(only)


def self_share(profile, name):
    total, stats = main_thread_stats(profile)
    return sum(s.self_weight for s in stats if s.frame.name == name) / total


def total_share(profile, name):
    total, stats = main_thread_stats(profile)
    return sum(s.total_weight for s in stats if s.frame.name.endswith(name)) / total


@pytest.mark.parametrize("rate", [0, -5, 0.01, 1e9, float("nan"), float("inf"), True, "100", None])
def test_invalid_rates_are_rejected(rate):
    with pytest.raises(ProfileError):
        validate_rate(rate)


def test_invalid_mode_and_gil_interval():
    with pytest.raises(ProfileError, match="mode"):
        Sampler(mode="fast")
    with pytest.raises(ProfileError, match="switch interval"):
        Sampler(gil_interval=0)
    with pytest.raises(ProfileError, match="switch interval"):
        Sampler(gil_interval=5)


def test_start_twice_and_stop_before_start():
    with pytest.raises(RuntimeError):
        Sampler().stop()
    sampler = Sampler()
    sampler.start()
    with pytest.raises(RuntimeError):
        sampler.start()
    sampler.stop()
    sampler.stop()  # stopping again is harmless


def test_finds_the_hot_function_and_orders_two_functions():
    with sampleprof.profile(rate=200) as session:
        for _ in range(4):
            hot_function(0.24)
            cool_function(0.06)
    profile = session.result
    hot, cool = self_share(profile, "hot_function"), self_share(profile, "cool_function")
    spinning = self_share(profile, "spin")
    assert spinning > 0.8  # the leaf is spin(), called by both
    assert total_share(profile, "hot_function") > total_share(profile, "cool_function")
    assert hot == 0 and cool == 0  # neither does work of its own
    assert 0.5 < total_share(profile, "hot_function") < 0.97


def test_time_weights_add_up_to_the_duration():
    with sampleprof.profile(rate=100) as session:
        spin(0.6)
    profile = session.result
    main_seconds = sum(s.seconds for s in profile.stacks if s.thread == "MainThread")
    assert main_seconds == pytest.approx(profile.meta["duration_seconds"], rel=0.02)
    assert profile.meta["wakeups"] >= 5
    assert profile.total_samples >= profile.meta["wakeups"]


def test_metadata_is_filled_in():
    with sampleprof.profile(rate=50, mode="cpu") as session:
        spin(0.2)
    meta = session.result.meta
    assert meta["mode"] == "cpu" and meta["requested_hz"] == 50
    assert meta["python"].count(".") == 2 and meta["platform"] == sys.platform
    assert meta["sampleprof_version"] == sampleprof.__version__
    assert meta["duration_seconds"] > 0.1


def test_profiler_frames_are_hidden():
    with sampleprof.profile(rate=200) as session:
        spin(0.3)
    files = {f.file.replace("\\", "/") for f in session.result.frames}
    assert not any("/sampleprof/sampler.py" in f for f in files)
    names = {f.name for f in session.result.frames}
    assert "Sampler._loop" not in names  # the sampler thread never samples itself


def test_strip_internal_removes_runner_prefix_and_cuts_at_stop():
    from sampleprof import sampler as module

    pkg = module._PACKAGE_DIR
    launcher = Frame("<module>", "/usr/bin/sampleprof", 1)
    internal = [Frame("main", pkg + "cli.py", 1), Frame("run_target", pkg + "runner.py", 1)]
    runpy = [Frame("run_path", "<frozen runpy>", 1), Frame("_run_code", "<frozen runpy>", 1)]
    user = [Frame("<module>", "/work/app.py", 1), Frame("work", "/work/app.py", 5)]
    assert _strip_internal([launcher, *internal, *runpy, *user]) == user
    stop = Frame("Sampler.stop", pkg + "sampler.py", 1)
    assert _strip_internal([*user, stop, Frame("join", "/lib/threading.py", 1)]) == user
    assert _strip_internal([stop]) == []
    # "python -m pytest" style: runpy at the root is the user's own, keep it.
    assert _strip_internal([*runpy, *user]) == [*runpy, *user]


def test_other_threads_are_sampled_with_their_names():
    stop = threading.Event()

    def worker():
        while not stop.is_set():
            spin(0.01)

    thread = threading.Thread(target=worker, name="busy-worker")
    thread.start()
    try:
        with sampleprof.profile(rate=200) as session:
            spin(0.4)
    finally:
        stop.set()
        thread.join()
    threads = {s.thread for s in session.result.stacks}
    assert {"MainThread", "busy-worker"} <= threads


def test_cpu_mode_leaves_out_blocked_threads_and_wall_mode_keeps_them():
    def blocked(gate):
        gate.wait()

    def record(mode):
        gate = threading.Event()
        thread = threading.Thread(target=blocked, args=(gate,), name="blocked")
        thread.start()
        time.sleep(0.05)
        try:
            with sampleprof.profile(rate=200, mode=mode) as session:
                spin(0.4)
        finally:
            gate.set()
            thread.join()
        return session.result

    wall, cpu = record("wall"), record("cpu")
    assert "blocked" in {s.thread for s in wall.stacks}
    assert "blocked" not in {s.thread for s in cpu.stacks}
    assert cpu.meta["idle_seconds_skipped"] > 0.1
    assert wall.meta["idle_seconds_skipped"] == 0


def test_gil_interval_is_applied_and_restored():
    before = sys.getswitchinterval()
    sampler = Sampler(rate=500, gil_interval=0.0005)
    sampler.start()
    try:
        assert sys.getswitchinterval() == pytest.approx(0.0005)
        spin(0.1)
    finally:
        sampler.stop()
    assert sys.getswitchinterval() == pytest.approx(before)


def test_time_slices_are_recorded_for_long_enough_runs():
    with sampleprof.profile(rate=250, gil_interval=0.001) as session:
        spin(2.5)  # long enough for 75 samples even at 30 Hz on a slow, coarse-timer CI box
    profile = session.result
    assert len(profile.blocks) >= 3
    in_blocks = sum(sum(block.values()) for block in profile.blocks)
    assert in_blocks == pytest.approx(profile.total_seconds, rel=1e-6)


def test_short_run_has_no_time_slices_and_still_works():
    with sampleprof.profile(rate=100) as session:
        spin(0.05)
    assert session.result.blocks == []
    session.result.to_json()


def test_deep_recursion_is_cut_off_not_fatal():
    def dive(n):
        if n == 0:
            return spin(0.35)
        return dive(n - 1)

    old = sys.getrecursionlimit()
    sys.setrecursionlimit(MAX_WALK_DEPTH + 600)
    try:
        with sampleprof.profile(rate=200) as session:
            dive(MAX_WALK_DEPTH + 200)
    finally:
        sys.setrecursionlimit(old)
    profile = session.result
    deepest = max(len(s.frames) for s in profile.stacks)
    assert deepest <= MAX_WALK_DEPTH + 1
    assert any(f.name == "(deeper frames cut off)" for f in profile.frames)


def test_exception_inside_with_block_still_produces_a_profile():
    session = sampleprof.profile(rate=200)
    with pytest.raises(ZeroDivisionError), session:
        spin(0.2)
        1 / 0  # noqa: B018
    assert session.result is not None and session.result.total_seconds > 0


def test_hostile_function_name_is_recorded_verbatim_but_safely():
    def victim(seconds):
        return spin(seconds)

    evil = "</script><img src=x onerror=alert(1)>\n;rm -rf"
    victim.__code__ = victim.__code__.replace(co_name=evil, co_qualname=evil)
    with sampleprof.profile(rate=200) as session:
        victim(0.3)
    names = [f.name for f in session.result.frames if "onerror" in f.name]
    assert names and all("\n" not in n for n in names)
