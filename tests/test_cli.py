import json
import os
import subprocess
import sys

import pytest

from sampleprof import __version__
from sampleprof.cli import _split_run_args, main

from .conftest import make_profile

SCRIPT = """\
import sys, time

def work(seconds):
    end = time.perf_counter() + seconds
    n = 0
    while time.perf_counter() < end:
        n += 1
    return n

work(0.3)
print("args:" + ",".join(sys.argv[1:]))
"""


@pytest.fixture
def script(tmp_path):
    path = tmp_path / "prog.py"
    path.write_text(SCRIPT, encoding="utf-8")
    return str(path)


def slow_pair(profile_file):
    before = make_profile({("main", "a"): 5.0, ("main", "b"): 5.0}, blocks=12, noise=0.1)
    after = make_profile({("main", "a"): 9.0, ("main", "b"): 5.0}, blocks=12, noise=0.1, seed=4)
    return profile_file(before, "before.json"), profile_file(after, "after.json")


def one_error_line(capsys):
    err = capsys.readouterr().err
    assert err.startswith("sampleprof: error:") and err.count("\n") == 1
    assert "Traceback" not in err
    return err


# ---- run ----------------------------------------------------------------------


def test_run_writes_a_profile_and_passes_arguments_through(script, tmp_path, capsys):
    out = tmp_path / "p.json"
    code = main(["run", "--rate", "200", "--out", str(out), script, "--rate", "x", "-m", "ü"])
    captured = capsys.readouterr()
    assert code == 0
    assert "args:--rate,x,-m,ü" in captured.out  # everything after the script is the program's
    assert "wrote" in captured.err
    profile = json.loads(out.read_text(encoding="utf-8"))
    names = {f["name"] for f in profile["frames"]}
    assert "work" in names and "<module>" in names
    assert not any("sampleprof" in f["file"] and "cli.py" in f["file"] for f in profile["frames"])
    assert profile["meta"]["command"][1:] == ["--rate", "x", "-m", "ü"]
    assert sys.argv[0] != script  # restored


def test_run_exit_code_is_the_programs(tmp_path, capsys):
    path = tmp_path / "exit3.py"
    path.write_text("import sys\nsys.exit(3)\n", encoding="utf-8")
    assert main(["run", "-q", "-o", str(tmp_path / "p.json"), str(path)]) == 3
    path.write_text("import sys\nsys.exit('went wrong')\n", encoding="utf-8")
    assert main(["run", "-q", "-o", str(tmp_path / "p.json"), str(path)]) == 1
    assert "went wrong" in capsys.readouterr().err


def test_run_program_crash_shows_its_traceback_and_still_saves(tmp_path, capsys):
    path = tmp_path / "crash.py"
    path.write_text("def boom():\n    raise ValueError('kaput')\nboom()\n", encoding="utf-8")
    out = tmp_path / "p.json"
    assert main(["run", "-q", "-o", str(out), str(path)]) == 1
    err = capsys.readouterr().err
    assert "ValueError: kaput" in err and "boom" in err
    assert out.exists()


def test_run_ctrl_c_in_program_exits_130_and_saves(tmp_path, capsys):
    path = tmp_path / "interrupt.py"
    path.write_text("raise KeyboardInterrupt\n", encoding="utf-8")
    out = tmp_path / "p.json"
    assert main(["run", "-q", "-o", str(out), str(path)]) == 130
    assert out.exists()


