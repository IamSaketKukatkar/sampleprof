"""Accuracy against ground truth.

Each workload in ``workloads/`` is built so that the real split of time
between its functions is known, and it also measures that split itself with
``time.perf_counter``. This script runs every workload many times under
``sampleprof run`` and compares the profiler's answer with the truth, for
both ways of weighting samples (by time, and by plain count).

Usage: python benchmarks/accuracy.py [--runs 30]
"""

from __future__ import annotations

import argparse
import json
import os
import tempfile

from _harness import RESULTS, WORKLOADS, environment, run_python, save, table

from sampleprof.analyze import function_stats, load_profile
from sampleprof.stats import mean, mean_confidence_interval

# name, workload file, extra "sampleprof run" options, kind of share, truth override
CONFIGS = [
    ("ratio3 @100Hz", "ratio3.py", [], "self", None),
    ("ratio3 @10Hz", "ratio3.py", ["--rate", "10"], "self", None),
    ("ratio3 @1000Hz gil=0.5ms", "ratio3.py",
     ["--rate", "1000", "--gil-interval", "0.0005"], "self", None),
    ("nested (self)", "nested.py", [], "self", None),
    ("nested (total)", "nested.py", [], "total", {"outer": 1.0, "inner": None}),
    ("gil_hog", "gil_hog.py", [], "self", None),
    ("gil_hog, gil=0.5ms", "gil_hog.py", ["--gil-interval", "0.0005"], "self", None),
    ("lockstep, jitter on", "lockstep.py", [], "self", None),
    ("lockstep, jitter off", "lockstep.py", ["--no-jitter"], "self", None),
    ("safepoint", "safepoint.py", [], "self", None),
    # "total" here: a blocked thread's innermost frame is threading.py's wait(),
    # so the workload's own function has total time but no self time.
    ("idle_threads, wall mode", "idle_threads.py", [], "total", None),
    ("idle_threads, cpu mode", "idle_threads.py", ["--mode", "cpu"], "self",
     {"busy": 1.0, "sleeping": 0.0, "waiting_on_event": 0.0, "waiting_on_queue": 0.0}),
]  # fmt: skip


def one_run(workload: str, options: list[str], kind: str, override, tmp: str) -> dict:
    profile_path = os.path.join(tmp, "profile.json")
    truth_path = os.path.join(tmp, "truth.json")
    script = os.path.join(WORKLOADS, workload)
    run_python(
        ["-m", "sampleprof", "run", "-q", "--out", profile_path, *options, script, truth_path]
    )
    with open(truth_path, encoding="utf-8") as handle:
        truth = json.load(handle)
    profile = load_profile(profile_path)
    row = {"wakeups": profile.meta["wakeups"], "achieved_hz": profile.meta["achieved_hz"]}
    row["truth"], row["time"], row["samples"] = {}, {}, {}
    for weight in ("time", "samples"):
        total = profile.total(weight)
        by_name = {}
        for stat in function_stats(profile, weight):
            value = stat.self_weight if kind == "self" else stat.total_weight
            by_name[stat.frame.name] = by_name.get(stat.frame.name, 0.0) + value / total
        for name in truth["seconds"]:
            row[weight][name] = by_name.get(name, 0.0)
    for name, seconds in truth["seconds"].items():
        share = seconds / truth["total_seconds"]
        if override is not None and override.get(name) is not None:
            share = override[name]
        elif override is not None and name in override:
            share = None  # no truth for this function in this view
        row["truth"][name] = share
    return row


def summarise(name: str, runs: list[dict]) -> tuple[list[list[str]], dict]:
    rows, summary = [], {}
    for func in runs[0]["truth"]:
        if runs[0]["truth"][func] is None:
            continue
        truth = [100 * r["truth"][func] for r in runs]
        out = {"truth_mean": mean(truth)}
        cells = [name, func, f"{mean(truth):6.2f}"]
        for weight in ("time", "samples"):
            got = [100 * r[weight][func] for r in runs]
            errors = [g - t for g, t in zip(got, truth, strict=True)]
            m, half = mean_confidence_interval(got)
            out[weight] = {
                "mean": m,
                "ci95_half_width": half,
                "mean_error": mean(errors),
                "mean_abs_error": mean([abs(e) for e in errors]),
                "max_abs_error": max(abs(e) for e in errors),
            }
            cells += [
                f"{m:6.2f} +/- {half:4.2f}",
                f"{mean(errors):+6.2f}",
                f"{out[weight]['mean_abs_error']:5.2f}",
                f"{out[weight]['max_abs_error']:5.2f}",
            ]
        rows.append(cells)
        summary[func] = out
    return rows, summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--runs", type=int, default=30)
    parser.add_argument("--only", default=None, help="substring of a config name")
    parser.add_argument(
        "--update",
        action="store_true",
        help="keep the stored runs of other configs and replace only the ones run now",
    )
    parser.add_argument("--name", default="accuracy", help="result file name in docs/results")
    args = parser.parse_args()
    env = environment()
    results = {}
    stored_path = os.path.join(RESULTS, args.name + ".json")
    if args.update:
        with open(stored_path, encoding="utf-8") as handle:
            stored = json.load(handle)
        results, env = stored["results"], stored["environment"]
        env.setdefault("partly_rerun_utc", []).append(environment()["date_utc"])
    with tempfile.TemporaryDirectory() as tmp:
        for name, workload, options, kind, override in CONFIGS:
            if args.only and args.only not in name:
                continue
            runs = [one_run(workload, options, kind, override, tmp) for _ in range(args.runs)]
            results[name] = {
                "options": options,
                "kind": kind,
                "mean_wakeups": mean([r["wakeups"] for r in runs]),
                "mean_achieved_hz": mean([r["achieved_hz"] for r in runs]),
                "runs": runs,
            }
            print(f"done: {name}", flush=True)
    all_rows = []
    for name, *_ in CONFIGS:  # always print in the order of CONFIGS
        if name in results:
            rows, summary = summarise(name, results[name]["runs"])
            results[name]["functions"] = summary
            all_rows += rows
    header = [
        "workload", "function", "truth %",
        "time-weighted % (95% CI)", "bias", "mean|err|", "max|err|",
        "count-weighted % (95% CI)", "bias", "mean|err|", "max|err|",
    ]  # fmt: skip
    text = (
        f"Accuracy against ground truth, {args.runs} runs per row, about 3 s each.\n"
        f"All values are percentage points of the profile. {json.dumps(env)}\n\n"
        + table(header, all_rows)
    )
    save(args.name, {"environment": env, "runs_per_config": args.runs, "results": results}, text)


if __name__ == "__main__":
    main()
