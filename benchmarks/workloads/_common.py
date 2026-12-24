"""Shared pieces of the ground-truth workloads."""

from __future__ import annotations

import json
import sys
import time


def write_truth(seconds_by_function: dict[str, float], total: float, **extra) -> None:
    """Write what really happened to the file named by the first argument.

    ``seconds_by_function`` is measured by the workload itself with
    ``time.perf_counter`` around each call, so it is the real split of this
    particular run, not just the split we aimed for.
    """
    if len(sys.argv) < 2:
        return
    truth = {"seconds": seconds_by_function, "total_seconds": total, **extra}
    with open(sys.argv[1], "w", encoding="utf-8") as handle:
        json.dump(truth, handle)


def spin(seconds: float) -> int:
    """Burn CPU in pure Python for ``seconds``. Call through a named wrapper."""
    end = time.perf_counter() + seconds
    count = 0
    while time.perf_counter() < end:
        count += 1
    return count
