"""A program with a known, adjustable regression, for testing ``sampleprof diff``.

Six functions each run the same tiny loop a fixed number of times per round,
in the ratio 30 : 25 : 20 : 15 : 7 : 3. The second argument multiplies the
work of ``step_c`` (the 20 % one), which is how a real regression behaves: one
function does more work and the whole run gets longer.

    python knob.py TRUTH_FILE [FACTOR] [ROUNDS]   # FACTOR 1.0 = no regression
"""

import sys
import time

from _common import write_truth

UNITS = {"step_a": 30, "step_b": 25, "step_c": 20, "step_d": 15, "step_e": 7, "step_f": 3}
LOOPS_PER_UNIT = 900


def step_a(n):
    x = 0
    for i in range(n):
        x += i & 7
    return x


def step_b(n):
    x = 0
    for i in range(n):
        x += i & 7
    return x


def step_c(n):
    x = 0
    for i in range(n):
        x += i & 7
    return x


def step_d(n):
    x = 0
    for i in range(n):
        x += i & 7
    return x


def step_e(n):
    x = 0
    for i in range(n):
        x += i & 7
    return x


def step_f(n):
    x = 0
    for i in range(n):
        x += i & 7
    return x


def main():
    factor = float(sys.argv[2]) if len(sys.argv) > 2 else 1.0
    rounds = int(sys.argv[3]) if len(sys.argv) > 3 else 200
    steps = (step_a, step_b, step_c, step_d, step_e, step_f)
    work = {f.__name__: UNITS[f.__name__] * LOOPS_PER_UNIT for f in steps}
    work["step_c"] = int(work["step_c"] * factor)
    start = time.perf_counter()
    for _ in range(rounds):
        for func in steps:
            func(work[func.__name__])
    elapsed = time.perf_counter() - start
    # Truth by construction: time is proportional to loop iterations.
    whole = sum(work.values())
    write_truth({name: elapsed * n / whole for name, n in work.items()}, elapsed, factor=factor)


main()
