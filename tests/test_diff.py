import pytest

from sampleprof.diff import diff_profiles, diff_tree
from sampleprof.model import Frame, Profile, ProfileError, Stack
from sampleprof.report import format_diff

from .conftest import make_profile

BASE = {("main", "parse"): 5.0, ("main", "render"): 3.0, ("main", "save"): 2.0}


def row(result, name):
    return next(r for r in result.rows if r.name == name)


def test_same_workload_different_noise_is_not_flagged():
    before = make_profile(BASE, blocks=20, noise=0.3, seed=1)
    after = make_profile(BASE, blocks=20, noise=0.3, seed=2)
    result = diff_profiles(before, after)
    assert result.testable and result.tested == 3
    assert not any(r.significant for r in result.rows)
    assert result.regressions_above(0.0) == []


def test_a_real_regression_is_flagged_and_ranked_first():
    before = make_profile(BASE, blocks=20, noise=0.2, seed=1)
    slower = dict(BASE)
    slower[("main", "render")] = 6.0  # render doubled
    after = make_profile(slower, blocks=20, noise=0.2, seed=2)
    result = diff_profiles(before, after)
    top = result.rows[0]
    assert top.name == "render" and top.significant
    assert top.delta_points == pytest.approx(100 * (6 / 13 - 3 / 10), abs=2.0)
    assert [r.name for r in result.regressions_above(5.0)] == ["render"]
    assert result.regressions_above(50.0) == []
    # parse did not change, but its share shrank because the whole got bigger
    assert row(result, "parse").delta_points < 0


def test_small_shift_inside_the_noise_is_called_noise():
    before = make_profile(BASE, blocks=6, noise=0.6, seed=3)
    nudged = dict(BASE)
    nudged[("main", "save")] = 2.1
    after = make_profile(nudged, blocks=6, noise=0.6, seed=4)
    result = diff_profiles(before, after)
    assert not row(result, "save").significant
    assert "noise" in format_diff(result)


def test_function_that_only_exists_after():
    before = make_profile(BASE, blocks=10, noise=0.1, seed=1)
    grown = dict(BASE)
    grown[("main", "new_feature")] = 4.0
    after = make_profile(grown, blocks=10, noise=0.1, seed=2)
    new = row(diff_profiles(before, after), "new_feature")
    assert new.before_share == 0 and new.after_share > 0.2 and new.significant


def test_total_metric_sees_the_caller():
    before = make_profile(
        {("main", "api", "db"): 2.0, ("main", "other"): 8.0}, blocks=10, noise=0.1
    )
    after = make_profile(
        {("main", "api", "db"): 6.0, ("main", "other"): 8.0}, blocks=10, noise=0.1, seed=5
    )
    by_self = diff_profiles(before, after, metric="self")
    by_total = diff_profiles(before, after, metric="total")
    assert "api" not in {r.name for r in by_self.rows}  # api has no self time
    assert row(by_total, "api").significant and row(by_total, "api").delta_points > 15
    assert not row(by_total, "main").significant  # always 100 %


def test_profiles_without_time_slices_cannot_be_tested():
    result = diff_profiles(make_profile(BASE), make_profile(BASE))
    assert not result.testable and result.tested == 0
    assert all(r.q_value is None and not r.significant for r in result.rows)
    assert any("no significance test" in n for n in result.notes)
    assert "untested" in format_diff(result)


def test_functions_below_min_share_are_not_tested():
    stacks = dict(BASE)
    stacks[("main", "tiny")] = 0.001
    result = diff_profiles(
        make_profile(stacks, blocks=10, noise=0.1),
        make_profile(stacks, blocks=10, noise=0.1, seed=9),
    )
    assert row(result, "tiny").q_value is None
    assert result.tested == 3


def test_function_is_matched_even_if_its_line_number_moved():
    before = Profile(
        frames=[Frame("work", "/a.py", 10)], stacks=[Stack("t", (0,), 10, 1.0)], blocks=[]
    )
    after = Profile(
        frames=[Frame("work", "/a.py", 42)], stacks=[Stack("t", (0,), 10, 1.0)], blocks=[]
    )
    result = diff_profiles(before, after)
    assert len(result.rows) == 1 and result.rows[0].delta_points == 0


def test_mode_mismatch_is_noted():
    result = diff_profiles(make_profile(BASE, mode="wall"), make_profile(BASE, mode="cpu"))
    assert any("different modes" in n for n in result.notes)


def test_unknown_metric():
    with pytest.raises(ProfileError):
        diff_profiles(make_profile(BASE), make_profile(BASE), metric="speed")


def test_diff_tree_keeps_paths_that_vanished():
    before = make_profile({("main", "old_path"): 1.0, ("main", "kept"): 1.0})
    after = make_profile({("main", "kept"): 1.0})
    root = diff_tree(before, after)
    (main,) = root.children.values()
    labels = {label.split(" ")[0]: node for label, node in main.children.items()}
    assert labels["old_path"].self_value == 0 and labels["old_path"].other_value == 0.5
    assert labels["kept"].self_value == 1.0 and labels["kept"].other_value == 0.5
