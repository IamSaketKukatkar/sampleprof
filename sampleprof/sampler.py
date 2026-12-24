"""The sampler: a background thread that photographs every thread's call stack.

How it works, in order:

1. ``start()`` launches one daemon thread.
2. That thread sleeps for one sampling interval (10 ms at the default 100 Hz,
   randomly stretched or shrunk by up to 30 % so it cannot fall into step with
   a program that itself does something every 10 ms).
3. It wakes, calls ``sys._current_frames()`` to get the innermost frame of
   every thread, and walks each frame's ``f_back`` chain to the outermost
   caller. Each walk becomes a tuple of code-object ids: one call stack.
4. It notes how long it has been since the previous sample. That gap is the
   sample's weight in seconds. When the sampler is on time every gap is about
   one interval, and weighting by time is the same as counting samples. When
   the sampler is *late* (a C function held the interpreter lock for 300 ms)
   the gap is 300 ms, and whatever is on the stack at the end of it gets the
   300 ms it kept everyone else waiting for, instead of being counted once.
5. ``stop()`` joins the thread and turns the raw ids into a :class:`Profile`.

The loop body is deliberately plain: local variables, no attribute lookups
that can be hoisted, no allocation beyond the stack tuple. It runs while
holding the interpreter lock, so every microsecond in it is a microsecond the
profiled program does not get.
"""

from __future__ import annotations

import datetime
import math
import os
import platform
import random
import sys
import threading
import time
from array import array
from types import CodeType

from .idle import is_idle
from .model import Frame, Profile, ProfileError, Stack, clean_text

DEFAULT_RATE_HZ = 100.0
MAX_RATE_HZ = 10_000.0
MIN_RATE_HZ = 0.1
JITTER_FRACTION = 0.3  # each interval is drawn uniformly from interval * [0.7, 1.3]
MAX_WALK_DEPTH = 1024  # frames kept per stack, counted from the innermost
MAX_BLOCKS = 20  # time slices stored for the diff's noise estimate
MIN_TICKS_PER_BLOCK = 25
MODES = ("wall", "cpu")

_PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__)) + os.sep
_TRUNCATED = 0  # marker placed at the root of a stack that was cut at MAX_WALK_DEPTH


def validate_rate(rate: float) -> float:
    if isinstance(rate, bool) or not isinstance(rate, (int, float)) or not math.isfinite(rate):
        raise ProfileError("sampling rate must be a number")
    if not MIN_RATE_HZ <= rate <= MAX_RATE_HZ:
        raise ProfileError(
            f"sampling rate must be between {MIN_RATE_HZ:g} and {MAX_RATE_HZ:g} Hz, got {rate:g}"
        )
    return float(rate)


