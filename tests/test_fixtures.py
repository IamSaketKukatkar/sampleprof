"""Tests on real captured data (see tests/fixtures/README.md)."""

import os

import pytest

from sampleprof.analyze import function_stats, load_profile, to_folded
from sampleprof.cli import main
from sampleprof.diff import diff_profiles
from sampleprof.html import flame_html

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")
CAPTURED = os.path.join(FIXTURES, "captured_ast_workload.json")


def test_captured_profile_loads_and_is_consistent():
    profile = load_profile(CAPTURED)
    assert profile.meta["python"] == "3.12.16" and profile.meta["mode"] == "wall"
    assert profile.total_samples == profile.meta["wakeups"]  # one thread, one stack per wake-up
    assert profile.total_seconds == pytest.approx(profile.meta["duration_seconds"], rel=1e-3)
    in_blocks = sum(sum(block.values()) for block in profile.blocks)
    assert in_blocks == pytest.approx(profile.total_seconds, rel=1e-3)
    assert len(profile.blocks) >= 10


def test_captured_profile_hot_functions_are_the_ast_module():
    stats = function_stats(load_profile(CAPTURED))
    top5 = [s.frame for s in stats[:5]]
    assert top5[0].name == "parse" and top5[0].short_file == "python3.12/ast.py"
    assert all(f.file.endswith("ast.py") for f in top5)
    # ast_run in the benchmark file is on (almost) every stack: total near 100 %.
    ast_run = next(s for s in stats if s.frame.name == "ast_run")
    assert ast_run.total_weight / load_profile(CAPTURED).total_seconds > 0.95


def test_folded_export_of_capture_matches_the_stored_export():
    with open(os.path.join(FIXTURES, "captured_ast_workload.folded"), encoding="utf-8") as handle:
        stored = handle.read()
    assert to_folded(load_profile(CAPTURED), "samples") == stored
    reloaded = load_profile(os.path.join(FIXTURES, "captured_ast_workload.folded"))
    assert reloaded.total_samples == load_profile(CAPTURED).total_samples


def test_capture_diffed_against_itself_flags_nothing():
    profile = load_profile(CAPTURED)
    result = diff_profiles(profile, profile)
    assert result.testable and result.tested > 5
    assert not any(r.significant for r in result.rows)
    assert all(r.delta_points == 0 for r in result.rows)


def test_capture_renders_to_html_and_gate_passes(tmp_path, capsys):
    page = flame_html(load_profile(CAPTURED))
    assert "NodeVisitor.visit" in page and len(page) < 200_000
    assert main(["diff", CAPTURED, CAPTURED, "--fail-above", "0.5"]) == 0


def test_crlf_folded_fixture(capsys):
    path = os.path.join(FIXTURES, "synthetic_crlf.folded")
    profile = load_profile(path)
    assert profile.total_samples == 100
    assert any(f.name == "draw 🔥" for f in profile.frames)
    assert main(["top", path, "--limit", "3"]) == 0
    assert "40.0%" in capsys.readouterr().out