def test_run_module(tmp_path, monkeypatch, capsys):
    (tmp_path / "mymod.py").write_text(
        "import sys\nif __name__ == '__main__':\n    print('module ran', sys.argv[1:])\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    assert main(["run", "-q", "-o", "p.json", "-m", "mymod", "--rate", "7"]) == 0
    assert "module ran ['--rate', '7']" in capsys.readouterr().out


def test_run_output_path_survives_a_chdir_in_the_program(tmp_path, monkeypatch):
    other = tmp_path / "elsewhere"
    other.mkdir()
    path = tmp_path / "mover.py"
    path.write_text(f"import os\nos.chdir({str(other)!r})\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert main(["run", "-q", "-o", "here.json", str(path)]) == 0
    assert (tmp_path / "here.json").exists() and not (other / "here.json").exists()


def test_run_out_dash_prints_the_profile_to_stdout(tmp_path, capsys):
    path = tmp_path / "quiet.py"
    path.write_text("x = sum(range(1000))\n", encoding="utf-8")
    assert main(["run", "-q", "--out", "-", str(path)]) == 0
    assert json.loads(capsys.readouterr().out)["format"] == "sampleprof"


@pytest.mark.parametrize(
    "argv",
    [
        ["run"],
        ["run", "--rate", "100"],
        ["run", "-m"],
        ["run", "no_such_script.py"],
        ["run", "-m", "no_such_module_xyz"],
        ["run", "--rate", "0", "x.py"],
        ["run", "--rate", "-5", "x.py"],
        ["run", "--rate", "abc", "x.py"],
        ["run", "--rate", "nan", "x.py"],
        ["run", "--rate", "1e9", "x.py"],
        ["run", "--mode", "turbo", "x.py"],
        ["run", "--gil-interval", "0", "x.py"],
        ["run", "--bogus", "x.py"],
        [],
        ["frobnicate"],
        ["top"],
        ["top", "p.json", "--limit", "-1"],
        ["top", "p.json", "--limit", "many"],
        ["top", "p.json", "--weight", "kg"],
        ["flame", "p.json", "--min-percent", "100"],
        ["diff", "a.json"],
        ["diff", "a.json", "b.json", "--alpha", "0"],
        ["diff", "a.json", "b.json", "--alpha", "1.5"],
        ["diff", "a.json", "b.json", "--fail-above", "-1"],
        ["diff", "a.json", "b.json", "--fail-above", "inf"],
        ["diff", "a.json", "b.json", "--min-share", "x"],
    ],
)
def test_usage_errors_exit_2_with_one_line(argv, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    try:
        code = main(argv)
    except SystemExit as exc:
        code = exc.code
    assert code == 2
    one_error_line(capsys)


def test_run_on_a_folder(tmp_path, capsys):
    assert main(["run", str(tmp_path)]) == 2
    assert "is a folder" in one_error_line(capsys)


def test_version(capsys):
    with pytest.raises(SystemExit) as info:
        main(["--version"])
    assert info.value.code == 0
    assert capsys.readouterr().out.strip() == f"sampleprof {__version__}"


def test_split_run_args():
    assert _split_run_args(["--rate", "50", "s.py", "-x"]) == (
        ["--rate", "50"],
        "s.py",
        None,
        ["-x"],
    )
    assert _split_run_args(["-q", "-m", "pkg.mod", "-m"]) == (["-q"], None, "pkg.mod", ["-m"])
    assert _split_run_args(["--rate=50", "--", "-odd.py"]) == (["--rate=50"], "-odd.py", None, [])
    assert _split_run_args(["-o", "out.json"]) == (["-o", "out.json"], None, None, [])


# ---- top / folded / flame -----------------------------------------------------


def test_top_text_and_json(profile_file, capsys):
    path = profile_file(make_profile({("main", "hot"): 9.0, ("main", "cold"): 1.0}))
    assert main(["top", path]) == 0
    text = capsys.readouterr().out
    assert text.index("hot (") < text.index("cold (") and "90.0%" in text
    assert main(["top", path, "--json", "--limit", "1", "--sort", "total"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert len(payload["rows"]) == 1 and payload["rows"][0]["function"] == "main"
    assert payload["rows"][0]["total_percent"] == 100.0


def test_top_limit_zero_shows_everything(profile_file, capsys):
    path = profile_file(make_profile({("main", f"f{i}"): 1.0 for i in range(40)}))
    assert main(["top", path]) == 0
    assert "more functions" in capsys.readouterr().out
    assert main(["top", path, "--limit", "0"]) == 0
    assert "more functions" not in capsys.readouterr().out


def test_folded_to_stdout_and_to_file(profile_file, tmp_path, capsys):
    path = profile_file(make_profile({("main", "work"): 1.0}))
    assert main(["folded", path, "--weight", "samples", "--threads"]) == 0
    assert capsys.readouterr().out == (
        "[thread] MainThread;main (work/app.py:10);work (work/app.py:20) 100\n"
    )
    out = tmp_path / "out.folded"
    assert main(["folded", path, "-o", str(out)]) == 0
    assert out.read_text(encoding="utf-8").endswith(" 1000000\n")
    assert capsys.readouterr().out == ""


def test_folded_file_can_be_fed_back_in(tmp_path, capsys):
    path = tmp_path / "other-tool.folded"
    path.write_bytes(b"main;work 30\r\nmain;idle 10\r\n")  # CRLF, as written on Windows
    assert main(["top", str(path)]) == 0
    out = capsys.readouterr().out
    assert "75.0%" in out and "folded input" in out and "self samples" in out


def test_flame_writes_one_html_file(profile_file, tmp_path, capsys):
    path = profile_file(make_profile({("main", "work"): 1.0}))
    out = tmp_path / "f.html"
    assert main(["flame", path, "-o", str(out), "--title", "<My> run"]) == 0
    page = out.read_text(encoding="utf-8")
    assert page.startswith("<!DOCTYPE html>") and "&lt;My&gt; run" in page
    assert main(["flame", path, "-o", "-"]) == 0
    assert capsys.readouterr().out.startswith("<!DOCTYPE html>")


@pytest.mark.parametrize("command", ["top", "folded", "flame"])
def test_bad_input_files(command, tmp_path, capsys):
    missing = str(tmp_path / "missing.json")
    assert main([command, missing]) == 2
    assert "file not found" in one_error_line(capsys)
    garbage = tmp_path / "garbage.json"
    garbage.write_text('{"format": "sampleprof", "version": 1, "frames": 5}', encoding="utf-8")
    assert main([command, str(garbage)]) == 2
    assert "not a sampleprof profile" in one_error_line(capsys)
    assert main([command, str(tmp_path)]) == 2
    assert "is a folder" in one_error_line(capsys)


# ---- diff ---------------------------------------------------------------------


def test_diff_table_and_gate(profile_file, tmp_path, capsys):
    before, after = slow_pair(profile_file)
    assert main(["diff", before, after]) == 0
    out = capsys.readouterr().out
    assert "SLOWER" in out and "a (work/app.py)" in out

    assert main(["diff", before, after, "--fail-above", "5"]) == 1
    captured = capsys.readouterr()
    assert "FAIL" in captured.err and "a (work/app.py)" in captured.err

    assert main(["diff", before, after, "--fail-above", "40"]) == 0  # grew, but by less than 40
    assert main(["diff", before, before, "--fail-above", "0"]) == 0  # nothing changed
    assert main(["diff", after, before, "--fail-above", "5"]) == 1  # reversed: b's share grew


def test_diff_json_and_html(profile_file, tmp_path, capsys):
    before, after = slow_pair(profile_file)
    html = tmp_path / "d.html"
    assert main(["diff", before, after, "--json", "--html", str(html), "--fail-above", "5"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["failed"] is True and payload["rows"][0]["significant"] is True
    assert payload["rows"][0]["delta_points"] > 5
    assert "application/json" in html.read_text(encoding="utf-8")


def test_gate_refuses_to_guess_without_a_significance_test(profile_file, capsys):
    short = profile_file(make_profile({("main", "a"): 1.0}), "short.json")
    assert main(["diff", short, short]) == 0  # the table alone is fine
    capsys.readouterr()
    assert main(["diff", short, short, "--fail-above", "1"]) == 2
    assert "--fail-above needs" in one_error_line(capsys)


# ---- as a real process --------------------------------------------------------


def test_python_dash_m_entry_point_end_to_end(script, tmp_path):
    out = tmp_path / "p.json"
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    done = subprocess.run(
        [sys.executable, "-m", "sampleprof", "run", "--out", str(out), script, "one"],
        capture_output=True, text=True, encoding="utf-8", timeout=120, env=env, check=False,
    )  # fmt: skip
    assert done.returncode == 0, done.stderr
    assert "args:one" in done.stdout
    top = subprocess.run(
        [sys.executable, "-m", "sampleprof", "top", str(out)],
        capture_output=True, text=True, encoding="utf-8", timeout=120, env=env, check=False,
    )  # fmt: skip
    assert top.returncode == 0 and "work (" in top.stdout
    # Our launcher and runpy frames must not appear in the user's profile.
    assert "runpy" not in top.stdout and "cli.py" not in top.stdout