class Sampler:
    """Samples all threads of this process until stopped. Use once."""

    def __init__(
        self,
        rate: float = DEFAULT_RATE_HZ,
        mode: str = "wall",
        *,
        jitter: bool = True,
        seed: int | None = None,
        gil_interval: float | None = None,
    ) -> None:
        self.rate = validate_rate(rate)
        if mode not in MODES:
            raise ProfileError(f"mode must be one of {', '.join(MODES)}, got {mode!r}")
        if gil_interval is not None and not 1e-6 <= gil_interval <= 1.0:
            raise ProfileError("GIL switch interval must be between 0.000001 and 1 second")
        self.mode = mode
        self.jitter = bool(jitter)
        self.gil_interval = gil_interval
        self._seed = seed
        self._interval = 1.0 / self.rate
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._finished = False
        # Raw recording, filled by the sampler thread only.
        self._stack_ids: dict[tuple[int, ...], int] = {}
        self._codes: dict[int, CodeType] = {}  # id -> code; also keeps the ids stable
        self._thread_names: dict[int, str] = {}
        self._ev_stack = array("L")  # one stack id per (wake-up, thread)
        self._tick_first = array("L")  # index into _ev_stack where each wake-up starts
        self._tick_gap = array("d")  # seconds since the previous wake-up
        self._idle_seconds = 0.0
        self._sampler_cpu = 0.0
        self._t_start = 0.0
        self._t_last = 0.0
        self._started_at = ""
        self._old_switch: float | None = None
        self._error: BaseException | None = None

    # ---- control ----------------------------------------------------------

    def start(self) -> None:
        if self._thread is not None:
            raise RuntimeError("this Sampler was already started; create a new one")
        self._started_at = datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")
        if self.gil_interval is not None:
            self._old_switch = sys.getswitchinterval()
            sys.setswitchinterval(self.gil_interval)
        self._t_start = self._t_last = time.perf_counter()
        self._thread = threading.Thread(target=self._run, name="sampleprof-sampler", daemon=True)
        self._thread.start()

    def stop(self) -> Profile:
        if self._thread is None:
            raise RuntimeError("this Sampler was never started")
        if not self._finished:
            self._stop_event.set()
            self._thread.join()
            self._finished = True
            if self._old_switch is not None:
                sys.setswitchinterval(self._old_switch)
        if self._error is not None:
            raise ProfileError(f"the sampler thread failed: {self._error!r}")
        return self._build_profile()

    # ---- the hot loop -----------------------------------------------------

    def _run(self) -> None:
        try:
            self._loop()
        except BaseException as exc:  # noqa: BLE001 - reported by stop(), never lost
            self._error = exc

    def _loop(self) -> None:
        perf = time.perf_counter
        sleep = time.sleep
        current_frames = sys._current_frames
        me = threading.get_ident()
        wait = self._stop_event.wait
        stopped = self._stop_event.is_set
        stack_ids = self._stack_ids
        codes = self._codes
        names = self._thread_names
        ev_append = self._ev_stack.append
        first_append = self._tick_first.append
        gap_append = self._tick_gap.append
        ev = self._ev_stack
        interval = self._interval
        uniform = random.Random(self._seed).uniform
        lo, hi = (1 - JITTER_FRACTION, 1 + JITTER_FRACTION) if self.jitter else (1.0, 1.0)
        skip_idle = self.mode == "cpu"
        max_depth = MAX_WALK_DEPTH
        cpu_start = _thread_cpu_time()
        idle = 0.0
        last = self._t_start
        deadline = last + interval * uniform(lo, hi)
        while True:
            delay = deadline - perf()
            if delay > 0:
                if wait(delay):
                    break
            else:
                # Behind schedule. Still let go of the interpreter lock once,
                # so the program runs between two samples; how soon we get
                # the lock back is what really limits the rate.
                if stopped():
                    break
                sleep(0)
            frames = current_frames()
            now = perf()
            gap = now - last
            last = now
            first_append(len(ev))
            gap_append(gap)
            for tid, frame in frames.items():
                if tid == me:
                    continue
                if skip_idle and is_idle(frame):
                    idle += gap
                    continue
                key = [tid]
                depth = 0
                while frame is not None:
                    code = frame.f_code
                    cid = id(code)
                    if cid not in codes:
                        codes[cid] = code
                    key.append(cid)
                    frame = frame.f_back
                    depth += 1
                    if depth >= max_depth and frame is not None:
                        key.append(_TRUNCATED)
                        break
                stack = tuple(key)
                sid = stack_ids.get(stack)
                if sid is None:
                    sid = stack_ids[stack] = len(stack_ids)
                    if tid not in names:
                        names[tid] = _thread_name(tid)
                ev_append(sid)
            # Drop the frame references before sleeping: a held frame keeps
            # its local variables (possibly large) alive.
            frame = None
            del frames
            deadline += interval * uniform(lo, hi)
            if deadline < now - interval:
                # More than a whole interval behind (something held the lock
                # for a long time). Do not fire a burst of catch-up samples;
                # restart the schedule from now.
                deadline = now + interval * uniform(lo, hi)
        self._t_last = last
        self._idle_seconds = idle
        self._sampler_cpu = _thread_cpu_time() - cpu_start

    # ---- turning raw ids into a Profile ---------------------------------

    def _build_profile(self) -> Profile:
        ticks = len(self._tick_gap)
        duration = self._t_last - self._t_start
        n_blocks = min(MAX_BLOCKS, ticks // MIN_TICKS_PER_BLOCK)
        if n_blocks < 3:
            n_blocks = 0

        # 1. Add up samples and seconds per raw stack id, overall and per block.
        n_raw = len(self._stack_ids)
        samples = [0] * n_raw
        seconds = [0.0] * n_raw
        raw_blocks: list[dict[int, float]] = [{} for _ in range(n_blocks)]
        ev = self._ev_stack
        elapsed = 0.0
        for t in range(ticks):
            gap = self._tick_gap[t]
            start = self._tick_first[t]
            end = self._tick_first[t + 1] if t + 1 < ticks else len(ev)
            block = None
            if n_blocks and duration > 0:
                middle = elapsed + gap / 2
                block = raw_blocks[min(n_blocks - 1, int(middle / duration * n_blocks))]
            elapsed += gap
            for i in range(start, end):
                sid = ev[i]
                samples[sid] += 1
                seconds[sid] += gap
                if block is not None:
                    block[sid] = block.get(sid, 0.0) + gap

        # 2. Translate code ids to Frame rows; hide the profiler's own frames.
        frame_index: dict[Frame, int] = {}
        frames: list[Frame] = []

        def intern(frame: Frame) -> int:
            idx = frame_index.get(frame)
            if idx is None:
                idx = frame_index[frame] = len(frames)
                frames.append(frame)
            return idx

        merged: dict[tuple[str, tuple[int, ...]], int] = {}
        stacks: list[Stack] = []
        raw_to_final: dict[int, int] = {}
        for key, sid in self._stack_ids.items():
            tid, ids = key[0], key[1:]
            rows: list[Frame] = []
            for cid in reversed(ids):  # stored innermost-first; we want root-first
                if cid == _TRUNCATED:
                    rows.append(Frame("(deeper frames cut off)", "", 0))
                else:
                    code = self._codes[cid]
                    name = getattr(code, "co_qualname", code.co_name)
                    rows.append(
                        Frame(clean_text(name), clean_text(code.co_filename), code.co_firstlineno)
                    )
            rows = _strip_internal(rows)
            if not rows or samples[sid] == 0:
                continue
            thread = clean_text(self._thread_names.get(tid, f"thread-{tid}"))
            final_key = (thread, tuple(map(intern, rows)))
            idx = merged.get(final_key)
            if idx is None:
                idx = merged[final_key] = len(stacks)
                stacks.append(Stack(final_key[0], final_key[1], 0, 0.0))
            stacks[idx].samples += samples[sid]
            stacks[idx].seconds += seconds[sid]
            raw_to_final[sid] = idx

        blocks: list[dict[int, float]] = []
        for raw in raw_blocks:
            block: dict[int, float] = {}
            for sid, sec in raw.items():
                idx = raw_to_final.get(sid)
                if idx is not None:
                    block[idx] = block.get(idx, 0.0) + sec
            blocks.append(block)

        meta = {
            "sampleprof_version": _version(),
            "started_at": self._started_at,
            "mode": self.mode,
            "requested_hz": self.rate,
            "achieved_hz": round(ticks / duration, 3) if duration > 0 else 0.0,
            "jitter": self.jitter,
            "wakeups": ticks,
            "duration_seconds": round(duration, 6),
            "idle_seconds_skipped": round(self._idle_seconds, 6),
            "sampler_cpu_seconds": round(self._sampler_cpu, 6),
            "gil_switch_interval": self.gil_interval or sys.getswitchinterval(),
            "python": platform.python_version(),
            "implementation": platform.python_implementation(),
            "gil_enabled": _gil_enabled(),
            "platform": sys.platform,
        }
        return Profile(meta=meta, frames=frames, stacks=stacks, blocks=blocks)


class profile:  # noqa: N801 - lower-case on purpose: reads as ``with sampleprof.profile():``
    """Context manager: profile the ``with`` block; the result is in ``.result``."""

    def __init__(self, rate: float = DEFAULT_RATE_HZ, mode: str = "wall", **options) -> None:
        self._sampler = Sampler(rate, mode, **options)
        self.result: Profile | None = None

    def __enter__(self) -> profile:
        self._sampler.start()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.result = self._sampler.stop()


# ---- helpers --------------------------------------------------------------


def _is_ours(frame: Frame) -> bool:
    return frame.file.startswith(_PACKAGE_DIR)


def _is_runpy(frame: Frame) -> bool:
    file = frame.file
    return file == "<frozen runpy>" or file.replace("\\", "/").endswith("/runpy.py")


def _strip_internal(rows: list[Frame]) -> list[Frame]:
    """Remove the profiler's own frames from a root-first stack.

    Under ``sampleprof run`` the main thread's stack starts with the launcher,
    our CLI, ``run_target`` and the ``runpy`` frames it calls; everything up
    to the user's first frame is dropped. If our code shows up further in (the
    user's thread is inside ``stop()``), the stack is cut there. ``runpy``
    frames that are not under ``run_target`` belong to the user (for example
    ``python -m pytest``) and are kept.
    """
    start = 0
    for i, row in enumerate(rows):
        if row.name == "run_target" and _is_ours(row):
            start = i + 1
            while start < len(rows) and (_is_ours(rows[start]) or _is_runpy(rows[start])):
                start += 1
            break
    end = start
    while end < len(rows) and not _is_ours(rows[end]):
        end += 1
    return rows[start:end]


def _thread_name(tid: int) -> str:
    for thread in threading.enumerate():
        if thread.ident == tid:
            return thread.name
    return f"thread-{tid}"


def _thread_cpu_time() -> float:
    try:
        return time.thread_time()
    except (AttributeError, OSError):  # not available on every platform
        return 0.0


def _gil_enabled() -> bool:
    check = getattr(sys, "_is_gil_enabled", None)
    return bool(check()) if check is not None else True


def _version() -> str:
    from . import __version__

    return __version__
