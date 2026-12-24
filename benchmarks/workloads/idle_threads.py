"""Ground truth 6: one busy thread and three blocked ones.

The main thread spins for the whole run. Three other threads are blocked for
the whole run in three different ways: ``time.sleep``, ``Event.wait`` and
``queue.Queue.get``. Truth in wall mode: each of the four threads has 25 % of
the thread-time. Truth in cpu mode: the spinning function has 100 %.
"""

import queue
import threading
import time

from _common import write_truth


def busy(seconds):
    end = time.perf_counter() + seconds
    n = 0
    while time.perf_counter() < end:
        n += 1
    return n


def sleeping(seconds):
    time.sleep(seconds)


def waiting_on_event(event):
    event.wait()


def waiting_on_queue(jobs):
    jobs.get()


def main(total=3.0):
    event = threading.Event()
    jobs = queue.Queue()
    threads = [
        threading.Thread(target=sleeping, args=(total,), name="sleeper"),
        threading.Thread(target=waiting_on_event, args=(event,), name="event-waiter"),
        threading.Thread(target=waiting_on_queue, args=(jobs,), name="queue-waiter"),
    ]
    start = time.perf_counter()
    for thread in threads:
        thread.start()
    busy(total)
    elapsed = time.perf_counter() - start
    event.set()
    jobs.put(None)
    for thread in threads:
        thread.join()
    write_truth(
        {"busy": elapsed, "sleeping": elapsed, "waiting_on_event": elapsed,
         "waiting_on_queue": elapsed},
        elapsed * 4,
    )  # fmt: skip


main()
