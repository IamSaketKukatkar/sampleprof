"""Ground truth 5: safepoint bias, after Listing 1 of Mytkowicz et al. (PLDI 2010).

``hot`` multiplies two huge integers: one bytecode instruction that runs for
milliseconds inside C. The interpreter only hands over its lock at certain
points (function entry, loop back-edges, after some calls), and there is no
such point between the multiplication and the ``return``. ``cold`` does
nothing, but calling it IS such a point.

Truth by construction: ``hot`` is essentially 100 % of the loop. The question
is which function the sampler blames. No timing calls are made inside the
loop on purpose, because a call to ``time.perf_counter`` would itself be a
hand-over point and would change the answer.
"""

import time

from _common import write_truth

BIG = 1


def hot():
    return BIG * BIG


def cold():
    return 0


def calibrate(target=0.02):
    """Pick an integer size whose square takes about ``target`` seconds."""
    global BIG
    bits = 200_000
    for _ in range(4):
        BIG = (1 << bits) - 12345
        t0 = time.perf_counter()
        hot()
        took = time.perf_counter() - t0
        bits = max(10_000, int(bits * (target / took) ** 0.63))
    BIG = (1 << bits) - 12345
    t0 = time.perf_counter()
    hot()
    return time.perf_counter() - t0


def main(total=3.0):
    one_hot = calibrate()
    t0 = time.perf_counter()
    for _ in range(1000):
        cold()
    one_cold = (time.perf_counter() - t0) / 1000
    rounds = max(1, int(total / one_hot))
    start = time.perf_counter()
    for _ in range(rounds):
        hot()
        cold()
    elapsed = time.perf_counter() - start
    cold_total = one_cold * rounds
    write_truth(
        {"hot": elapsed - cold_total, "cold": cold_total},
        elapsed,
        one_hot_ms=one_hot * 1000,
        rounds=rounds,
    )


main()
