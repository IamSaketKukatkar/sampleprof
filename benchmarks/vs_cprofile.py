"""Does the sampler agree with cProfile, and which one is closer to the truth?

For each standard-library workload this records one sampleprof profile and one
cProfile profile and compares them two ways:

1. **Function ranking by self time.** cProfile's C-function rows are folded
   into their Python callers first (see ``_child.cprofile_rows``) because a
   Python-level sampler cannot see C functions. There is no ground truth at
   this level; the two tools can only be compared with each other.

2. **Phases against a stopwatch.** Each workload is made of a few phase
   functions. A third run, with no profiler, times each phase with
   ``time.perf_counter``. That is the truth. sampleprof's total time and
   cProfile's cumulative time for the same functions are compared with it.

Usage: python benchmarks/vs_cprofile.py [--loops 8]
"""

from __future__ import annotations

import argparse
import json
import os
import tempfile

from _harness import HERE, environment, run_python, save, table
from stdlib_workloads import PHASES, WORKLOADS

from sampleprof.analyze import function_stats, load_profile
from sampleprof.stats import spearman

TOP = 10
FLOOR = 0.01  # functions at or above 1 % in either profiler enter the rank correlation


def short(path: str) -> str:
    return "/".join(path.replace("\\", "/").split("/")[-2:])


def phase_check(workload, loops, profile, cprofile_rows, child) -> list[dict]:
    """Share of the run spent in each phase: stopwatch, sampleprof, cProfile."""
    watch = json.loads(run_python([child, workload, "stopwatch", "--loops", str(loops)]))
    sampled = {}
    for stat in function_stats(profile):
        if stat.frame.file.endswith("stdlib_workloads.py"):
            sampled[stat.frame.name] = stat.total_weight / profile.total_seconds
    traced_total = sum(r["tottime"] for r in cprofile_rows)
    traced = {
        r["name"]: r["cumtime"] / traced_total
        for r in cprofile_rows
        if r["file"].endswith("stdlib_workloads.py")
    }
    out = []
    for phase in PHASES[workload]:
        out.append(
            {
                "phase": phase,
                "stopwatch_percent": 100 * watch["phases"][phase] / watch["wall"],
                "sampleprof_percent": 100 * sampled.get(phase, 0.0),
                "cprofile_percent": 100 * traced.get(phase, 0.0),
            }
        )
    return out


