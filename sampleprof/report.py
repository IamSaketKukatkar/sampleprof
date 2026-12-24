"""Plain-text and JSON reports: the top-functions table and the diff table."""

from __future__ import annotations

from typing import Any

from .analyze import function_stats
from .diff import DiffResult
from .model import Profile


def describe(profile: Profile) -> str:
    """One line saying what a profile is: size, mode, rate, interpreter."""
    meta = profile.meta
    if meta.get("weights_are_counts"):
        return f"{profile.total_samples} samples in {len(profile.stacks)} stacks (folded input)"
    parts = [
        f"{meta.get('wakeups', profile.total_samples)} samples over "
        f"{_num(meta.get('duration_seconds'), 2)} s",
        f"{meta.get('mode', '?')} mode",
        f"{_num(meta.get('requested_hz'), 0)} Hz asked, {_num(meta.get('achieved_hz'), 1)} Hz got",
        f"Python {meta.get('python', '?')} on {meta.get('platform', '?')}",
    ]
    return ", ".join(parts)


def _num(value: Any, digits: int) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f"{value:.{digits}f}"
    return "?"


def top_rows(
    profile: Profile, weight: str = "time", sort: str = "self", limit: int | None = 25
) -> list[dict[str, Any]]:
    return _top(profile, weight, sort, limit)[0]


def _top(
    profile: Profile, weight: str, sort: str, limit: int | None
) -> tuple[list[dict[str, Any]], int]:
    """The first ``limit`` rows and the number of functions in all."""
    total = profile.total(weight) or 1.0
    stats = function_stats(profile, weight)
    if sort == "total":
        stats.sort(key=lambda s: (-s.total_weight, -s.self_weight, s.frame.label))
    rows = []
    for stat in stats[:limit]:
        rows.append(
            {
                "function": stat.frame.name,
                "file": stat.frame.file,
                "line": stat.frame.line,
                "self_percent": round(100.0 * stat.self_weight / total, 3),
                "total_percent": round(100.0 * stat.total_weight / total, 3),
                "self": round(stat.self_weight, 6),
                "total": round(stat.total_weight, 6),
                "self_samples": stat.self_samples,
                "label": stat.frame.label,
            }
        )
    return rows, len(stats)


def format_top(
    profile: Profile, weight: str = "time", sort: str = "self", limit: int | None = 25
) -> str:
    counts = weight == "samples" or bool(profile.meta.get("weights_are_counts"))
    unit = "samples" if counts else "s"
    rows, n_functions = _top(profile, weight, sort, limit)
    out = [describe(profile)]
    if profile.meta.get("mode") == "cpu":
        out.append(
            f"cpu mode: {_num(profile.meta.get('idle_seconds_skipped'), 2)} thread-seconds "
            "judged idle were left out (heuristic)"
        )
    self_head, total_head = f"self {unit}", f"total {unit}"
    out.append(f"{'self%':>7} {self_head:>12} {'total%':>7} {total_head:>13}  function")
    for row in rows:
        if counts:
            self_text, total_text = f"{row['self']:.0f}", f"{row['total']:.0f}"
        else:
            self_text, total_text = f"{row['self']:.3f}", f"{row['total']:.3f}"
        out.append(
            f"{row['self_percent']:6.1f}% {self_text:>12} "
            f"{row['total_percent']:6.1f}% {total_text:>13}  {row['label']}"
        )
    hidden = n_functions - len(rows)
    if hidden > 0:
        out.append(f"... {hidden} more functions (use --limit 0 to show all)")
    return "\n".join(out) + "\n"


def diff_rows(result: DiffResult, limit: int | None = 20) -> list[dict[str, Any]]:
    """The rows worth showing: biggest absolute changes first."""
    ranked = sorted(result.rows, key=lambda r: (-abs(r.delta_points), r.name, r.file))
    rows = []
    for r in ranked[:limit]:
        rows.append(
            {
                "function": r.name,
                "file": r.file,
                "label": r.label,
                "before_percent": round(r.before_share * 100.0, 3),
                "after_percent": round(r.after_share * 100.0, 3),
                "delta_points": round(r.delta_points, 3),
                "p_value": r.p_value,
                "q_value": r.q_value,
                "significant": r.significant,
            }
        )
    return rows


def format_diff(result: DiffResult, limit: int | None = 20) -> str:
    rows = diff_rows(result, limit)
    out = [
        f"Change in {result.metric}-time share, after minus before "
        f"(tested {result.tested} functions at or above {result.min_share * 100:g}% share, "
        f"alpha {result.alpha:g} after Benjamini-Hochberg)"
    ]
    out.extend(f"note: {note}" for note in result.notes)
    out.append(f"{'before':>8} {'after':>8} {'change':>9} {'q-value':>9}  {'verdict':<10} function")
    for row in rows:
        if row["q_value"] is None:
            q_text, verdict = "-", "untested"
        else:
            q_text = f"{row['q_value']:.2g}"
            if not row["significant"]:
                verdict = "noise"
            else:
                verdict = "SLOWER" if row["delta_points"] > 0 else "faster"
        out.append(
            f"{row['before_percent']:7.2f}% {row['after_percent']:7.2f}% "
            f"{row['delta_points']:+8.2f}  {q_text:>9}  {verdict:<10} {row['label']}"
        )
    slower = sum(1 for r in result.rows if r.significant and r.delta_points > 0)
    faster = sum(1 for r in result.rows if r.significant and r.delta_points < 0)
    out.append(f"{slower} function(s) significantly up, {faster} significantly down")
    return "\n".join(out) + "\n"
