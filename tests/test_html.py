import base64
import hashlib
import json
import re

import pytest

from sampleprof.analyze import build_tree
from sampleprof.diff import diff_profiles
from sampleprof.html import diff_html, flame_html, flatten_tree, json_for_html
from sampleprof.model import Frame, Profile, Stack

from .conftest import make_profile

EVIL = '</script><script>alert("xss")</script><img src=x onerror=alert(1)> & <!--   🔥'


def evil_profile():
    return Profile(
        meta={"mode": "wall", "python": "<b>3.12</b>", "platform": "x'\"y"},
        frames=[Frame(EVIL, "/tmp/" + EVIL + ".py", 1), Frame("ok", "/tmp/ok.py", 2)],
        stacks=[Stack(EVIL, (1, 0), 5, 0.05), Stack("t", (1,), 5, 0.05)],
    )


def parts(page):
    csp = re.search(r'http-equiv="Content-Security-Policy" content="([^"]*)"', page).group(1)
    style = re.search(r"<style>(.*?)</style>", page, re.S).group(1)
    scripts = re.findall(r"<script([^>]*)>(.*?)</script>", page, re.S)
    return csp.replace("&#x27;", "'"), style, scripts


def sha(text):
    return "'sha256-" + base64.b64encode(hashlib.sha256(text.encode()).digest()).decode() + "'"


def test_csp_hashes_match_the_inline_script_and_style():
    csp, style, scripts = parts(flame_html(make_profile({("main", "work"): 1.0})))
    assert len(scripts) == 2
    (data_attrs, _), (code_attrs, code) = scripts
    assert 'type="application/json"' in data_attrs and code_attrs == ""
    assert f"script-src {sha(code)};" in csp
    assert f"style-src {sha(style)};" in csp
    assert csp.startswith("default-src 'none';")
    assert "unsafe" not in csp and "base-uri 'none'" in csp


def test_page_loads_nothing_from_outside():
    page = flame_html(make_profile({("main", "work"): 1.0}))
    assert not re.search(r"https?://", page)
    assert not re.search(r"<(link|img|iframe|object|embed)\b", page)
    assert not re.search(r"\b(src|href)\s*=", page)


def test_no_inline_styles_or_event_handler_attributes():
    page = flame_html(make_profile({("main", "work"): 1.0}))
    body = page.split("<script", 1)[0]
    assert ' style="' not in body
    assert not re.search(r"\son\w+\s*=", body)
    script = parts(page)[2][1][1]
    assert "innerHTML" not in script and "document.write" not in script and "eval(" not in script


@pytest.mark.parametrize("kind", ["flame", "diff"])
def test_hostile_names_cannot_inject_markup(kind):
    profile = evil_profile()
    if kind == "flame":
        page = flame_html(profile, title=EVIL, by_thread=True)
    else:
        page = diff_html(profile, profile, diff_profiles(profile, profile), title=EVIL)
    assert page.count("<script") == 2 and page.count("</script>") == 2
    assert "<img" not in page and "<b>" not in page and "<!--" not in page
    assert "onerror=alert(1)>" not in page.replace("onerror=alert(1)&gt;", "")
    # ...and yet the text is all still there for the script to display.
    data = json.loads(parts(page)[2][0][1])
    assert any(EVIL.replace(" ", " ") in label or EVIL in label for label in data["labels"])


def test_json_for_html_escapes_everything_dangerous():
    text = json_for_html({"k": "</script><!-- &     é"})
    assert "<" not in text and ">" not in text and "&" not in text
    assert " " not in text and " " not in text and text.isascii()
    assert json.loads(text) == {"k": "</script><!-- &     é"}
    with pytest.raises(ValueError):
        json_for_html({"k": float("nan")})


def test_table_is_wrapped_for_narrow_screens():
    page = flame_html(make_profile({("main", "work"): 1.0}))
    assert '<div class="tw"><table' in page
    assert ".tw{overflow-x:auto}" in page and "overflow-wrap:anywhere" in page
    assert 'name="viewport"' in page


def test_flame_data_holds_the_tree():
    page = flame_html(make_profile({("main", "a"): 3.0, ("main", "b"): 1.0}))
    data = json.loads(parts(page)[2][0][1])
    n = data["n"]
    assert data["kind"] == "flame" and data["unit"] == "s" and data["total"] == 4.0
    assert n["p"] == [0, 0, 1, 1]  # root, main, and main's two children
    assert sorted(n["v"]) == [1.0, 3.0, 4.0, 4.0]
    assert data["rows"][0][-1].startswith("a ")


def test_tiny_call_paths_are_pruned_but_totals_stay_right():
    stacks = {("main", "big"): 100.0}
    stacks.update({("main", f"tiny{i}"): 0.001 for i in range(50)})
    root = build_tree(make_profile(stacks))
    arrays, labels = flatten_tree(root, min_fraction=0.001, diff=False)
    assert len(arrays["p"]) == 3 and not any("tiny" in x for x in labels)
    assert arrays["v"][0] == pytest.approx(100.05)
    everything, _ = flatten_tree(root, min_fraction=0.0, diff=False)
    assert len(everything["p"]) == 53


def test_very_deep_stack_does_not_hit_the_recursion_limit():
    depth = 3000
    profile = Profile(
        frames=[Frame(f"f{i}", "/deep.py", i) for i in range(depth)],
        stacks=[Stack("t", tuple(range(depth)), 10, 0.1)],
    )
    data = json.loads(parts(flame_html(profile))[2][0][1])
    assert len(data["n"]["p"]) == depth + 1


def test_diff_page_has_both_sides_and_the_verdict_table():
    before = make_profile({("main", "a"): 5.0, ("main", "b"): 5.0}, blocks=10, noise=0.1)
    after = make_profile({("main", "a"): 9.0, ("main", "b"): 5.0}, blocks=10, noise=0.1, seed=4)
    page = diff_html(before, after, diff_profiles(before, after))
    data = json.loads(parts(page)[2][0][1])
    assert data["kind"] == "diff" and set(data["n"]) == {"p", "l", "v", "s", "vb", "sb"}
    assert data["n"]["v"][0] == pytest.approx(1.0) and data["n"]["vb"][0] == pytest.approx(1.0)
    assert data["rows"][0][4] == "SLOWER" and data["rows"][0][2].startswith("+")
    assert parts(page)[0] == parts(flame_html(before))[0]  # same script, same CSP


def test_folded_input_shows_counts_not_seconds():
    from sampleprof.analyze import parse_folded

    data = json.loads(parts(flame_html(parse_folded("a;b 30\na;c 10\n")))[2][0][1])
    assert data["unit"] == "samples" and data["columns"][1] == "self samples"
