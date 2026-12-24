import os
import sys

import pytest

from sampleprof.fileio import read_text_capped, write_text
from sampleprof.model import ProfileError


def test_missing_file(tmp_path):
    with pytest.raises(ProfileError, match="file not found"):
        read_text_capped(str(tmp_path / "nope.json"))


def test_folder_instead_of_file(tmp_path):
    # Opening a folder raises PermissionError on Windows and IsADirectoryError
    # elsewhere; the message must be the same helpful one on both.
    with pytest.raises(ProfileError, match="is a folder"):
        read_text_capped(str(tmp_path))
    with pytest.raises(ProfileError, match="is a folder"):
        write_text(str(tmp_path), "x")


def test_oversized_file_is_refused(tmp_path):
    path = tmp_path / "big.txt"
    path.write_bytes(b"x" * 2000)
    with pytest.raises(ProfileError, match="input limit"):
        read_text_capped(str(path), cap=1000)
    assert len(read_text_capped(str(path), cap=2000)) == 2000


def test_invalid_utf8_is_refused(tmp_path):
    path = tmp_path / "latin1.txt"
    path.write_bytes(b"caf\xe9 1\n")
    with pytest.raises(ProfileError, match="UTF-8"):
        read_text_capped(str(path))


def test_bom_is_stripped(tmp_path):
    path = tmp_path / "bom.txt"
    path.write_bytes(b"\xef\xbb\xbfhello")
    assert read_text_capped(str(path)) == "hello"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits")
def test_unreadable_file(tmp_path):
    if os.geteuid() == 0:
        pytest.skip("root can read anything")
    path = tmp_path / "secret.json"
    path.write_text("{}", encoding="utf-8")
    path.chmod(0)
    try:
        with pytest.raises(ProfileError, match="permission denied"):
            read_text_capped(str(path))
    finally:
        path.chmod(0o600)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits")
def test_unwritable_folder(tmp_path):
    if os.geteuid() == 0:
        pytest.skip("root can write anywhere")
    folder = tmp_path / "locked"
    folder.mkdir()
    folder.chmod(0o500)
    try:
        with pytest.raises(ProfileError, match="permission denied"):
            write_text(str(folder / "out.json"), "x")
    finally:
        folder.chmod(0o700)


def test_write_is_atomic_and_leaves_no_temp_file(tmp_path):
    path = tmp_path / "out.txt"
    write_text(str(path), "first")
    write_text(str(path), "second\nline ü 🔥\n")
    assert path.read_bytes() == "second\nline ü 🔥\n".encode()  # "\n" stays "\n" on Windows
    assert os.listdir(tmp_path) == ["out.txt"]


def test_write_to_missing_folder(tmp_path):
    with pytest.raises(ProfileError, match="does not exist"):
        write_text(str(tmp_path / "no" / "such" / "out.txt"), "x")


def test_dash_means_stdout(capsys):
    write_text("-", "to stdout ü\n")
    assert capsys.readouterr().out == "to stdout ü\n"
