"""Command line: ``sampleprof run | top | folded | flame | diff``.

Exit codes: 0 success, 1 the ``diff --fail-above`` gate failed, 2 usage error
or unreadable input, 130 interrupted with Ctrl-C. ``run`` is the exception:
it exits with the profiled program's own exit code, so wrapping a command in
``sampleprof run`` does not change what a shell script or CI job sees.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys

from . import __version__
from .analyze import WEIGHTS, load_profile, to_folded
from .diff import METRICS, diff_profiles
from .fileio import write_text
from .html import diff_html, flame_html
from .model import ProfileError
from .report import describe, diff_rows, format_diff, format_top, top_rows
from .runner import run_target
from .sampler import DEFAULT_RATE_HZ, MODES, Sampler, validate_rate

EXIT_OK, EXIT_GATE, EXIT_USAGE, EXIT_INTERRUPTED = 0, 1, 2, 130

_RUN_VALUE_OPTIONS = {"--rate", "--mode", "--out", "-o", "--gil-interval"}


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # one plain line instead of a usage dump
        print(f"sampleprof: error: {message} (try --help)", file=sys.stderr)
        raise SystemExit(EXIT_USAGE)


def _number(text: str, what: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{what} must be a number, got {text!r}") from None
    if not math.isfinite(value):
        raise argparse.ArgumentTypeError(f"{what} must be a finite number")
    return value


def _rate(text: str) -> float:
    try:
        return validate_rate(_number(text, "sampling rate"))
    except ProfileError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def _gil_interval(text: str) -> float:
    value = _number(text, "--gil-interval")
    if not 1e-6 <= value <= 1.0:
        raise argparse.ArgumentTypeError("--gil-interval must be between 0.000001 and 1 second")
    return value


def _limit(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"--limit must be a whole number, got {text!r}") from None
    if value < 0:
        raise argparse.ArgumentTypeError("--limit must be 0 (show all) or a positive number")
    return value


def _alpha(text: str) -> float:
    value = _number(text, "--alpha")
    if not 0.0 < value < 1.0:
        raise argparse.ArgumentTypeError("--alpha must be between 0 and 1 (for example 0.01)")
    return value


def _percent(name: str):
    def parse(text: str) -> float:
        value = _number(text, name)
        if not 0.0 <= value < 100.0:
            raise argparse.ArgumentTypeError(f"{name} must be at least 0 and below 100")
        return value

    return parse


def build_parser() -> _Parser:
    parser = _Parser(
        prog="sampleprof",
        description="Sampling CPU profiler for Python: flame graphs and 'what got slower' diffs.",
    )
    parser.add_argument("--version", action="version", version=f"sampleprof {__version__}")
    sub = parser.add_subparsers(dest="command", parser_class=_Parser, metavar="COMMAND")

    run = sub.add_parser(
        "run",
        help="run a script or module and record a profile",
        usage="sampleprof run [options] (script.py | -m module) [program arguments...]",
    )
    run.add_argument(
        "--rate",
        type=_rate,
        default=DEFAULT_RATE_HZ,
        metavar="HZ",
        help="samples per second (default 100)",
    )
    run.add_argument(
        "--mode",
        choices=MODES,
        default="wall",
        help="wall: every thread, even waiting ones (default); "
        "cpu: skip threads that look blocked (heuristic)",
    )
    run.add_argument(
        "--out",
        "-o",
        default="profile.json",
        metavar="FILE",
        help="where to write the profile JSON, '-' for stdout (default profile.json)",
    )
    run.add_argument(
        "--no-jitter",
        action="store_true",
        help="sample at exact intervals instead of randomised ones",
    )
    run.add_argument(
        "--gil-interval",
        type=_gil_interval,
        default=None,
        metavar="SECONDS",
        help="set sys.setswitchinterval while profiling; needed to reach "
        "rates above roughly 100 Hz on CPU-bound code",
    )
    run.add_argument("--quiet", "-q", action="store_true", help="no summary line on stderr")

    top = sub.add_parser("top", help="table of the hottest functions")
    top.add_argument("profile", help="profile JSON or folded-stack file")
    top.add_argument(
        "--limit", type=_limit, default=25, metavar="N", help="rows to show, 0 for all (default 25)"
    )
    top.add_argument("--sort", choices=("self", "total"), default="self")
    top.add_argument(
        "--weight",
        choices=WEIGHTS,
        default="time",
        help="time: seconds each sample stands for (default); samples: plain sample counts",
    )
    top.add_argument("--json", action="store_true", help="machine-readable output")

    folded = sub.add_parser("folded", help="folded stacks for flamegraph.pl and friends")
    folded.add_argument("profile")
    folded.add_argument("--out", "-o", default="-", metavar="FILE", help="default: stdout")
    folded.add_argument(
        "--weight",
        choices=WEIGHTS,
        default="time",
        help="time: counts are microseconds (default); samples: sample counts",
    )
    folded.add_argument("--threads", action="store_true", help="put the thread name at the root")

    flame = sub.add_parser("flame", help="interactive flame graph as one HTML file")
    flame.add_argument("profile")
    flame.add_argument(
        "--out",
        "-o",
        default="flame.html",
        metavar="FILE",
        help="'-' for stdout (default flame.html)",
    )
    flame.add_argument("--title", default=None)
    flame.add_argument("--weight", choices=WEIGHTS, default="time")
    flame.add_argument("--threads", action="store_true", help="one sub-graph per thread")
    flame.add_argument(
        "--min-percent",
        type=_percent("--min-percent"),
        default=0.01,
        metavar="P",
        help="leave out call paths below P%% of the total (default 0.01)",
    )

    diff = sub.add_parser("diff", help="what took a bigger share of time in AFTER than in BEFORE")
    diff.add_argument("before")
    diff.add_argument("after")
    diff.add_argument(
        "--metric",
        choices=METRICS,
        default="self",
        help="self: time in the function itself (default); total: including everything it calls",
    )
    diff.add_argument(
        "--alpha",
        type=_alpha,
        default=0.01,
        help="significance level after correction (default 0.01)",
    )
    diff.add_argument(
        "--min-share",
        type=_percent("--min-share"),
        default=0.5,
        metavar="PCT",
        help="only test functions with at least this share in either profile (default 0.5)",
    )
    diff.add_argument("--limit", type=_limit, default=20, metavar="N")
    diff.add_argument(
        "--fail-above",
        type=_percent("--fail-above"),
        default=None,
        metavar="POINTS",
        help="exit 1 if any function's share grew by more than this many "
        "percentage points and the change is statistically significant",
    )
    diff.add_argument(
        "--html", default=None, metavar="FILE", help="also write a differential flame graph"
    )
    diff.add_argument("--json", action="store_true", help="machine-readable output")
    return parser


def _split_run_args(argv: list[str]) -> tuple[list[str], str | None, str | None, list[str]]:
    """Split ``run`` arguments into (our options, script, module, program arguments).

    Everything after the script path (or after ``-m MODULE``) belongs to the
    profiled program, even if it looks like one of our options. argparse
    cannot express that on its own, so the split is done by hand first.
    """
    i = 0
    while i < len(argv):
        word = argv[i]
        if word == "-m":
            if i + 1 >= len(argv):
                return argv[:i], None, "", []
            return argv[:i], None, argv[i + 1], argv[i + 2 :]
        if word == "--":
            if i + 1 >= len(argv):
                break
            return argv[:i], argv[i + 1], None, argv[i + 2 :]
        if word in _RUN_VALUE_OPTIONS:
            i += 2
        elif word.startswith("-") and word != "-":
            i += 1
        else:
            return argv[:i], word, None, argv[i + 1 :]
    return argv, None, None, []


def _cmd_run(parser: _Parser, argv: list[str]) -> int:
    head, script, module, rest = _split_run_args(argv)
    args = parser.parse_args(["run", *head])
    if script is None and not module:
        parser.error("run needs a script path or -m MODULE")
    # Resolve the output path now: the program may change the working directory.
    out = args.out if args.out == "-" else os.path.abspath(args.out)
    sampler = Sampler(
        args.rate, args.mode, jitter=not args.no_jitter, gil_interval=args.gil_interval
    )
    code, profile = run_target(sampler, script=script, module=module or None, args=rest)
    profile.meta["command"] = [script or f"-m {module}", *rest]
    profile.save(out)
    if not args.quiet:
        where = "stdout" if args.out == "-" else args.out
        print(f"sampleprof: {describe(profile)}; wrote {where}", file=sys.stderr)
        meta = profile.meta
        if not profile.stacks:
            print(
                "sampleprof: note: no samples were recorded (the program finished within one "
                "sampling interval, or every thread was judged idle)",
                file=sys.stderr,
            )
        elif meta["duration_seconds"] >= 1.0 and meta["achieved_hz"] < 0.8 * args.rate:
            print(
                f"sampleprof: note: asked for {args.rate:g} Hz but got {meta['achieved_hz']:g} Hz. "
                "A sample can only be taken when the interpreter lets the sampler thread run "
                "(on standard builds: when it gets the GIL from your program). "
                "Try --gil-interval 0.0005, or a lower --rate. Results are still valid: "
                "every sample is weighted by the time it stands for.",
                file=sys.stderr,
            )
    return code


def _cmd_top(args: argparse.Namespace) -> int:
    profile = load_profile(args.profile)
    limit = args.limit or None
    if args.json:
        payload = {
            "profile": profile.meta,
            "weight": args.weight,
            "total": round(profile.total(args.weight), 6),
            "rows": top_rows(profile, args.weight, args.sort, limit),
        }
        write_text("-", json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    else:
        write_text("-", format_top(profile, args.weight, args.sort, limit))
    return EXIT_OK


def _cmd_folded(args: argparse.Namespace) -> int:
    profile = load_profile(args.profile)
    write_text(args.out, to_folded(profile, args.weight, args.threads))
    return EXIT_OK


def _cmd_flame(args: argparse.Namespace) -> int:
    profile = load_profile(args.profile)
    title = args.title or f"Flame graph: {os.path.basename(args.profile)}"
    page = flame_html(profile, title, args.weight, args.threads, args.min_percent)
    write_text(args.out, page)
    if args.out != "-":
        print(f"sampleprof: wrote {args.out}", file=sys.stderr)
    return EXIT_OK


def _cmd_diff(args: argparse.Namespace) -> int:
    before, after = load_profile(args.before), load_profile(args.after)
    result = diff_profiles(before, after, args.metric, args.alpha, args.min_share / 100.0)
    if args.fail_above is not None and not result.testable:
        raise ProfileError(
            "--fail-above needs the significance test, and that needs profiles recorded by "
            "'sampleprof run' with at least about 75 samples each (run the workload longer)"
        )
    failures = result.regressions_above(args.fail_above) if args.fail_above is not None else []
    limit = args.limit or None
    if args.html:
        title = f"Diff: {os.path.basename(args.before)} -> {os.path.basename(args.after)}"
        write_text(args.html, diff_html(before, after, result, title))
    if args.json:
        payload = {
            "metric": result.metric,
            "alpha": result.alpha,
            "min_share_percent": args.min_share,
            "testable": result.testable,
            "tested": result.tested,
            "notes": result.notes,
            "rows": diff_rows(result, limit),
            "fail_above": args.fail_above,
            "failed": bool(failures),
            "failures": [r.label for r in failures],
        }
        write_text("-", json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    else:
        write_text("-", format_diff(result, limit))
    if failures:
        worst = ", ".join(f"{r.label} ({r.delta_points:+.2f})" for r in failures[:5])
        print(
            f"sampleprof: FAIL: {len(failures)} function(s) grew by more than "
            f"{args.fail_above:g} points: {worst}",
            file=sys.stderr,
        )
        return EXIT_GATE
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    try:
        if argv and argv[0] == "run":
            return _cmd_run(parser, argv[1:])
        args = parser.parse_args(argv)
        if args.command is None:
            parser.error("choose a command: run, top, folded, flame or diff")
        handler = {"top": _cmd_top, "folded": _cmd_folded, "flame": _cmd_flame, "diff": _cmd_diff}
        return handler[args.command](args)
    except ProfileError as exc:
        print(f"sampleprof: error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except KeyboardInterrupt:
        print("sampleprof: interrupted", file=sys.stderr)
        return EXIT_INTERRUPTED
    except BrokenPipeError:
        # The reader (for example "| head") went away. Not an error.
        try:
            sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
        except OSError:
            pass
        return EXIT_OK
