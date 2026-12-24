"""The profile data model and its JSON file format.

A profile is three tables:

* ``frames``: every distinct function seen (name, file, first line).
* ``stacks``: every distinct call stack seen, as a list of frame numbers from
  the outermost caller to the function that was running, with how many times
  it was sampled (``samples``) and how much time those samples stand for
  (``seconds``).
* ``blocks``: the same seconds again, but split into consecutive slices of the
  run. ``sampleprof diff`` uses the slice-to-slice spread as its noise estimate.

The loader trusts nothing: a profile file may come from another machine or be
hand-edited, so every field is type- and range-checked before use.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from typing import Any

FORMAT_NAME = "sampleprof"
FORMAT_VERSION = 1
MAX_STACK_DEPTH = 4096  # far above Python's default recursion limit of 1000
MAX_TEXT = 4096  # longest function name / file path kept, in characters


class ProfileError(Exception):
    """An expected, user-facing failure (bad file, bad value). Never a bug."""


@dataclass(frozen=True, slots=True)
class Frame:
    """One function: qualified name, source file and first line number."""

    name: str
    file: str
    line: int

    @property
    def short_file(self) -> str:
        """The last two path components, enough to recognise a file at a glance."""
        if not self.file:
            return ""
        parts = self.file.replace("\\", "/").split("/")
        return "/".join(parts[-2:]) if len(parts) > 1 else parts[0]

    @property
    def label(self) -> str:
        """Human-readable name used in tables, folded stacks and flame graphs."""
        if not self.file:
            return self.name
        return f"{self.name} ({self.short_file}:{self.line})"

    @property
    def identity(self) -> tuple[str, str]:
        """Key used to match a function between two profiles.

        The line number is left out on purpose: editing code above a function
        moves it, and a moved function is still the same function.
        """
        return (self.name, self.file)


@dataclass(slots=True)
class Stack:
    """One distinct call stack of one thread, root first, with its weight."""

    thread: str
    frames: tuple[int, ...]
    samples: int
    seconds: float


@dataclass(slots=True)
class Profile:
    meta: dict[str, Any] = field(default_factory=dict)
    frames: list[Frame] = field(default_factory=list)
    stacks: list[Stack] = field(default_factory=list)
    # blocks[b] maps a stack number to the seconds it was seen in time slice b.
    blocks: list[dict[int, float]] = field(default_factory=list)

    # ---- totals -----------------------------------------------------------

    @property
    def total_samples(self) -> int:
        return sum(s.samples for s in self.stacks)

    @property
    def total_seconds(self) -> float:
        return math.fsum(s.seconds for s in self.stacks)

    def weight_of(self, stack: Stack, weight: str) -> float:
        """A stack's weight in the chosen unit: ``"time"`` or ``"samples"``."""
        return stack.seconds if weight == "time" else float(stack.samples)

    def total(self, weight: str) -> float:
        return self.total_seconds if weight == "time" else float(self.total_samples)

    # ---- JSON -------------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        return {
            "format": FORMAT_NAME,
            "version": FORMAT_VERSION,
            "meta": self.meta,
            "frames": [{"name": f.name, "file": f.file, "line": f.line} for f in self.frames],
            "stacks": [
                {
                    "thread": s.thread,
                    "frames": list(s.frames),
                    "samples": s.samples,
                    "seconds": round(s.seconds, 6),
                }
                for s in self.stacks
            ],
            "blocks": [
                [[idx, round(sec, 6)] for idx, sec in sorted(block.items())]
                for block in self.blocks
            ],
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, separators=(",", ":")) + "\n"

    def save(self, path: str) -> None:
        from .fileio import write_text

        write_text(path, self.to_json())

    @classmethod
    def from_json(cls, text: str, source: str = "profile") -> Profile:
        try:
            data = json.loads(text)
        except RecursionError:
            raise ProfileError(f"{source}: JSON is nested too deeply") from None
        except ValueError as exc:
            raise ProfileError(f"{source}: not valid JSON ({exc})") from None
        return cls.from_dict(data, source)

    @classmethod
    def from_dict(cls, data: Any, source: str = "profile") -> Profile:
        def bad(why: str) -> ProfileError:
            return ProfileError(f"{source}: not a sampleprof profile ({why})")

        if not isinstance(data, dict) or data.get("format") != FORMAT_NAME:
            raise bad('missing "format": "sampleprof"')
        version = data.get("version")
        if version != FORMAT_VERSION:
            raise bad(f"unsupported version {version!r}, this build reads version 1")
        meta = data.get("meta", {})
        if not isinstance(meta, dict):
            raise bad('"meta" must be an object')
        raw_frames = data.get("frames")
        raw_stacks = data.get("stacks")
        raw_blocks = data.get("blocks", [])
        if not isinstance(raw_frames, list) or not isinstance(raw_stacks, list):
            raise bad('"frames" and "stacks" must be lists')
        if not isinstance(raw_blocks, list):
            raise bad('"blocks" must be a list')

        frames: list[Frame] = []
        for i, item in enumerate(raw_frames):
            if not isinstance(item, dict):
                raise bad(f"frame {i} is not an object")
            name, file, line = item.get("name"), item.get("file", ""), item.get("line", 0)
            if not isinstance(name, str) or not isinstance(file, str) or not _is_int(line):
                raise bad(f"frame {i} has a wrong field type")
            frames.append(Frame(clean_text(name), clean_text(file), max(0, line)))

        stacks: list[Stack] = []
        for i, item in enumerate(raw_stacks):
            if not isinstance(item, dict):
                raise bad(f"stack {i} is not an object")
            thread = item.get("thread", "")
            idxs = item.get("frames")
            samples = item.get("samples")
            seconds = item.get("seconds")
            if not isinstance(thread, str) or not isinstance(idxs, list):
                raise bad(f"stack {i} has a wrong field type")
            if not idxs or len(idxs) > MAX_STACK_DEPTH:
                raise bad(f"stack {i} is empty or deeper than {MAX_STACK_DEPTH} frames")
            if not all(_is_int(x) and 0 <= x < len(frames) for x in idxs):
                raise bad(f"stack {i} points at a frame that does not exist")
            if not _is_int(samples) or samples < 0:
                raise bad(f"stack {i} has a bad sample count")
            if not _is_number(seconds) or seconds < 0:
                raise bad(f"stack {i} has a bad duration")
            stacks.append(Stack(clean_text(thread), tuple(idxs), samples, float(seconds)))

        blocks: list[dict[int, float]] = []
        for b, raw in enumerate(raw_blocks):
            if not isinstance(raw, list):
                raise bad(f"block {b} is not a list")
            block: dict[int, float] = {}
            for pair in raw:
                ok = isinstance(pair, list) and len(pair) == 2
                if not ok or not _is_int(pair[0]) or not _is_number(pair[1]):
                    raise bad(f"block {b} has a malformed entry")
                if not 0 <= pair[0] < len(stacks) or pair[1] < 0:
                    raise bad(f"block {b} has an out-of-range entry")
                block[pair[0]] = block.get(pair[0], 0.0) + float(pair[1])
            blocks.append(block)
        return cls(meta=meta, frames=frames, stacks=stacks, blocks=blocks)


def clean_text(text: str) -> str:
    """Make a name or path safe to print and to store as UTF-8.

    File paths can legally contain line breaks, control characters and (on
    POSIX) bytes that are not valid text, which Python represents as lone
    surrogates. Left alone, those break tables, the one-line-per-stack folded
    format, and UTF-8 encoding itself.
    """
    if text.isascii() and text.isprintable():
        return text[:MAX_TEXT]
    text = text.encode("utf-8", "backslashreplace").decode("utf-8")
    return "".join(ch if ch >= " " and ch != "\x7f" else " " for ch in text)[:MAX_TEXT]


def _is_int(value: Any) -> bool:
    # bool is a subclass of int; True must not pass as a frame number.
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(value)
