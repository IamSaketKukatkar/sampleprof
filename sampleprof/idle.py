"""Guessing whether a thread is blocked ("idle") rather than using the CPU.

This is a heuristic and it is important to be honest about that. A pure-Python
profiler cannot ask the operating system "is this thread running right now?"
without native code, and it cannot see C functions on the stack. All it has is
the innermost *Python* frame of each thread. So the guess has two parts:

1. **Known waiting functions.** If the innermost Python frame is one of a
   short list of standard-library functions that exist only to wait (for
   example ``Condition.wait`` in ``threading.py`` or ``select`` in
   ``selectors.py``), the thread is called idle.

2. **A peek at the bytecode.** Blocking C functions such as ``time.sleep`` or
   ``lock.acquire`` leave no frame of their own, so the innermost frame is the
   *caller*. The frame does remember which instruction it is paused on. If that
   instruction is a plain call, and the name being called is on a short list of
   blocking names (``sleep``, ``acquire``, ``recv``, ...), the thread is called
   idle. The check is by *name only*: a user function called ``sleep`` that
   burns CPU would be wrongly hidden, and a blocking call made through an
   alias (``snooze = time.sleep``) is missed. When unsure the answer is
   "not idle", so the usual failure is showing waiting time, not hiding work.
"""

from __future__ import annotations

import dis
from types import CodeType, FrameType

# (file name, function name) of pure-Python functions whose whole job is to wait.
KNOWN_IDLE_FUNCTIONS: frozenset[tuple[str, str]] = frozenset(
    {
        ("threading.py", "wait"),  # Condition.wait / Event.wait / queue.Queue.get
        ("threading.py", "_wait_for_tstate_lock"),  # Thread.join up to Python 3.12
        ("threading.py", "join"),  # Thread.join from Python 3.13
        ("threading.py", "_shutdown"),  # main thread waiting for other threads at exit
        ("selectors.py", "select"),  # asyncio event loop and socketserver when nothing is ready
        ("socket.py", "accept"),
        ("socket.py", "readinto"),
        ("ssl.py", "read"),
        ("ssl.py", "do_handshake"),
        ("subprocess.py", "_try_wait"),
        ("subprocess.py", "_wait"),
        ("subprocess.py", "_communicate"),
        ("thread.py", "_worker"),  # concurrent.futures worker waiting for a job
        ("connection.py", "_recv"),  # multiprocessing pipes
        ("connection.py", "_poll"),
        ("connection.py", "wait"),
        ("windows_events.py", "_poll"),  # asyncio on Windows
        ("queues.py", "get"),  # multiprocessing.Queue.get
    }
)

# Names of blocking C-level callables recognised by the bytecode peek. Names
# that are also common non-blocking methods (join, get, read, wait) are left
# out on purpose: ",".join(parts) must never be mistaken for Thread.join().
BLOCKING_CALL_NAMES: frozenset[str] = frozenset(
    {"sleep", "acquire", "recv", "recv_into", "recvfrom", "accept", "select", "poll", "waitpid"}
)

_NAME_LOADS = frozenset({"LOAD_ATTR", "LOAD_METHOD", "LOAD_GLOBAL", "LOAD_NAME"})
# Instructions that push exactly one already-computed value (or nothing), so
# counting them tells us how many simple arguments sit above the callable.
_PUSH_ONE = frozenset(
    {
        "LOAD_CONST",
        "LOAD_SMALL_INT",
        "LOAD_FAST",
        "LOAD_FAST_BORROW",
        "LOAD_FAST_CHECK",
        "LOAD_DEREF",
        "LOAD_CLOSURE",
    }
)
_PUSH_TWO = frozenset({"LOAD_FAST_LOAD_FAST", "LOAD_FAST_BORROW_LOAD_FAST_BORROW"})
_PUSH_NONE = frozenset({"PUSH_NULL", "PRECALL", "CACHE", "NOP", "EXTENDED_ARG"})

# code object -> {instruction offset: name being called, or None}
_call_cache: dict[CodeType, dict[int, str | None]] = {}


def is_idle(frame: FrameType) -> bool:
    """Best guess: is the thread whose innermost Python frame is ``frame`` blocked?"""
    code = frame.f_code
    filename = code.co_filename
    cut = max(filename.rfind("/"), filename.rfind("\\"))
    if (filename[cut + 1 :], code.co_name) in KNOWN_IDLE_FUNCTIONS:
        return True
    return called_name(code, frame.f_lasti) in BLOCKING_CALL_NAMES


def called_name(code: CodeType, lasti: int) -> str | None:
    """Name of the callable a frame paused at offset ``lasti`` is calling, if clear.

    Returns ``None`` unless the instruction is a plain ``CALL`` whose callable
    was loaded by name and whose arguments are all simple values. Anything
    more complicated is treated as "do not know".
    """
    table = _call_cache.get(code)
    if table is None:
        table = _call_cache[code] = _build_call_table(code)
    return table.get(lasti)


def _build_call_table(code: CodeType) -> dict[int, str | None]:
    table: dict[int, str | None] = {}
    try:
        instructions = list(dis.get_instructions(code))
    except Exception:  # noqa: BLE001 - odd bytecode must never break sampling
        return table
    for i, ins in enumerate(instructions):
        if ins.opname != "CALL":
            continue
        argc = ins.arg or 0
        pushed = 0
        name: str | None = None
        for prev in reversed(instructions[max(0, i - 16) : i]):
            op = prev.opname
            if op in _PUSH_NONE:
                continue
            if op in _PUSH_ONE:
                pushed += 1
            elif op in _PUSH_TWO:
                pushed += 2
            elif op in _NAME_LOADS:
                if pushed == argc and isinstance(prev.argval, str):
                    name = prev.argval
                break
            else:
                break
        table[ins.offset] = name
    return table
