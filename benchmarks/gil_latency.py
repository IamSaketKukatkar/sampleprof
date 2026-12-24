"""How late does a sleeping Python thread wake up, and how much of that is the GIL?

A thread asks to sleep for a fixed time and measures how much longer it
really took, while the main thread is either idle or spinning in pure Python,
for several values of ``sys.setswitchinterval``. The extra lateness under
"spinning" compared with "idle" is the time it takes to get the interpreter
lock back from a busy thread. This is what limits the sampling rate.

Usage: python benchmarks/gil_latency.py
"""

from __future__ import annotations

import json
import sys
import threading
import time

from _harness import environment, save, table


def spin(seconds: float) -> None:
    end = time.perf_counter() + seconds
    n = 0
    while time.perf_counter() < end:
        n += 1


def sleeper(stop: threading.Event, asked: float, late: list[float]) -> None:
    while not stop.is_set():
        t0 = time.perf_counter()
        time.sleep(asked)
        late.append(time.perf_counter() - t0 - asked)


def measure(main_work, switch: float, asked: float, seconds: float = 2.0) -> dict:
    sys.setswitchinterval(switch)
    late: list[float] = []
    stop = threading.Event()
    thread = threading.Thread(target=sleeper, args=(stop, asked, late))
    thread.start()
    main_work(seconds)
    stop.set()
    thread.join()
    late.sort()
    return {
        "wakeups": len(late),
        "median_late_ms": 1000 * late[len(late) // 2],
        "p90_late_ms": 1000 * late[int(len(late) * 0.9)],
        "max_rate_hz": len(late) / seconds,
    }


def main() -> None:
    env = environment()
    default = sys.getswitchinterval()
    rows, results = [], []
    for label, work in (("idle (time.sleep)", time.sleep), ("spinning in Python", spin)):
        for switch in (0.005, 0.001, 0.0005, 0.0002):
            for asked in (0.010, 0.001):
                r = measure(work, switch, asked)
                r.update(main_thread=label, switch_interval_ms=switch * 1000, asked_ms=asked * 1000)
                results.append(r)
                rows.append(
                    [label, f"{switch * 1000:g}", f"{asked * 1000:g}",
                     f"{r['median_late_ms']:.2f}", f"{r['p90_late_ms']:.2f}",
                     f"{r['max_rate_hz']:.0f}"]
                )  # fmt: skip
    sys.setswitchinterval(default)
    text = (
        "Lateness of a sleeping thread's wake-up (2 s per row).\n"
        f"{json.dumps(env)}\n\n"
        + table(
            ["main thread", "switch interval ms", "sleep asked ms", "median late ms",
             "p90 late ms", "wake-ups per second"],
            rows,
        )
    )  # fmt: skip
    save("gil_latency", {"environment": env, "results": results}, text)


if __name__ == "__main__":
    main()
