"""Shared test helpers. All profiles built here are synthetic and labelled so."""

from __future__ import annotations

import random
import time

import pytest

from sampleprof.model import Frame, Profile, Stack


def make_profile(
    stacks: dict[tuple[str, ...], float],
    *,
    blocks: int = 0,
    noise: float = 0.0,
    seed: int = 1,
    file: str = "/work/app.py",
    mode: str = "wall",
) -> Profile:
    """A synthetic profile: ``{("main", "work"): seconds, ...}``.

    With ``blocks`` > 0 the seconds are spread over that many time slices,
    each stack's slice jittered by up to ``noise`` (a fraction) so the diff's
    t-test has realistic slice-to-slice spread to work with.
    """
    rng = random.Random(seed)
    frames: list[Frame] = []
    index: dict[str, int] = {}

    def idx(name: str) -> int:
        if name not in index:
            index[name] = len(frames)
            frames.append(Frame(name, file, 10 * (len(frames) + 1)))
        return index[name]

    out_stacks = []
    out_blocks: list[dict[int, float]] = [{} for _ in range(blocks)]
    for names, seconds in stacks.items():
        number = len(out_stacks)
        total = 0.0
        if blocks:
            for block in out_blocks:
                part = max(0.0, seconds / blocks * (1 + rng.uniform(-noise, noise)))
                block[number] = part
                total += part
        else:
            total = seconds
        out_stacks.append(
            Stack("MainThread", tuple(idx(n) for n in names), round(total * 100), total)
        )
    meta = {
        "mode": mode,
        "requested_hz": 100.0,
        "achieved_hz": 100.0,
        "wakeups": sum(s.samples for s in out_stacks),
        "duration_seconds": sum(s.seconds for s in out_stacks),
        "python": "3.12.0",
        "platform": "test",
        "synthetic": True,
    }
    return Profile(meta=meta, frames=frames, stacks=out_stacks, blocks=out_blocks)


def spin(seconds: float) -> int:
    """Burn CPU in pure Python."""
    end = time.perf_counter() + seconds
    n = 0
    while time.perf_counter() < end:
        n += 1
    return n


@pytest.fixture
def profile_file(tmp_path):
    """Write a synthetic profile to disk and return a function that does so."""

    def write(profile: Profile, name: str = "p.json") -> str:
        path = tmp_path / name
        profile.save(str(path))
        return str(path)

    return write
