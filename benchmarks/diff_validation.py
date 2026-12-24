"""Does ``sampleprof diff`` stay quiet on noise and speak up on real change?

Part 1 (A/A): profile the *same* program many times and diff every pair.
Nothing changed, so every function flagged is a false alarm.

Part 2 (A/B): ``workloads/knob.py`` makes one function (20 % of the run) do
10 %, 25 % or 50 % more work. Every "before" profile is diffed against every
"after" profile; we count how often that function is flagged as slower.

Usage: python benchmarks/diff_validation.py [--profiles 12]
"""

from __future__ import annotations

import argparse
import itertools
import json
import os
import tempfile
from concurrent.futures import ThreadPoolExecutor

from _harness import HERE, WORKLOADS, environment, run_python, save, table

from sampleprof.analyze import load_profile
from sampleprof.diff import diff_profiles

ALPHA = 0.01


def record_all(jobs: int, commands: list[tuple[list[str], str]]) -> list:
    """Run the recording commands, ``jobs`` at a time, and load the profiles."""
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        list(pool.map(lambda c: run_python(c[0], timeout=3600), commands))
    return [load_profile(out) for _, out in commands]


def record_knob(tmp: str, tag: str, factor: float, count: int, rounds: int, jobs: int) -> list:
    script = os.path.join(WORKLOADS, "knob.py")
    commands = []
    for i in range(count):
        out = os.path.join(tmp, f"{tag}-{i}.json")
        truth = os.path.join(tmp, f"{tag}-{i}.truth.json")
        commands.append(
            (["-m", "sampleprof", "run", "-q", "--out", out, script, truth, str(factor),
              str(rounds)], out)
        )  # fmt: skip
    return record_all(jobs, commands)


def record_stdlib(tmp: str, workload: str, count: int, loops: int, jobs: int) -> list:
    child = os.path.join(HERE, "_child.py")
    commands = []
    for i in range(count):
        out = os.path.join(tmp, f"{workload}-{i}.json")
        commands.append(([child, workload, "sampleprof", "--loops", str(loops), "--out", out], out))
    return record_all(jobs, commands)


def aa(profiles: list) -> dict:
    pairs = tested = flagged = pairs_with_flag = 0
    worst = 0.0
    for a, b in itertools.combinations(profiles, 2):
        result = diff_profiles(a, b, alpha=ALPHA)
        hits = [r for r in result.rows if r.significant]
        pairs += 1
        tested += result.tested
        flagged += len(hits)
        pairs_with_flag += bool(hits)
        worst = max([worst, *[abs(r.delta_points) for r in result.rows]])
    return {
        "pairs": pairs,
        "functions_tested": tested,
        "functions_flagged": flagged,
        "pairs_with_any_flag": pairs_with_flag,
        "largest_share_change_seen_points": worst,
    }


def ab(before: list, after: list, factor: float) -> dict:
    pairs = detected = other_up = 0
    deltas = []
    for a, b in itertools.product(before, after):
        result = diff_profiles(a, b, alpha=ALPHA)
        pairs += 1
        for r in result.rows:
            if r.name == "step_c":
                deltas.append(r.delta_points)
                detected += r.significant and r.delta_points > 0
            elif r.significant and r.delta_points > 0:
                other_up += 1
    true_delta = 100 * (0.2 * factor / (1 + 0.2 * (factor - 1)) - 0.2)
    return {
        "factor": factor,
        "true_change_points": true_delta,
        "mean_measured_change_points": sum(deltas) / len(deltas),
        "pairs": pairs,
        "detected": detected,
        "other_functions_flagged_slower": other_up,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--profiles", type=int, default=12)
    parser.add_argument("--knob-rounds", type=int, default=200, help="200 is about 3 s of CPU")
    parser.add_argument("--loops", type=int, default=2, help="loops of each stdlib workload")
    parser.add_argument("--jobs", type=int, default=1, help="profiles recorded at the same time")
    parser.add_argument("--name", default="diff_validation", help="result file name")
    args = parser.parse_args()
    env = environment()
    n, jobs = args.profiles, args.jobs
    samples = []
    with tempfile.TemporaryDirectory() as tmp:
        base = record_knob(tmp, "base", 1.0, n, args.knob_rounds, jobs)
        samples += [p.meta["wakeups"] for p in base]
        aa_results = {"knob.py (synthetic)": aa(base)}
        print("done: A/A knob", flush=True)
        for workload in ("ast", "json"):
            aa_results[f"{workload} (stdlib)"] = aa(
                record_stdlib(tmp, workload, n, args.loops, jobs)
            )
            print(f"done: A/A {workload}", flush=True)
        ab_results = []
        for factor in (1.1, 1.25, 1.5):
            slow = record_knob(tmp, f"slow{factor}", factor, n, args.knob_rounds, jobs)
            ab_results.append(ab(base, slow, factor))
            print(f"done: A/B {factor}", flush=True)
    mean_samples = sum(samples) / len(samples)
    aa_rows = [
        [name, str(r["pairs"]), str(r["functions_tested"]), str(r["functions_flagged"]),
         str(r["pairs_with_any_flag"]), f"{r['largest_share_change_seen_points']:.2f}"]
        for name, r in aa_results.items()
    ]  # fmt: skip
    ab_rows = [
        [f"step_c x{r['factor']}", f"{r['true_change_points']:+.2f}",
         f"{r['mean_measured_change_points']:+.2f}", f"{r['detected']}/{r['pairs']}",
         str(r["other_functions_flagged_slower"])]
        for r in ab_results
    ]  # fmt: skip
    text = (
        f"sampleprof diff validation, alpha {ALPHA}, {n} profiles per group, 100 Hz asked, "
        f"knob.py profiles had {mean_samples:.0f} samples on average "
        f"(knob rounds {args.knob_rounds}, stdlib loops {args.loops}, {jobs} recorded at a time)."
        f"\n{json.dumps(env)}\n\n"
        "A/A: same program, nothing changed, every pair diffed\n"
        + table(
            ["program", "pairs", "function tests", "flagged (false alarms)",
             "pairs with any flag", "largest raw change seen (points)"],
            aa_rows,
        )
        + "\nA/B: one function made slower, every before x after pair diffed\n"
        + table(
            ["change", "true change (points)", "mean measured", "flagged SLOWER",
             "other functions flagged slower"],
            ab_rows,
        )
    )  # fmt: skip
    save(
        args.name,
        {"environment": env, "alpha": ALPHA, "profiles_per_group": n,
         "knob_rounds": args.knob_rounds, "stdlib_loops": args.loops,
         "mean_knob_samples": mean_samples, "aa": aa_results, "ab": ab_results},
        text,
    )  # fmt: skip


if __name__ == "__main__":
    main()
