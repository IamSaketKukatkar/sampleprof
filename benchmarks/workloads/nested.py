"""Ground truth 2: self time versus total time.

``outer`` spins for 30 % of each round itself and then calls ``inner``, which
spins for the other 70 %. So the truth is: outer self 30 %, outer total 100 %,
inner self 70 %.
"""

import time

from _common import write_truth


def inner(seconds):
    end = time.perf_counter() + seconds
    n = 0
    while time.perf_counter() < end:
        n += 1
    return n


def outer(seconds, spent):
    t0 = time.perf_counter()
    end = t0 + seconds * 0.3
    n = 0
    while time.perf_counter() < end:
        n += 1
    t1 = time.perf_counter()
    inner(seconds * 0.7)
    t2 = time.perf_counter()
    spent["outer"] += t1 - t0
    spent["inner"] += t2 - t1
    return n


def main(total=3.0):
    spent = {"outer": 0.0, "inner": 0.0}
    start = time.perf_counter()
    while time.perf_counter() - start < total:
        outer(0.04, spent)
    write_truth(spent, time.perf_counter() - start)


main()
