"""Ground truth 4: a program with a 10 ms rhythm, the same as a 100 Hz sampler.

Every 10 ms, ``spike`` spins for 2 ms and ``steady`` for the other 8 ms, timed
against the wall clock so the rhythm never drifts. Truth: spike 20 %,
steady 80 %. A sampler that fires exactly every 10 ms could keep landing on
the same part of the cycle; this workload measures whether ours does, with and
without its random jitter.
"""

import time

from _common import write_truth

PERIOD = 0.010


def spike(until):
    n = 0
    while time.perf_counter() < until:
        n += 1
    return n


def steady(until):
    n = 0
    while time.perf_counter() < until:
        n += 1
    return n


def main(total=3.0):
    spent = {"spike": 0.0, "steady": 0.0}
    start = time.perf_counter()
    k = 0
    while k * PERIOD < total:
        t0 = time.perf_counter()
        spike(start + k * PERIOD + 0.2 * PERIOD)
        t1 = time.perf_counter()
        steady(start + (k + 1) * PERIOD)
        t2 = time.perf_counter()
        spent["spike"] += t1 - t0
        spent["steady"] += t2 - t1
        k += 1
    write_truth(spent, time.perf_counter() - start)


main()
