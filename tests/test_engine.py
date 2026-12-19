"""Unit tests for loading targets, running calls, judging and shrinking (in-process)."""

import os

import pytest
from hypothesis import strategies as st

from prove_or_break import engine
from prove_or_break.engine import Checker, Conditions, Runner, is_literal, reconstructible, shrink
from prove_or_break.target import EDGE_STRINGS, TargetError, load_target, strategies_for

HERE = os.path.dirname(__file__)
MISC = os.path.join(HERE, "samples", "misc.py")


def t(name, root=None):
    return load_target(f"{MISC}:{name}", root)


# --- loading ---------------------------------------------------------------


def test_load_by_path_and_by_module():
    a = load_target(f"{MISC}:validate")
    assert a.func(3) == 3
    b = load_target("samples.misc:validate", HERE)
    assert b.func(4) == 4


def test_relative_imports_work_inside_a_package():
    x = load_target("samples/pkg/uses_relative.py:quadruple", HERE)
    assert x.func(3) == 12
    assert x.module.__name__ == "samples.pkg.uses_relative"


def test_methods_static_and_class_methods():
    m = t("Point.norm1")
    assert m.owner is not None and [p.name for p in m.params] == []
    s = t("Point.origin_distance")
    assert s.owner is None and [p.name for p in s.params] == ["x"]
    c = t("Point.make")
    assert c.owner is None and [p.name for p in c.params] == ["x"]


@pytest.mark.parametrize(
    "spec,msg",
    [
        ("nope", "must look like"),
        (f"{MISC}:missing", "no attribute 'missing'"),
        (f"{MISC}:Point", "is a class"),
        (f"{MISC}:later", "async"),
        (f"{MISC}:star", r"\*args"),
        (os.path.join(HERE, "samples", "nothere.py") + ":f", "no such file"),
        (os.path.join(HERE, "samples", "broken_module.py") + ":f", "importing"),
        ("no_such_module_xyz:f", "cannot import"),
    ],
)
def test_load_errors_are_readable(spec, msg):
    with pytest.raises(TargetError, match=msg):
        load_target(spec)


def test_strategies_from_hints_defaults_and_overrides():
    s = strategies_for(t("with_default"))
    assert set(s) == {"x", "flag"}
    with pytest.raises(TargetError, match="no type hint for x"):
        strategies_for(t("no_hints"))
    s = strategies_for(t("no_hints"), {"x": "st.integers(0, 3)"})
    assert set(s) == {"x", "y"}
    with pytest.raises(TargetError, match="unknown arguments: z"):
        strategies_for(t("validate"), {"z": "st.integers()"})
    with pytest.raises(TargetError, match="must be a Hypothesis strategy"):
        strategies_for(t("validate"), {"n": "42"})
    with pytest.raises(TargetError, match="failed: AttributeError"):
        strategies_for(t("validate"), {"n": "st.nonexistent_thing()"})
    m = strategies_for(t("Point.norm1"))
    assert set(m) == {"self"}


def test_edge_strings_are_mixed_into_str():
    strategies_for(t("load"))  # installs the str strategy
    seen = set()

    from hypothesis import given, settings

    @settings(max_examples=400, database=None, derandomize=True)
    @given(st.from_type(str))
    def collect(s):
        seen.add(s)

    collect()
    assert seen & set(EDGE_STRINGS)
    assert any(s.strip().lstrip("+-").isdigit() for s in seen)


# --- running ---------------------------------------------------------------


def run(name, kw, timeout=0.3):
    tg = t(name)
    return Runner(tg, timeout, [HERE]).call(kw)


def test_hang_is_detected():
    assert run("forever", {"x": 1}).kind == "hang"


def test_hang_is_detected_even_if_the_code_swallows_the_interrupt():
    assert run("stubborn", {"x": 1}).kind == "hang"


def test_recursion_error_is_an_ordinary_failure():
    o = run("recurse", {"n": 0}, timeout=5)
    assert o.kind == "raise" and o.exc_type == "RecursionError"


def test_deliberate_raise_is_flagged():
    o = run("validate", {"n": -1})
    assert o.kind == "raise" and o.deliberate and o.exc_type == "ValueError"
    assert run("validate", {"n": 1}).value == 1


def test_library_exception_points_back_to_user_code():
    o = run("load", {"s": ""})
    assert o.exc_type == "json.decoder.JSONDecodeError"
    assert not o.deliberate
    assert o.user_frame and o.user_frame[0].endswith("misc.py")
    assert o.user_line == "return json.loads(s)"


