"""Small, careful file helpers shared by every command.

Reads are size-capped and always UTF-8. Writes are atomic (temp file in the
same folder, then ``os.replace``) so a crash or Ctrl-C never leaves a
half-written profile behind. ``-`` means standard output.
"""

from __future__ import annotations

import os
import secrets
import sys

from .model import ProfileError

# A profile is a table of unique stacks, not a log of samples, so real ones are
# kilobytes to a few megabytes. The cap only exists so that pointing the tool
# at the wrong (huge) file fails fast instead of eating all memory.
MAX_INPUT_BYTES = 256 * 1024 * 1024


def read_text_capped(path: str, cap: int = MAX_INPUT_BYTES) -> str:
    """Read a UTF-8 text file, refusing folders, oversized and undecodable files."""
    if os.path.isdir(path):
        # Checked first: opening a folder raises PermissionError on Windows
        # and IsADirectoryError elsewhere, and neither message helps the user.
        raise ProfileError(f"{path}: is a folder, expected a file")
    try:
        with open(path, "rb") as handle:
            data = handle.read(cap + 1)
    except FileNotFoundError:
        raise ProfileError(f"{path}: file not found") from None
    except PermissionError:
        raise ProfileError(f"{path}: permission denied") from None
    except OSError as exc:
        raise ProfileError(f"{path}: cannot read ({exc.strerror or exc})") from None
    if len(data) > cap:
        raise ProfileError(f"{path}: larger than the {cap // (1024 * 1024)} MB input limit")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ProfileError(f"{path}: not valid UTF-8 text") from None


def write_text(path: str, text: str) -> None:
    """Write ``text`` to ``path`` atomically, or to stdout when ``path`` is ``-``."""
    if path == "-":
        try:
            sys.stdout.write(text)
            sys.stdout.flush()
        except UnicodeEncodeError:
            # A console with a legacy code page (Windows) cannot print every
            # character a function name may contain; degrade, do not crash.
            sys.stdout.buffer.write(text.encode("utf-8", "backslashreplace"))
            sys.stdout.flush()
        return
    if os.path.isdir(path):
        raise ProfileError(f"{path}: is a folder, expected a file name")
    folder = os.path.dirname(os.path.abspath(path))
    # A sibling temp file created with mode "x": never follows a planted
    # symlink, and (unlike mkstemp) gets the user's normal file permissions.
    tmp = os.path.join(
        folder, f".{os.path.basename(path)}.{os.getpid()}.{secrets.token_hex(4)}.tmp"
    )
    try:
        # newline="" keeps "\n" as-is on Windows, so output files are
        # byte-identical on every OS.
        handle = open(tmp, "x", encoding="utf-8", newline="")  # noqa: SIM115
    except FileNotFoundError:
        raise ProfileError(f"{path}: folder {folder} does not exist") from None
    except PermissionError:
        raise ProfileError(f"{path}: permission denied") from None
    except OSError as exc:
        raise ProfileError(f"{path}: cannot write ({exc.strerror or exc})") from None
    try:
        with handle:
            handle.write(text)
        os.replace(tmp, path)
    except OSError as exc:
        _remove_quietly(tmp)
        raise ProfileError(f"{path}: cannot write ({exc.strerror or exc})") from None
    except BaseException:
        _remove_quietly(tmp)
        raise


def _remove_quietly(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass
