"""How fast are the reading commands on a big profile?

Real profiles are small (a profile is a table of *distinct* stacks), so this
builds a deliberately oversized **synthetic** one: 200,000 distinct stacks,
12 frames deep, over 3,000 functions, with 20 time slices. Then it times each
command as a user would run it (a fresh process, wall-clock).

Usage: python benchmarks/throughput.py
"""

from __future__ import annotations

import json
import os
import random
import tempfile
import time

from _harness import environment, run_python, save, table

from sampleprof.model import Frame, Profile, Stack

STACKS, DEPTH, FUNCTIONS, BLOCKS = 200_000, 12, 3_000, 20


def build() -> Profile:
    rng = random.Random(1)
    frames = [
        Frame(f"module_{i % 60}.function_{i}", f"/srv/app/pkg_{i % 60}/module_{i % 7}.py", i + 1)
        for i in range(FUNCTIONS)
    ]
    stacks, blocks = [], [{} for _ in range(BLOCKS)]
    for n in range(STACKS):
        path = tuple(rng.randrange(d * 250, (d + 1) * 250) for d in range(DEPTH))
        seconds = rng.expovariate(100.0)
        stacks.append(Stack("MainThread", path, max(1, round(seconds * 100)), seconds))
        blocks[rng.randrange(BLOCKS)][n] = seconds
    meta = {"mode": "wall", "synthetic": True, "requested_hz": 100.0}
    return Profile(meta=meta, frames=frames, stacks=stacks, blocks=blocks)


def main() -> None:
    env = environment()
    rows, results = [], {}
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "big.json")
        build().save(path)
        size = os.path.getsize(path)
        commands = {
            "top": ["top", path],
            "folded": ["folded", path, "--out", os.path.join(tmp, "big.folded")],
            "flame": ["flame", path, "--out", os.path.join(tmp, "big.html")],
            "diff (file against itself)": ["diff", path, path],
        }
        for name, argv in commands.items():
            times = []
            for _ in range(3):
                t0 = time.perf_counter()
                run_python(["-m", "sampleprof", *argv])
                times.append(time.perf_counter() - t0)
            best = min(times)
            results[name] = {"seconds_best_of_3": best, "all": times}
            rows.append([name, f"{best:.2f}", f"{size / 1e6 / best:.1f}", f"{STACKS / best:,.0f}"])
        html_size = os.path.getsize(os.path.join(tmp, "big.html"))
    text = (
        f"Reading commands on a synthetic {size / 1e6:.1f} MB profile "
        f"({STACKS:,} distinct stacks x {DEPTH} frames, {FUNCTIONS:,} functions). "
        f"Flame graph HTML produced: {html_size / 1e3:.0f} kB (paths under 0.01% are left out)."
        f"\n{json.dumps(env)}\n\n"
        + table(["command", "seconds (best of 3)", "MB/s", "stacks/s"], rows)
    )
    save(
        "throughput",
        {"environment": env, "profile_bytes": size, "html_bytes": html_size, "results": results},
        text,
    )


if __name__ == "__main__":
    main()