def test_keyword_only_arguments_are_passed_by_name():
    o = run("kwonly", {"a": 1, "scale": 0})
    assert o.exc_type == "ZeroDivisionError"


def test_checker_requires_and_ensures_see_arguments_in_comprehensions():
    tg = t("validate")
    c = Checker(tg, Runner(tg, 1, [HERE]), Conditions(requires=["all(n >= k for k in [0])"], ensures=["all(result == n for _ in [1])"]))
    assert c.admissible({"n": 3}) and not c.admissible({"n": -3})
    assert c.judge({"n": 3})[0] is None


def test_checker_ensures_failure_and_error():
    tg = t("validate")
    c = Checker(tg, Runner(tg, 1, [HERE]), Conditions(ensures=["result > 100", "result.missing"]))
    key, _, detail = c.judge({"n": 3})
    assert key == ("ensures", 0) and detail["condition"] == "result > 100"
    c = Checker(tg, Runner(tg, 1, [HERE]), Conditions(ensures=["result.missing"]))
    key, _, detail = c.judge({"n": 3})
    assert key == ("ensures", 0) and "AttributeError" in detail["error"]


def test_allowed_and_deliberate_exceptions():
    tg = t("validate")
    r = Runner(tg, 1, [HERE])
    assert Checker(tg, r, Conditions(allowed=["ValueError"])).judge({"n": -1})[0] is None
    assert Checker(tg, r, Conditions(ignore_deliberate=True)).judge({"n": -1})[0] is None
    assert Checker(tg, r, Conditions()).judge({"n": -1})[0] is not None


def test_invalid_condition_is_reported():
    tg = t("validate")
    with pytest.raises(TargetError, match="not a valid Python expression"):
        Checker(tg, Runner(tg, 1, [HERE]), Conditions(ensures=["result >"]))


# --- shrinking and literals ------------------------------------------------


def test_shrink_int_finds_the_boundary():
    small, _ = shrink({"x": 98765}, lambda kw: kw["x"] >= 37)
    assert small == {"x": 37}
    small, _ = shrink({"x": -98765}, lambda kw: kw["x"] <= -12)
    assert small == {"x": -12}


def test_shrink_lists_strings_and_nesting():
    small, _ = shrink({"xs": [5, 9, 3, 8, 1]}, lambda kw: 8 in kw["xs"])
    assert small == {"xs": [8]}
    small, _ = shrink({"s": "hello\x00world"}, lambda kw: len(kw["s"]) >= 3)
    assert small == {"s": "aaa"}
    small, _ = shrink({"d": {"a": [1, 2], "b": 3}}, lambda kw: "a" in kw["d"])
    assert small == {"d": {"a": []}}
    small, _ = shrink({"p": (4, "zz")}, lambda kw: kw["p"][0] > 2)
    assert small == {"p": (3, "")}  # tuples keep their length
    small, _ = shrink({"a": 50, "b": 50}, lambda kw: kw["a"] + kw["b"] > 10, only={"b"})
    assert small == {"a": 50, "b": 0}


def test_shrink_never_accepts_a_candidate_that_passes():
    calls = []

    def pred(kw):
        calls.append(kw["x"])
        return kw["x"] % 7 == 0 and kw["x"] > 0

    small, _ = shrink({"x": 700}, pred)
    assert pred(small)


def test_literal_and_reconstructible():
    assert is_literal([1, "a", (2.5, None)])
    assert is_literal(float("nan")) is False  # repr is 'nan', not a literal
    assert not is_literal(object())
    ns = {"Point": load_target(f"{MISC}:Point.norm1").owner}
    assert reconstructible(ns["Point"](1, 2), ns) == ["Point"]
    assert reconstructible(object(), ns) is None


def test_isolate_copies_mutable_containers():
    xs = [[1], {"a": [2]}]
    c = engine._isolate(xs, deep=False)
    c[0].append(9)
    assert xs == [[1], {"a": [2]}]
    assert engine._isolate("abc", deep=False) == "abc"


def test_only_plain_types_are_shrunk_by_the_generic_shrinker():
    from prove_or_break.target import shrinkable_args

    assert shrinkable_args(t("validate")) == {"n"}
    assert shrinkable_args(t("validate"), {"n": "st.integers(1, 5)"}) == set()
    assert shrinkable_args(t("takes_point")) == set()  # a dataclass: its own constructor defines the space
