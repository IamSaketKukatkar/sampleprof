"""One measurement in a fresh interpreter. Prints one JSON object.

    python benchmarks/_child.py WORKLOAD PROFILER [--rate HZ] [--mode M]
        [--gil-interval S] [--loops N] [--scale X] [--out FILE]

PROFILER is ``none``, ``stopwatch`` (no profiler, phase timers on),
``sampleprof`` or ``cprofile``. Setup and one small
warm-up pass (imports, caches) happen before the clock starts.
"""

from __future__ import annotations

import argparse
import cProfile
import gc
import json
import pstats
import sys
import time

from stdlib_workloads import WORKLOADS

import sampleprof


def cprofile_rows(profiler: cProfile.Profile) -> list[dict]:
    """cProfile's table as plain rows, plus self time with C callees folded in.

    cProfile gives every C function its own row. A sampler cannot see C
    functions, so their time lands on the Python function that called them.
    ``folded`` is cProfile's number rearranged the same way: a Python
    function's own time plus the time of the C functions it called directly.
    """
    stats = pstats.Stats(profiler).stats
    folded = {func: tt for func, (_, _, tt, _, _) in stats.items() if func[0] != "~"}
    for func, (_, _, _, _, callers) in stats.items():
        if func[0] != "~":
            continue
        for caller, (_, _, tt_from_caller, _) in callers.items():
            if caller in folded:
                folded[caller] += tt_from_caller
    rows = []
    for func, (_, ncalls, tottime, cumtime, _) in stats.items():
        rows.append(
            {
                "file": func[0],
                "line": func[1],
                "name": func[2],
                "ncalls": ncalls,
                "tottime": tottime,
                "cumtime": cumtime,
                "folded": folded.get(func),
            }
        )
    return rows


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("workload", choices=sorted(WORKLOADS))
    parser.add_argument("profiler", choices=("none", "stopwatch", "sampleprof", "cprofile"))
    parser.add_argument("--rate", type=float, default=100.0)
    parser.add_argument("--mode", default="wall")
    parser.add_argument("--gil-interval", type=float, default=None)
    parser.add_argument("--loops", type=int, default=1)
    parser.add_argument("--scale", type=float, default=1.0)
    parser.add_argument("--out", default=None)
    args = parser.parse_args()

    setup, run = WORKLOADS[args.workload]
    run(setup(0.15))  # warm-up on a small input
    data = setup(args.scale)
    gc.collect()

    result: dict = {"workload": args.workload, "profiler": args.profiler}
    session = None
    tracer = None
    if args.profiler == "sampleprof":
        session = sampleprof.profile(args.rate, args.mode, gil_interval=args.gil_interval)
    elif args.profiler == "cprofile":
        tracer = cProfile.Profile()

    wall0, cpu0 = time.perf_counter(), time.process_time()
    if session is not None:
        session.__enter__()
    if tracer is not None:
        tracer.enable()
    clock = {} if args.profiler == "stopwatch" else None
    for _ in range(args.loops):
        run(data, clock)
    if tracer is not None:
        tracer.disable()
    if session is not None:
        session.__exit__(None, None, None)
    result["wall"] = time.perf_counter() - wall0
    result["cpu"] = time.process_time() - cpu0

    if clock is not None:
        result["phases"] = clock
    if session is not None:
        meta = session.result.meta
        result["wakeups"] = meta["wakeups"]
        result["achieved_hz"] = meta["achieved_hz"]
        result["sampler_cpu"] = meta["sampler_cpu_seconds"]
        if args.out:
            session.result.save(args.out)
    if tracer is not None and args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            json.dump(cprofile_rows(tracer), handle)
    json.dump(result, sys.stdout)


if __name__ == "__main__":
    main()
