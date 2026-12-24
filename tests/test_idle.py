import queue
import sys
import threading
import time

import pytest

from sampleprof.idle import called_name, is_idle

from .conftest import spin


def block_in_sleep(started):
    started.set()
    time.sleep(1.0)


def block_in_event(started, gate):
    started.set()
    gate.wait()


def block_in_lock(started, lock):
    started.set()
    lock.acquire()
    lock.release()


def block_in_queue(started, jobs):
    started.set()
    jobs.get()


def busy(started, stop):
    started.set()
    while not stop.is_set():
        ",".join(["a", "b"])


def frame_of(thread):
    return sys._current_frames()[thread.ident]


def wait_until_idle(thread, timeout=5.0):
    """Poll until the thread's frame looks idle (it needs a moment to block)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if is_idle(frame_of(thread)):
            return True
        time.sleep(0.01)
    return False


def test_thread_in_event_wait_is_idle():
    started, gate = threading.Event(), threading.Event()
    thread = threading.Thread(target=block_in_event, args=(started, gate), daemon=True)
    thread.start()
    started.wait(5)
    try:
        assert wait_until_idle(thread)
    finally:
        gate.set()
        thread.join(5)


def test_thread_in_queue_get_is_idle():
    started, jobs = threading.Event(), queue.Queue()
    thread = threading.Thread(target=block_in_queue, args=(started, jobs), daemon=True)
    thread.start()
    started.wait(5)
    try:
        assert wait_until_idle(thread)
    finally:
        jobs.put(None)
        thread.join(5)


def test_thread_in_time_sleep_is_idle_via_bytecode_peek():
    started = threading.Event()
    thread = threading.Thread(target=block_in_sleep, args=(started,), daemon=True)
    thread.start()
    started.wait(5)
    try:
        assert wait_until_idle(thread), "time.sleep(...) in user code should be recognised"
    finally:
        thread.join(5)


def test_thread_in_lock_acquire_is_idle_via_bytecode_peek():
    started, lock = threading.Event(), threading.Lock()
    lock.acquire()
    thread = threading.Thread(target=block_in_lock, args=(started, lock), daemon=True)
    thread.start()
    started.wait(5)
    try:
        assert wait_until_idle(thread)
    finally:
        lock.release()
        thread.join(5)


def test_busy_thread_is_not_idle_even_though_it_calls_str_join():
    started, stop = threading.Event(), threading.Event()
    thread = threading.Thread(target=busy, args=(started, stop), daemon=True)
    thread.start()
    started.wait(5)
    try:
        verdicts = []
        for _ in range(50):
            verdicts.append(is_idle(frame_of(thread)))
            spin(0.001)
        assert not any(verdicts)
    finally:
        stop.set()
        thread.join(5)


def call_offsets(func):
    """Offsets of every CALL instruction in ``func``, in order."""
    import dis

    return [i.offset for i in dis.get_instructions(func) if i.opname == "CALL"]


def test_called_name_simple_cases():
    def direct():
        time.sleep(1)

    def with_local(delay, sock):
        sock.recv(delay)

    for func, expected in ((direct, "sleep"), (with_local, "recv")):
        (offset,) = call_offsets(func)
        assert called_name(func.__code__, offset) == expected


def test_called_name_is_conservative():
    def nested_argument(obj):
        time.sleep(obj.delay)  # argument is an attribute load: "do not know"

    def passed_not_called(log):
        log(time.sleep)  # sleep is an argument here, not the callee

    for func in (nested_argument, passed_not_called):
        names = [called_name(func.__code__, off) for off in call_offsets(func)]
        assert "sleep" not in names


def test_called_name_at_a_non_call_offset_is_none():
    def plain(a, b):
        return a + b

    assert called_name(plain.__code__, 0) is None
    assert called_name(plain.__code__, 10_000) is None


@pytest.mark.skipif(not hasattr(sys, "_current_frames"), reason="needs sys._current_frames")
def test_current_thread_running_python_is_not_idle():
    assert not is_idle(sys._getframe())
