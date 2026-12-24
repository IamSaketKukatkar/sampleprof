"""Real workloads built from the Python standard library.

The input data is the standard library's own source code (every top-level
``.py`` file of the running interpreter, in sorted order), so the workloads
are public, deterministic and available on every machine.

Each workload has ``setup(scale)`` (not timed, not profiled) and
``run(data, clock=None)``. Every workload is split into a few *phases*, each
one a named function in this file. When ``clock`` is a dict, ``run`` puts a
stopwatch (``time.perf_counter``) around each phase and adds the seconds to
it. A handful of stopwatch calls cost nothing measurable, so those phase
times are the ground truth that both profilers are compared with.
"""

from __future__ import annotations

import ast
import difflib
import json
import os
import re
import sysconfig
import time


def stdlib_sources(max_bytes: int) -> list[tuple[str, str]]:
    """(file name, text) of top-level stdlib modules, sorted, up to ``max_bytes``."""
    folder = sysconfig.get_path("stdlib")
    out, used = [], 0
    for name in sorted(os.listdir(folder)):
        if not name.endswith(".py"):
            continue
        try:
            with open(os.path.join(folder, name), encoding="utf-8") as handle:
                text = handle.read()
        except (OSError, UnicodeDecodeError):
            continue
        out.append((name, text))
        used += len(text)
        if used >= max_bytes:
            break
    return out


def _to_plain(node):
    """An AST as nested dicts and lists: a big, deep, realistic JSON document."""
    if isinstance(node, ast.AST):
        out = {"_type": type(node).__name__}
        for field, value in ast.iter_fields(node):
            out[field] = _to_plain(value)
        return out
    if isinstance(node, list):
        return [_to_plain(x) for x in node]
    if isinstance(node, (str, int, float, bool)) or node is None:
        return node
    return repr(node)  # bytes, complex, Ellipsis


def _timed(clock, func, *args):
    """Call ``func(*args)``; with a clock, also add its duration under its name."""
    if clock is None:
        return func(*args)
    t0 = time.perf_counter()
    out = func(*args)
    clock[func.__name__] = clock.get(func.__name__, 0.0) + time.perf_counter() - t0
    return out


# ---- json -------------------------------------------------------------------


def json_setup(scale: float):
    sources = stdlib_sources(int(1_800_000 * scale))
    return [_to_plain(ast.parse(text)) for _, text in sources]


def json_encode_pretty(document) -> str:
    # indent= makes json use its pure-Python encoder.
    return json.dumps(document, indent=1, sort_keys=True)


def json_decode(text: str):
    return json.loads(text)  # C scanner


def json_encode_compact(document) -> str:
    return json.dumps(document)  # C encoder


def json_run(document, clock=None) -> int:
    text = _timed(clock, json_encode_pretty, document)
    back = _timed(clock, json_decode, text)
    compact = _timed(clock, json_encode_compact, back)
    return len(text) + len(compact)


# ---- regular expressions ------------------------------------------------------

PATTERNS = (r"\bdef\s+(\w+)\s*\(", r"\b[A-Z][a-z]+[A-Z]\w*\b", r"#[^\n]*", r"\d+\.\d+")


def regex_setup(scale: float):
    sources = stdlib_sources(int(7_500_000 * scale))
    text = "\n".join(t for _, t in sources)
    words = sorted(set(re.findall(r"[a-z_]{4,12}", text)))[: int(12_500 * scale)]
    return text, words


def regex_compile_many(words) -> int:
    # Compiling is pure Python (re._parser, re._compiler): one pattern per word.
    total = 0
    for word in words:
        pattern = re.compile(rf"\b(?:{word}|{word[::-1]})_?(\w{{0,3}})\s*(?=\(|=)")
        total += pattern.groups
    return total


def regex_substitute(text: str) -> int:
    # Matching is C, with a Python callback for every match.
    return sum(len(re.sub(pattern, _shout, text)) for pattern in PATTERNS)


