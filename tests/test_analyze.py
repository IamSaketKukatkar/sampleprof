import pytest

from sampleprof.analyze import (
    build_tree,
    function_stats,
    load_profile,
    parse_folded,
    to_folded,
)
from sampleprof.model import Frame, Profile, ProfileError, Stack

from .conftest import make_profile


def by_name(profile, weight="time"):
    return {s.frame.name: s for s in function_stats(profile, weight)}


def test_self_and_total_time():
    profile = make_profile({("main", "outer", "inner"): 7.0, ("main", "outer"): 3.0})
    stats = by_name(profile)
    assert stats["inner"].self_weight == 7 and stats["inner"].total_weight == 7
    assert stats["outer"].self_weight == 3 and stats["outer"].total_weight == 10
    assert stats["main"].self_weight == 0 and stats["main"].total_weight == 10
    assert function_stats(profile)[0].frame.name == "inner"  # sorted by self time


def test_recursion_counts_a_stack_once_in_total():
    profile = make_profile({("main", "fib", "fib", "fib"): 4.0})
    assert by_name(profile)["fib"].total_weight == 4.0  # not 12


def test_sample_weighting_differs_from_time_weighting():
    profile = Profile(
        frames=[Frame("late", "/a.py", 1), Frame("ontime", "/a.py", 9)],
        stacks=[Stack("t", (0,), 1, 0.30), Stack("t", (1,), 10, 0.10)],
    )
    assert function_stats(profile, "time")[0].frame.name == "late"
    assert function_stats(profile, "samples")[0].frame.name == "ontime"


def test_tree_merges_common_prefixes():
    profile = make_profile({("main", "a"): 1.0, ("main", "b"): 2.0, ("main",): 0.5})
    root = build_tree(profile)
    (main,) = root.children.values()
    assert main.self_value == 0.5 and len(main.children) == 2


def test_tree_by_thread_adds_a_thread_root():
    root = build_tree(make_profile({("main",): 1.0}), by_thread=True)
    assert list(root.children) == ["[thread] MainThread"]


def test_folded_format():
    profile = make_profile({("main", "work"): 0.25, ("main",): 0.5})
    lines = to_folded(profile, "time").splitlines()
    assert lines == [
        "main (work/app.py:10) 500000",
        "main (work/app.py:10);work (work/app.py:20) 250000",
    ]
    assert to_folded(profile, "samples").splitlines()[0] == "main (work/app.py:10) 50"
    assert to_folded(profile, "samples", by_thread=True).startswith("[thread] MainThread;main")


def test_folded_of_empty_profile_is_empty_string():
    assert to_folded(Profile()) == ""


def test_semicolons_and_line_breaks_cannot_break_a_folded_line():
    profile = Profile(
        frames=[Frame("evil;name 99", "/tmp/a;b.py", 1)],
        stacks=[Stack("t", (0,), 3, 0.03)],
    )
    (line,) = to_folded(profile, "samples").splitlines()
    assert line.count(";") == 0 and line.endswith(" 3")
    parsed = parse_folded(line)
    assert len(parsed.frames) == 1 and parsed.total_samples == 3


def test_folded_round_trip_with_unicode():
    profile = make_profile({("main", "größe_🔥"): 2.0, ("main", "other"): 1.0})
    parsed = parse_folded(to_folded(profile, "samples"))
    assert parsed.total_samples == profile.total_samples
    assert any("größe_🔥" in f.name for f in parsed.frames)
    assert parsed.meta["weights_are_counts"] is True


def test_parse_folded_handles_crlf_comments_blank_lines_and_duplicates():
    text = "# made by another tool\r\n\r\nmain;work 3\r\nmain;work 2\r\nmain 1.5\r\n"
    profile = parse_folded(text)
    seconds = sorted(s.seconds for s in profile.stacks)
    assert seconds == [1.5, 5.0]
    assert all("\r" not in f.name for f in profile.frames)


def test_parse_folded_keeps_spaces_inside_frame_names():
    profile = parse_folded("java.lang.Thread run;my func (file.py:3) 7\n")
    assert [f.name for f in profile.frames] == ["java.lang.Thread run", "my func (file.py:3)"]


@pytest.mark.parametrize(
    "text", ["main;work\n", "main;work x\n", "main -4\n", " 5\n", "main inf\n", "main nan\n"]
)
def test_parse_folded_rejects_malformed_lines_with_line_number(text):
    with pytest.raises(ProfileError, match="line 1"):
        parse_folded(text, "in.folded")


@pytest.mark.parametrize("text", ["", "\n\n", "# only a comment\n"])
def test_parse_folded_rejects_empty_input(text):
    with pytest.raises(ProfileError, match="no stacks"):
        parse_folded(text)


def test_load_profile_picks_the_format(tmp_path, profile_file):
    json_path = profile_file(make_profile({("main",): 1.0}))
    assert load_profile(json_path).frames[0].name == "main"
    folded_path = tmp_path / "x.folded"
    folded_path.write_text("a;b 4\n", encoding="utf-8")
    assert load_profile(str(folded_path)).total_samples == 4


def test_load_profile_errors(tmp_path, profile_file):
    empty = tmp_path / "empty.json"
    empty.write_text("  \n", encoding="utf-8")
    with pytest.raises(ProfileError, match="empty"):
        load_profile(str(empty))
    with pytest.raises(ProfileError, match="no samples"):
        load_profile(profile_file(Profile(), "nosamples.json"))
    truncated = tmp_path / "cut.json"
    truncated.write_text(make_profile({("main",): 1.0}).to_json()[:40], encoding="utf-8")
    with pytest.raises(ProfileError, match="not valid JSON"):
        load_profile(str(truncated))


def test_huge_profile_is_handled(profile_file):
    stacks = {("main", f"handler_{i % 500}", f"leaf_{i}"): 0.001 for i in range(20_000)}
    profile = load_profile(profile_file(make_profile(stacks)))
    assert len(profile.stacks) == 20_000
    assert len(function_stats(profile)) == 20_501
    assert to_folded(profile).count("\n") == 20_000
