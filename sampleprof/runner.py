"""Running the user's script or module under the sampler."""

from __future__ import annotations

import importlib.util
import os
import runpy
import sys
import traceback

from .model import Profile, ProfileError
from .sampler import Sampler


def run_target(
    sampler: Sampler,
    *,
    script: str | None = None,
    module: str | None = None,
    args: list[str] | None = None,
) -> tuple[int, Profile]:
    """Run ``script`` (a path) or ``module`` (a dotted name) as ``__main__``.

    Returns ``(exit_code, profile)``. The exit code is what the program
    itself would have exited with: 0, the value passed to ``sys.exit``, 1 for
    an uncaught exception (whose traceback is printed, as Python would), or
    130 for Ctrl-C. The profile is returned in every one of those cases:
    a program that crashes after two minutes still has two minutes of data.
    """
    args = list(args or [])
    if (script is None) == (module is None):
        raise ProfileError("give either a script path or -m MODULE, not both")
    if script is not None:
        if os.path.isdir(script):
            raise ProfileError(f"{script}: is a folder, expected a Python script")
        if not os.path.isfile(script):
            raise ProfileError(f"{script}: script not found")
        if not os.access(script, os.R_OK):
            raise ProfileError(f"{script}: permission denied")

    saved_argv, saved_path = sys.argv[:], sys.path[:]
    code = 0
    try:
        if module is not None:
            sys.path.insert(0, os.getcwd())
            _check_module_exists(module)
        if script is not None:
            sys.argv = [script, *args]
            # Like "python script.py": the script's folder comes first on the path.
            sys.path.insert(0, os.path.dirname(os.path.abspath(script)))
        else:
            sys.argv = [module or "", *args]
        sampler.start()
        try:
            if script is not None:
                runpy.run_path(script, run_name="__main__")
            else:
                runpy.run_module(module, run_name="__main__", alter_sys=True)
        except SystemExit as exc:
            code = _exit_code(exc)
        except KeyboardInterrupt:
            code = 130
        except BaseException:  # noqa: BLE001 - the user's program crashed; show it as Python would
            traceback.print_exc()
            code = 1
        profile = sampler.stop()
    finally:
        sys.argv, sys.path[:] = saved_argv, saved_path
    return code, profile


def _check_module_exists(module: str) -> None:
    """Fail with one clear line, before sampling starts, if ``-m`` names nothing."""
    try:
        spec = importlib.util.find_spec(module)
    except (ImportError, ValueError, AttributeError) as exc:
        raise ProfileError(f"cannot run module {module!r}: {exc}") from None
    if spec is None:
        raise ProfileError(f"cannot run module {module!r}: no module with that name")


def _exit_code(exc: SystemExit) -> int:
    value = exc.code
    if value is None:
        return 0
    if isinstance(value, int):
        return value
    print(value, file=sys.stderr)  # sys.exit("message") prints it and exits 1
    return 1
