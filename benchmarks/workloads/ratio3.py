"""Ground truth 1: three functions that burn CPU for 50 %, 30 % and 20 % of the time.

Each function spins in pure Python until a deadline, so the split is known
by construction. The slices are shuffled lengths (not a fixed rhythm) so the
result does not depend on the sampler avoiding lock-step; ``lockstep.py``
tests that separately.
"""

import random
import time

from _common import write_truth


def burn_a(seconds):
    end = time.perf_counter() + seconds
    n = 0
    while time.perf_counter() < end:
        n += 1
    return n


def burn_b(seconds):
    end = time.perf_counter() + seconds
    n = 0
    while time.perf_counter() < end:
        n += 1
    return n


def burn_c(seconds):
    end = time.perf_counter() + seconds
    n = 0
    while time.perf_counter() < end:
        n += 1
    return n


def main(total=3.0):
    rng = random.Random(7)
    spent = {"burn_a": 0.0, "burn_b": 0.0, "burn_c": 0.0}
    plan = ((burn_a, 0.5), (burn_b, 0.3), (burn_c, 0.2))
    start = time.perf_counter()
    while time.perf_counter() - start < total:
        unit = rng.uniform(0.02, 0.06)  # one round lasts 20-60 ms
        for func, share in plan:
            t0 = time.perf_counter()
            func(unit * share)
            spent[func.__name__] += time.perf_counter() - t0
    write_truth(spent, time.perf_counter() - start)


main()
