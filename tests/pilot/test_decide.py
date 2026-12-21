import pytest

from vipr.pilot.decide import auto_pass, reviewer_model, yield_update
from vipr.pilot.todo import Step


def S(text):
    return Step(id="#1 a", name="x", status=" ", text=text)


@pytest.mark.parametrize(
    "text,want",
    [
        ("a. [ ] **Fix** (S; haiku): tiny", "haiku"),
        ("a. [ ] **Fix** (M; sonnet): mid", "sonnet"),
        ("a. [ ] **Fix** (L; opus): big", "sonnet"),
        ("a. [ ] **Fix** (S; haiku): tag security", "sonnet"),
        ("a. [ ] **Fix** (S): fix words", "sonnet"),
        ("a. [ ] **Fix** (S): auth flow", "sonnet"),
        ("a. [ ] **Fix** (S): author bio", "haiku"),
        ("a. [ ] **Fix**: no size", "sonnet"),
    ],
)
def test_reviewer_model(text, want):
    assert reviewer_model(S(text)) == want
    assert reviewer_model(S(text), risk="high") == want


@pytest.mark.parametrize(
    "text,cfg,want",
    [
        ("**x** (S; sonnet; safe): do it", {"auto_pass": ["safe"]}, True),
        ("**x** (S; sonnet; unsafe): do it", {"auto_pass": ["safe"]}, False),
        ("**x** (S; sonnet; safe): do it", {"auto_pass": []}, False),
        ("**x** (S; sonnet; safe): do it", {}, False),
        ("**x** (S; sonnet; never_auto): do it", {"auto_pass": ["safe"]}, False),
        ("**x** (S; sonnet; docs): do it", {"auto_pass": ["safe", "docs"]}, True),
    ],
)
def test_auto_pass(text, cfg, want):
    assert auto_pass(S(text), cfg) is want


def test_yield_seed_and_ema():
    s = yield_update({}, "a", 1)
    assert s["yield"]["a"] == {"n": 1, "ema": 1.0}
    s = yield_update(s, "a", 0)
    assert s["yield"]["a"]["n"] == 2
    assert s["yield"]["a"]["ema"] == pytest.approx(0.8)
    s = yield_update(s, "a", 0)
    assert s["yield"]["a"]["ema"] == pytest.approx(0.64)
    s = yield_update(s, "a", 1)
    assert s["yield"]["a"] == {"n": 4, "ema": pytest.approx(0.712)}


def test_yield_zero_seed_pure_and_isolated():
    base = {"x": 1, "yield": {"b": {"n": 3, "ema": 0.5}}}
    s = yield_update(base, "a", 0)
    assert s["yield"]["a"] == {"n": 1, "ema": 0.0}
    assert s["yield"]["b"] == {"n": 3, "ema": 0.5} and s["x"] == 1
    assert "a" not in base["yield"]
    assert yield_update(None, "a", 1)["yield"]["a"]["n"] == 1


def test_auto_pass_ignores_tag_words_in_prose():
    cfg = {"auto_pass": ["docs"]}
    prose = Step("#1 a", "x", " ", text="**x** (S; sonnet): update the docs (S; docs)")
    tagged = Step("#1 a", "x", " ", text="**x** (S; sonnet; docs): change it")
    assert not auto_pass(prose, cfg)
    assert auto_pass(tagged, cfg)
