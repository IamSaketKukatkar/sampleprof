"""How much slower does a program run under the profiler?

Every measurement is a fresh interpreter that times the workload itself
(setup and warm-up excluded). Conditions are run in a shuffled order inside
each round so that drift in machine load hits all of them alike. Reported:
mean and 95 % confidence interval per condition, and the slowdown relative
to "no profiler" with a bootstrap confidence interval, for wall-clock time
and for CPU time (CPU time includes the sampler thread's own work and is
less disturbed by other programs on the machine).

Usage: python benchmarks/overhead.py [--rounds 15]
"""

from __future__ import annotations

import argparse
import json
import os
import random

from _harness import HERE, environment, run_python, save, table
from stdlib_workloads import WORKLOADS

from sampleprof.stats import bootstrap_ratio_interval, mean, mean_confidence_interval

CONDITIONS = [
    ("no profiler", ["none"]),
    ("sampleprof 10 Hz", ["sampleprof", "--rate", "10"]),
    ("sampleprof 100 Hz (default)", ["sampleprof", "--rate", "100"]),
    ("sampleprof 1000 Hz asked", ["sampleprof", "--rate", "1000"]),
    ("sampleprof 1000 Hz, gil-interval 0.5 ms",
     ["sampleprof", "--rate", "1000", "--gil-interval", "0.0005"]),
    ("cProfile", ["cprofile"]),
]  # fmt: skip


def collect(workload: str, rounds: int, seed: int) -> dict[str, list[dict]]:
    """Run every condition ``rounds`` times, in a fresh shuffled order each round."""
    child = os.path.join(HERE, "_child.py")
    rng = random.Random(seed)
    runs: dict[str, list[dict]] = {name: [] for name, _ in CONDITIONS}
    for _ in range(rounds):
        order = CONDITIONS[:]
        rng.shuffle(order)
        for name, options in order:
            runs[name].append(json.loads(run_python([child, workload, *options])))
    return runs


def render(all_runs: dict[str, dict[str, list[dict]]], env: dict, rounds: int) -> None:
    results, rows = {}, []
    for workload, runs in all_runs.items():
        base_wall = [r["wall"] for r in runs["no profiler"]]
        base_cpu = [r["cpu"] for r in runs["no profiler"]]
        results[workload] = {}
        for name, _ in CONDITIONS:
            wall = [r["wall"] for r in runs[name]]
            cpu = [r["cpu"] for r in runs[name]]
            wall_mean, wall_half = mean_confidence_interval(wall)
            cpu_mean, cpu_half = mean_confidence_interval(cpu)
            entry = {
                "wall_seconds": wall,
                "cpu_seconds": cpu,
                "wall_mean": wall_mean,
                "wall_ci95_half_width": wall_half,
                "cpu_mean": cpu_mean,
                "cpu_ci95_half_width": cpu_half,
            }
            cells = [workload, name, f"{wall_mean:.3f} +/- {wall_half:.3f}",
                     f"{cpu_mean:.3f} +/- {cpu_half:.3f}"]  # fmt: skip
            if name == "no profiler":
                cells += ["-", "-", "-", "-"]
            else:
                w, w_lo, w_hi = bootstrap_ratio_interval(wall, base_wall)
                c, c_lo, c_hi = bootstrap_ratio_interval(cpu, base_cpu)
                entry["wall_overhead_percent"] = [100 * (x - 1) for x in (w, w_lo, w_hi)]
                entry["cpu_overhead_percent"] = [100 * (x - 1) for x in (c, c_lo, c_hi)]
                cells += [
                    f"{100 * (w - 1):+.1f}% [{100 * (w_lo - 1):+.1f}, {100 * (w_hi - 1):+.1f}]",
                    f"{100 * (c - 1):+.1f}% [{100 * (c_lo - 1):+.1f}, {100 * (c_hi - 1):+.1f}]",
                ]
                if "achieved_hz" in runs[name][0]:
                    entry["achieved_hz_mean"] = mean([r["achieved_hz"] for r in runs[name]])
                    # CPU time used by the sampler thread itself, per sample taken.
                    entry["sampler_cpu_microseconds_per_sample"] = mean(
                        [1e6 * r["sampler_cpu"] / max(1, r["wakeups"]) for r in runs[name]]
                    )
                    cells.append(f"{entry['achieved_hz_mean']:.0f}")
                    cells.append(f"{entry['sampler_cpu_microseconds_per_sample']:.0f}")
                else:
                    cells += ["-", "-"]
            results[workload][name] = entry
            rows.append(cells)
    text = (
        f"Profiler overhead, {rounds} runs per row, fresh interpreter each, shuffled order.\n"
        f"Overheads are relative to 'no profiler' with a 95% bootstrap interval.\n"
        f"{json.dumps(env)}\n\n"
        + table(
            ["workload", "condition", "wall s (95% CI)", "CPU s (95% CI)",
             "wall overhead", "CPU overhead", "Hz got", "sampler CPU us/sample"],
            rows,
        )
    )  # fmt: skip
    save("overhead", {"environment": env, "rounds": rounds, "results": results}, text)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--rounds", type=int, default=15)
    parser.add_argument("--workloads", default=",".join(WORKLOADS))
    parser.add_argument(
        "--parts",
        default=None,
        metavar="DIR",
        help="only collect, and write the raw runs of each workload to DIR/<workload>.json; "
        "lets several workloads be measured by separate processes",
    )
    parser.add_argument(
        "--from-parts",
        default=None,
        metavar="DIR",
        help="do not measure; build the report from files written with --parts",
    )
    args = parser.parse_args()
    env = environment()
    if args.from_parts:
        all_runs = {}
        for workload in WORKLOADS:
            with open(os.path.join(args.from_parts, workload + ".json"), encoding="utf-8") as f:
                part = json.load(f)
            all_runs[workload] = part["runs"]
            env = part["environment"]
        env["note"] = "one process per workload, measured at the same time"
        render(all_runs, env, len(next(iter(all_runs.values()))["no profiler"]))
        return
    all_runs = {}
    for i, workload in enumerate(args.workloads.split(",")):
        all_runs[workload] = collect(workload, args.rounds, seed=2026 + i)
        print(f"done: {workload}", flush=True)
        if args.parts:
            os.makedirs(args.parts, exist_ok=True)
            with open(os.path.join(args.parts, workload + ".json"), "w", encoding="utf-8") as f:
                json.dump({"environment": env, "runs": all_runs[workload]}, f)
    if not args.parts:
        render(all_runs, env, args.rounds)


if __name__ == "__main__":
    main()
