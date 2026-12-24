"""Turning a profile into the views people read.

* per-function totals (self time and total time),
* a call tree (the data behind a flame graph),
* folded stacks, the one-line-per-stack text format used by flamegraph.pl,
  both written and read.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .fileio import read_text_capped
from .model import MAX_STACK_DEPTH, Frame, Profile, ProfileError, Stack, clean_text

WEIGHTS = ("time", "samples")


@dataclass(slots=True)
class FunctionStat:
    frame: Frame
    self_weight: float = 0.0  # weight of samples where this function was running
    total_weight: float = 0.0  # weight of samples where it was anywhere on the stack
    self_samples: int = 0


def function_stats(profile: Profile, weight: str = "time") -> list[FunctionStat]:
    """Self and total weight per function, largest self weight first.

    "Total" counts a stack once even if the function appears on it several
    times (recursion), so total never exceeds 100 %.
    """
    stats: dict[Frame, FunctionStat] = {}
    for stack in profile.stacks:
        w = profile.weight_of(stack, weight)
        seen: set[int] = set()
        for idx in stack.frames:
            if idx not in seen:
                seen.add(idx)
                frame = profile.frames[idx]
                stat = stats.get(frame)
                if stat is None:
                    stat = stats[frame] = FunctionStat(frame)
                stat.total_weight += w
        leaf = stats[profile.frames[stack.frames[-1]]]
        leaf.self_weight += w
        leaf.self_samples += stack.samples
    return sorted(stats.values(), key=lambda s: (-s.self_weight, -s.total_weight, s.frame.label))


# ---- call tree ------------------------------------------------------------


@dataclass(slots=True)
class Node:
    """A node of the call tree: one function reached through one path."""

    label: str
    self_value: float = 0.0
    other_value: float = 0.0  # the "before" profile's self value, in a diff tree
    children: dict[str, Node] = field(default_factory=dict)


def frame_labels(profile: Profile, with_line: bool = True) -> list[str]:
    """The display label of every frame, computed once (stacks reuse frames a lot)."""
    if with_line:
        return [frame.label for frame in profile.frames]
    return [
        f"{frame.name} ({frame.short_file})" if frame.file else frame.name
        for frame in profile.frames
    ]


def build_tree(
    profile: Profile,
    weight: str = "time",
    by_thread: bool = False,
    *,
    with_line: bool = True,
    into: Node | None = None,
    as_other: bool = False,
    scale: float = 1.0,
) -> Node:
    """Merge all stacks into a tree. Built with a loop, so depth is not a problem."""
    root = into if into is not None else Node("all")
    labels = frame_labels(profile, with_line)
    for stack in profile.stacks:
        node = root
        if by_thread:
            node = _child(node, f"[thread] {stack.thread}")
        for idx in stack.frames:
            node = _child(node, labels[idx])
        value = profile.weight_of(stack, weight) * scale
        if as_other:
            node.other_value += value
        else:
            node.self_value += value
    return root


def _child(node: Node, label: str) -> Node:
    child = node.children.get(label)
    if child is None:
        child = node.children[label] = Node(label)
    return child


# ---- folded stacks ----------------------------------------------------------


def folded_label(label: str) -> str:
    """A frame label that is safe inside a folded line (';' separates frames)."""
    return label.replace(";", ":")


def to_folded(profile: Profile, weight: str = "time", by_thread: bool = False) -> str:
    """Folded stacks: ``root;child;leaf count``, one line per distinct stack.

    With ``weight="samples"`` the count is the number of samples. With
    ``weight="time"`` it is whole microseconds, because the format only takes
    whole numbers.
    """
    merged: dict[str, float] = {}
    labels = [folded_label(label) for label in frame_labels(profile)]
    for stack in profile.stacks:
        line = ";".join([labels[idx] for idx in stack.frames])
        if by_thread:
            line = folded_label(f"[thread] {stack.thread}") + ";" + line
        value = stack.seconds * 1e6 if weight == "time" else stack.samples
        merged[line] = merged.get(line, 0.0) + value
    lines = [f"{line} {round(value)}" for line, value in sorted(merged.items()) if round(value) > 0]
    return "\n".join(lines) + ("\n" if lines else "")


def parse_folded(text: str, source: str = "folded stacks") -> Profile:
    """Read folded stacks written by this tool, py-spy, perf + stackcollapse, etc.

    The counts in such a file have no unit we can know, so the resulting
    profile says ``weights_are_counts`` and reports show plain counts.
    """
    frame_index: dict[str, int] = {}
    frames: list[Frame] = []
    merged: dict[tuple[int, ...], float] = {}
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        head, _, tail = line.rpartition(" ")
        try:
            count = float(tail)
        except ValueError:
            count = -1.0
        if not head.strip() or not (0 <= count < 1e18):
            raise ProfileError(
                f"{source}: line {number} is not 'frame;frame;frame count' (folded stack format)"
            )
        names = [clean_text(part.strip()) or "(unknown)" for part in head.strip().split(";")]
        if len(names) > MAX_STACK_DEPTH:
            raise ProfileError(f"{source}: line {number} has more than {MAX_STACK_DEPTH} frames")
        idxs = []
        for name in names:
            idx = frame_index.get(name)
            if idx is None:
                idx = frame_index[name] = len(frames)
                frames.append(Frame(name, "", 0))
            idxs.append(idx)
        key = tuple(idxs)
        merged[key] = merged.get(key, 0.0) + count
    if not merged:
        raise ProfileError(f"{source}: no stacks found (empty file?)")
    stacks = [Stack("", key, round(count), count) for key, count in merged.items() if count > 0]
    meta = {"source": "folded", "weights_are_counts": True}
    return Profile(meta=meta, frames=frames, stacks=stacks, blocks=[])


def load_profile(path: str) -> Profile:
    """Load a profile from a sampleprof JSON file or a folded-stack text file."""
    text = read_text_capped(path)
    stripped = text.lstrip()
    if not stripped:
        raise ProfileError(f"{path}: file is empty")
    if stripped.startswith("{"):
        profile = Profile.from_json(text, path)
    else:
        profile = parse_folded(text, path)
    if not profile.stacks or profile.total_seconds <= 0:
        raise ProfileError(f"{path}: profile contains no samples")
    return profile
