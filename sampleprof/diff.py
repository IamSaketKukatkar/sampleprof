"""Comparing two profiles: which functions took a bigger share of the time?

The comparison is of *shares* (a function's fraction of all sampled time), not
raw seconds, so two runs of different length can be compared.

The hard part is noise. A sampling profile is an estimate; run the same
program twice and every share moves a little. Reporting each wiggle as a
regression makes the tool useless in CI. So each profile carries its samples
split into up to 20 consecutive time slices. For one function, the share in
each slice of the "before" run and each slice of the "after" run are two
groups of numbers, and the question "did the share change?" becomes "do these
two groups have different means?", which is what Welch's t-test answers.
Because dozens of functions are tested at once, the p-values are adjusted with
the Benjamini-Hochberg procedure before being compared with ``alpha``.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .analyze import Node, build_tree
from .model import Profile, ProfileError
from .stats import benjamini_hochberg, welch_t_test

METRICS = ("self", "total")
MIN_BLOCKS = 3


@dataclass(slots=True)
class FunctionDiff:
    name: str
    file: str
    before_share: float
    after_share: float
    before_seconds: float
    after_seconds: float
    p_value: float | None = None
    q_value: float | None = None
    significant: bool = False

    @property
    def delta_points(self) -> float:
        """Change in share, in percentage points (after minus before)."""
        return (self.after_share - self.before_share) * 100.0

    @property
    def label(self) -> str:
        if not self.file:
            return self.name
        parts = self.file.replace("\\", "/").split("/")
        return f"{self.name} ({'/'.join(parts[-2:])})"


@dataclass(slots=True)
class DiffResult:
    metric: str
    alpha: float
    min_share: float
    testable: bool
    rows: list[FunctionDiff]
    tested: int = 0
    notes: list[str] = field(default_factory=list)

    def regressions_above(self, points: float) -> list[FunctionDiff]:
        """Functions whose share grew by more than ``points`` and beyond noise."""
        return [r for r in self.rows if r.significant and r.delta_points > points]


def _stack_keys(profile: Profile, metric: str) -> list[tuple[tuple[str, str], ...]]:
    """For every stack, the function identities that the stack counts towards."""
    keys = []
    for stack in profile.stacks:
        if metric == "self":
            keys.append((profile.frames[stack.frames[-1]].identity,))
        else:
            keys.append(tuple({profile.frames[i].identity for i in stack.frames}))
    return keys


def _shares(profile: Profile, keys: list) -> tuple[dict, dict]:
    """Overall share and seconds per function identity."""
    total = profile.total_seconds
    seconds: dict[tuple[str, str], float] = {}
    for stack, idents in zip(profile.stacks, keys, strict=True):
        for ident in idents:
            seconds[ident] = seconds.get(ident, 0.0) + stack.seconds
    shares = {k: v / total for k, v in seconds.items()} if total > 0 else {}
    return shares, seconds


def _block_shares(profile: Profile, keys: list, wanted: set) -> dict[tuple[str, str], list[float]]:
    """Per function, its share inside each time slice (empty slices skipped)."""
    result: dict[tuple[str, str], list[float]] = {ident: [] for ident in wanted}
    for block in profile.blocks:
        block_total = sum(block.values())
        if block_total <= 0:
            continue
        in_block: dict[tuple[str, str], float] = {}
        for stack_idx, sec in block.items():
            for ident in keys[stack_idx]:
                if ident in wanted:
                    in_block[ident] = in_block.get(ident, 0.0) + sec
        for ident in wanted:
            result[ident].append(in_block.get(ident, 0.0) / block_total)
    return result


def diff_profiles(
    before: Profile,
    after: Profile,
    metric: str = "self",
    alpha: float = 0.01,
    min_share: float = 0.005,
) -> DiffResult:
    if metric not in METRICS:
        raise ProfileError(f"metric must be one of {', '.join(METRICS)}")
    keys_b, keys_a = _stack_keys(before, metric), _stack_keys(after, metric)
    share_b, sec_b = _shares(before, keys_b)
    share_a, sec_a = _shares(after, keys_a)

    rows = [
        FunctionDiff(
            name=ident[0],
            file=ident[1],
            before_share=share_b.get(ident, 0.0),
            after_share=share_a.get(ident, 0.0),
            before_seconds=sec_b.get(ident, 0.0),
            after_seconds=sec_a.get(ident, 0.0),
        )
        for ident in set(share_b) | set(share_a)
    ]
    notes: list[str] = []
    n_b = sum(1 for b in before.blocks if b)
    n_a = sum(1 for b in after.blocks if b)
    testable = n_b >= MIN_BLOCKS and n_a >= MIN_BLOCKS
    tested = 0
    if not testable:
        notes.append(
            "no significance test: a profile is too short (needs about 75 samples or more) "
            "or was imported from folded stacks, so changes below may be noise"
        )
    else:
        candidates = [r for r in rows if max(r.before_share, r.after_share) >= min_share]
        wanted = {(r.name, r.file) for r in candidates}
        blocks_b = _block_shares(before, keys_b, wanted)
        blocks_a = _block_shares(after, keys_a, wanted)
        p_values = []
        for row in candidates:
            ident = (row.name, row.file)
            _, _, p = welch_t_test(blocks_b[ident], blocks_a[ident])
            p_values.append(p)
        for row, p, q in zip(candidates, p_values, benjamini_hochberg(p_values), strict=True):
            row.p_value, row.q_value = p, q
            row.significant = q < alpha
        tested = len(candidates)
    if before.meta.get("mode") != after.meta.get("mode"):
        notes.append(
            f"the profiles were recorded in different modes "
            f"({before.meta.get('mode', '?')} vs {after.meta.get('mode', '?')}); "
            "shares are not comparable"
        )
    rows.sort(key=lambda r: (-r.delta_points, r.name, r.file))
    return DiffResult(metric, alpha, min_share, testable, rows, tested, notes)


def diff_tree(before: Profile, after: Profile, by_thread: bool = False) -> Node:
    """One tree holding both profiles, each scaled so its total is 1.0.

    Functions are matched by name and file (not line number), the same way
    the table matches them. A path that exists in only one profile is kept,
    with zero on the other side, so vanished code is not silently dropped.
    """
    total_b, total_a = before.total_seconds, after.total_seconds
    root = build_tree(after, "time", by_thread, with_line=False, scale=1.0 / total_a)
    build_tree(
        before, "time", by_thread, with_line=False, into=root, as_other=True, scale=1.0 / total_b
    )
    return root