def regex_find_all(text: str) -> int:
    # Matching is C from start to finish: one long call per pattern.
    return sum(len(re.findall(pattern, text)) for pattern in PATTERNS)


def _shout(match) -> str:
    return match.group(0).upper()


def regex_run(data, clock=None) -> int:
    text, words = data
    re.purge()
    total = _timed(clock, regex_compile_many, words)
    total += _timed(clock, regex_substitute, text)
    total += _timed(clock, regex_find_all, text)
    return total


# ---- ast ----------------------------------------------------------------------


class _Counter(ast.NodeVisitor):
    def __init__(self) -> None:
        self.names = 0
        self.calls = 0

    def visit_Name(self, node):  # noqa: N802 - ast.NodeVisitor naming
        self.names += 1

    def visit_Call(self, node):  # noqa: N802
        self.calls += 1
        self.generic_visit(node)


def _wasteful_visit_name(self, node) -> None:
    """A deliberately slow ``visit_Name``, used to demonstrate ``sampleprof diff``."""
    self.names += len(sorted(set(node.id * 20))) > 0


# Setting SAMPLEPROF_DEMO_REGRESSION=1 swaps in the slow method. When it is
# not set, nothing in the workload changes, not even by one instruction.
if os.environ.get("SAMPLEPROF_DEMO_REGRESSION"):
    _Counter.visit_Name = _wasteful_visit_name


def ast_setup(scale: float):
    return stdlib_sources(int(3_500_000 * scale))


def ast_parse(text: str, name: str):
    return ast.parse(text, filename=name)  # C parser, one long call per file


def ast_walk_count(tree) -> int:
    return sum(1 for _ in ast.walk(tree))  # Python generator


def ast_visit(tree) -> int:
    counter = _Counter()
    counter.visit(tree)  # Python visitor dispatch
    return counter.names + counter.calls


def ast_unparse(tree) -> int:
    return len(ast.unparse(tree))  # Python, deeply recursive


def ast_run(sources, clock=None) -> int:
    total = 0
    for name, text in sources:
        tree = _timed(clock, ast_parse, text, name)
        total += _timed(clock, ast_walk_count, tree)
        total += _timed(clock, ast_visit, tree)
        total += _timed(clock, ast_unparse, tree)
    return total


# ---- difflib ------------------------------------------------------------------


def difflib_setup(scale: float):
    """Pairs of (original lines, edited lines): every 9th line dropped, every 5th changed."""
    pairs = []
    for _, text in stdlib_sources(int(3_600_000 * scale)):
        old = text.splitlines()
        new = []
        for i, line in enumerate(old):
            if i % 9 == 4:
                continue
            new.append(line.replace("self", "this").replace("(", "( ") if i % 5 == 0 else line)
        pairs.append((old, new))
    return pairs


def difflib_unified(old, new) -> int:
    return sum(1 for _ in difflib.unified_diff(old, new, lineterm=""))


def difflib_char_level(old, new) -> int:
    return sum(1 for _ in difflib.ndiff(old[:400], new[:400]))  # pure Python


def difflib_run(pairs, clock=None) -> int:
    total = 0
    for old, new in pairs:
        total += _timed(clock, difflib_unified, old, new)
        total += _timed(clock, difflib_char_level, old, new)
    return total


WORKLOADS = {
    "json": (json_setup, json_run),
    "regex": (regex_setup, regex_run),
    "ast": (ast_setup, ast_run),
    "difflib": (difflib_setup, difflib_run),
}

PHASES = {
    "json": ("json_encode_pretty", "json_decode", "json_encode_compact"),
    "regex": ("regex_compile_many", "regex_substitute", "regex_find_all"),
    "ast": ("ast_parse", "ast_walk_count", "ast_visit", "ast_unparse"),
    "difflib": ("difflib_unified", "difflib_char_level"),
}