def compare(workload: str, loops: int, tmp: str) -> tuple[dict, list[list[str]]]:
    child = os.path.join(HERE, "_child.py")
    sp_path, cp_path = os.path.join(tmp, "sp.json"), os.path.join(tmp, "cp.json")
    sp_run = json.loads(
        run_python([child, workload, "sampleprof", "--loops", str(loops), "--out", sp_path])
    )
    cp_run = json.loads(run_python([child, workload, "cprofile", "--loops", "2", "--out", cp_path]))
    profile = load_profile(sp_path)
    total = profile.total_seconds
    sampled, names = {}, {}
    for stat in function_stats(profile):
        key = (stat.frame.file, stat.frame.line)
        sampled[key] = stat.self_weight / total
        names[key] = f"{stat.frame.name} ({short(stat.frame.file)}:{stat.frame.line})"
    with open(cp_path, encoding="utf-8") as handle:
        rows = json.load(handle)
    all_tottime = sum(r["tottime"] for r in rows)
    traced, traced_raw = {}, {}
    c_time = 0.0
    for r in rows:
        if r["folded"] is None:
            c_time += r["tottime"]
            continue
        key = (r["file"], r["line"])
        traced[key] = r["folded"] / all_tottime
        traced_raw[key] = r["tottime"] / all_tottime
        names.setdefault(key, f"{r['name']} ({short(r['file'])}:{r['line']})")

    def top(shares: dict) -> list:
        return [k for k, _ in sorted(shares.items(), key=lambda kv: -kv[1])[:TOP]]

    top_s, top_c = top(sampled), top(traced)
    union = sorted(
        k for k in set(sampled) | set(traced)
        if max(sampled.get(k, 0), traced.get(k, 0)) >= FLOOR
    )  # fmt: skip
    rho = spearman([sampled.get(k, 0.0) for k in union], [traced.get(k, 0.0) for k in union])
    distance = 0.5 * sum(
        abs(sampled.get(k, 0.0) - traced.get(k, 0.0)) for k in set(sampled) | set(traced)
    )
    listing = []
    for k in sorted(union, key=lambda k: -max(sampled.get(k, 0), traced.get(k, 0)))[:12]:
        listing.append(
            {
                "function": names[k],
                "sampleprof_self_percent": round(100 * sampled.get(k, 0.0), 2),
                "cprofile_folded_percent": round(100 * traced.get(k, 0.0), 2),
                "cprofile_raw_percent": round(100 * traced_raw.get(k, 0.0), 2),
            }
        )
    result = {
        "samples": sp_run["wakeups"],
        "sampleprof_wall_seconds": sp_run["wall"],
        "cprofile_wall_seconds_2_loops": cp_run["wall"],
        "same_number_one": top_s[0] == top_c[0],
        "top3_overlap": len(set(top_s[:3]) & set(top_c[:3])),
        "top10_overlap": len(set(top_s) & set(top_c)),
        "functions_at_or_above_1_percent": len(union),
        "spearman": rho,
        "total_variation_distance_percent": 100 * distance,
        "cprofile_time_in_c_functions_percent": 100 * c_time / all_tottime,
        "functions": listing,
        "phases": phase_check(workload, loops, profile, rows, child),
    }
    detail = [
        [workload, row["function"], f"{row['sampleprof_self_percent']:.1f}",
         f"{row['cprofile_folded_percent']:.1f}", f"{row['cprofile_raw_percent']:.1f}"]
        for row in listing[:8]
    ]  # fmt: skip
    return result, detail


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--loops", type=int, default=8)
    args = parser.parse_args()
    env = environment()
    results, summary_rows, detail_rows, phase_rows = {}, [], [], []
    errors = {"sampleprof": [], "cprofile": []}
    with tempfile.TemporaryDirectory() as tmp:
        for workload in WORKLOADS:
            result, detail = compare(workload, args.loops, tmp)
            results[workload] = result
            detail_rows += detail
            for ph in result["phases"]:
                errors["sampleprof"].append(abs(ph["sampleprof_percent"] - ph["stopwatch_percent"]))
                errors["cprofile"].append(abs(ph["cprofile_percent"] - ph["stopwatch_percent"]))
                phase_rows.append(
                    [workload, ph["phase"], f"{ph['stopwatch_percent']:.1f}",
                     f"{ph['sampleprof_percent']:.1f}", f"{ph['cprofile_percent']:.1f}"]
                )  # fmt: skip
            summary_rows.append(
                [
                    workload,
                    str(result["samples"]),
                    "yes" if result["same_number_one"] else "NO",
                    f"{result['top3_overlap']}/3",
                    f"{result['top10_overlap']}/10",
                    f"{result['spearman']:.2f} (n={result['functions_at_or_above_1_percent']})",
                    f"{result['total_variation_distance_percent']:.1f}",
                    f"{result['cprofile_time_in_c_functions_percent']:.0f}",
                ]
            )
            print(f"done: {workload}", flush=True)
    phase_summary = {
        name: {"mean_abs_error_points": sum(e) / len(e), "max_abs_error_points": max(e)}
        for name, e in errors.items()
    }
    text = (
        f"sampleprof (100 Hz, {args.loops} loops) versus cProfile (2 loops).\n"
        f"{json.dumps(env)}\n\n"
        "Phases against a stopwatch (percent of the run; stopwatch = truth)\n"
        + table(
            ["workload", "phase function", "stopwatch", "sampleprof total", "cProfile cumulative"],
            phase_rows,
        )
        + "".join(
            f"{name}: mean |error| {v['mean_abs_error_points']:.1f} points, "
            f"max {v['max_abs_error_points']:.1f} points over {len(phase_rows)} phases\n"
            for name, v in phase_summary.items()
        )
        + "\nFunction ranking by self time (no ground truth at this level)\n"
        + table(
            ["workload", "samples", "same #1", "top-3", "top-10", "Spearman rank corr.",
             "total disagreement %", "cProfile time in C rows %"],
            summary_rows,
        )
        + "\nBiggest functions (percent of self time):\n"
        + table(
            ["workload", "function", "sampleprof", "cProfile, C folded in", "cProfile raw"],
            detail_rows,
        )
    )  # fmt: skip
    save(
        "vs_cprofile",
        {"environment": env, "loops": args.loops, "phase_summary": phase_summary,
         "results": results},
        text,
    )  # fmt: skip


if __name__ == "__main__":
    main()
