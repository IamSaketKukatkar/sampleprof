import json

import pytest

from sampleprof.model import MAX_STACK_DEPTH, Frame, Profile, ProfileError, Stack, clean_text

from .conftest import make_profile


def valid_dict():
    return make_profile({("main", "work"): 1.0, ("main",): 0.5}, blocks=4).to_dict()


def test_round_trip_keeps_everything():
    original = make_profile({("main", "work"): 1.25, ("main", "idle"): 0.75}, blocks=5, noise=0.2)
    loaded = Profile.from_json(original.to_json())
    assert loaded.frames == original.frames
    assert [s.frames for s in loaded.stacks] == [s.frames for s in original.stacks]
    assert loaded.total_samples == original.total_samples
    assert loaded.total_seconds == pytest.approx(original.total_seconds, abs=1e-5)
    assert len(loaded.blocks) == 5
    assert loaded.meta["mode"] == "wall"


def test_json_is_one_line_and_ends_with_newline():
    text = make_profile({("a",): 1.0}).to_json()
    assert text.endswith("\n") and text.count("\n") == 1


def test_empty_profile_round_trips():
    loaded = Profile.from_json(Profile().to_json())
    assert loaded.stacks == [] and loaded.total_seconds == 0 and loaded.total_samples == 0


def test_unicode_and_emoji_names_survive():
    profile = Profile(
        frames=[Frame("größe_🔥", "/ダウンロード/app.py", 3)],
        stacks=[Stack("Thread-ü", (0,), 2, 0.02)],
    )
    loaded = Profile.from_json(profile.to_json())
    assert loaded.frames[0].name == "größe_🔥"
    assert loaded.frames[0].file == "/ダウンロード/app.py"
    assert loaded.stacks[0].thread == "Thread-ü"


@pytest.mark.parametrize(
    "text",
    [
        "",
        "   ",
        "not json",
        "[1, 2, 3]",
        '"profile"',
        "null",
        '{"format": "other"}',
        "{",
        "[" * 100_000,
    ],
)
def test_not_a_profile_is_rejected_cleanly(text):
    with pytest.raises(ProfileError):
        Profile.from_json(text, "x.json")


def mutate(change):
    data = valid_dict()
    change(data)
    return data


BAD = {
    "wrong version": lambda d: d.update(version=99),
    "version as string": lambda d: d.update(version="1"),
    "meta is a list": lambda d: d.update(meta=[]),
    "frames missing": lambda d: d.pop("frames"),
    "stacks is a dict": lambda d: d.update(stacks={}),
    "blocks is a string": lambda d: d.update(blocks="x"),
    "frame is a string": lambda d: d["frames"].__setitem__(0, "main"),
    "frame name is a number": lambda d: d["frames"][0].update(name=5),
    "frame line is a string": lambda d: d["frames"][0].update(line="12"),
    "frame line is a bool": lambda d: d["frames"][0].update(line=True),
    "stack is a list": lambda d: d["stacks"].__setitem__(0, [0]),
    "stack has no frames": lambda d: d["stacks"][0].update(frames=[]),
    "stack index too large": lambda d: d["stacks"][0].update(frames=[0, 99]),
    "stack index negative": lambda d: d["stacks"][0].update(frames=[-1]),
    "stack index is a bool": lambda d: d["stacks"][0].update(frames=[True]),
    "stack index is a float": lambda d: d["stacks"][0].update(frames=[0.0]),
    "stack too deep": lambda d: d["stacks"][0].update(frames=[0] * (MAX_STACK_DEPTH + 1)),
    "negative samples": lambda d: d["stacks"][0].update(samples=-1),
    "float samples": lambda d: d["stacks"][0].update(samples=1.5),
    "negative seconds": lambda d: d["stacks"][0].update(seconds=-0.1),
    "seconds as string": lambda d: d["stacks"][0].update(seconds="1"),
    "thread is a number": lambda d: d["stacks"][0].update(thread=7),
    "block is a dict": lambda d: d["blocks"].__setitem__(0, {}),
    "block entry too short": lambda d: d["blocks"].__setitem__(0, [[0]]),
    "block stack out of range": lambda d: d["blocks"].__setitem__(0, [[50, 0.1]]),
    "block seconds negative": lambda d: d["blocks"].__setitem__(0, [[0, -1.0]]),
}


@pytest.mark.parametrize("name", sorted(BAD))
def test_malformed_field_is_rejected(name):
    with pytest.raises(ProfileError) as info:
        Profile.from_dict(mutate(BAD[name]), "bad.json")
    assert "bad.json" in str(info.value)


def test_infinity_and_nan_seconds_are_rejected():
    text = json.dumps(valid_dict()).replace('"seconds": 1.0', '"seconds": Infinity', 1)
    assert "Infinity" in text
    with pytest.raises(ProfileError):
        Profile.from_json(text)
    with pytest.raises(ProfileError):
        Profile.from_json(text.replace("Infinity", "NaN"))


def test_overlong_names_are_trimmed_not_rejected():
    data = valid_dict()
    data["frames"][0]["name"] = "x" * 100_000
    assert len(Profile.from_dict(data).frames[0].name) == 4096


def test_clean_text_removes_control_characters_and_lone_surrogates():
    assert clean_text("plain") == "plain"
    assert clean_text("a\nb\tc\x00d\x7f") == "a b c d "
    cleaned = clean_text("bad\udcffpath")
    cleaned.encode("utf-8")  # must not raise
    assert "bad" in cleaned and "path" in cleaned
    assert clean_text("naïve 🔥") == "naïve 🔥"


def test_frame_label_and_short_file_on_posix_and_windows_paths():
    assert Frame("f", "/usr/lib/python3.12/json/encoder.py", 7).label == "f (json/encoder.py:7)"
    assert Frame("f", r"C:\Users\dev\proj\app.py", 3).short_file == "proj/app.py"
    assert Frame("f", "app.py", 1).short_file == "app.py"
    assert Frame("folded name", "", 0).label == "folded name"


def test_identity_ignores_line_number():
    assert Frame("f", "/a.py", 10).identity == Frame("f", "/a.py", 99).identity
