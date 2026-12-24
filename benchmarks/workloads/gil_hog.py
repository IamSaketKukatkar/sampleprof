"""Ground truth 3: a C function that holds the interpreter lock.

``python_work`` spins in Python for about 50 ms. ``c_work`` makes ONE call to
the C function ``sum`` that also takes about 50 ms and never releases the
interpreter lock. While it runs, the sampler thread cannot run at all, so
however many samples were due in those 50 ms collapse into a single late one.
Counting samples therefore under-reports ``c_work``; weighting each sample by
the time since the previous one is the fix this workload measures.
"""

import time

from _common import write_truth


def python_work(seconds):
    end = time.perf_counter() + seconds
    n = 0
    while time.perf_counter() < end:
        n += 1
    return n


def c_work(n):
    return sum(range(n))


def calibrate(target=0.05):
    n = 2_000_000
    t0 = time.perf_counter()
    c_work(n)
    per_item = (time.perf_counter() - t0) / n
    return max(1, int(target / per_item))


def main(total=3.0):
    n = calibrate()
    spent = {"python_work": 0.0, "c_work": 0.0}
    start = time.perf_counter()
    while time.perf_counter() - start < total:
        t0 = time.perf_counter()
        python_work(0.05)
        t1 = time.perf_counter()
        c_work(n)
        t2 = time.perf_counter()
        spent["python_work"] += t1 - t0
        spent["c_work"] += t2 - t1
    write_truth(spent, time.perf_counter() - start)


main()
