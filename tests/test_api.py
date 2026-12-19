"""The public functions: worker isolation, error messages, regression tests."""

import os

import pytest

from prove_or_break import api

HERE = os.path.dirname(__file__)
MISC = os.path.join(HERE, "samples", "misc.py")


def find(name, **kw):
    kw.setdefault("time_budget", 4)
    kw.setdefault("call_timeout", 0.3)
    return api.find_bugs(f"{MISC}:{name}", **kw)


def test_bad_arguments_are_rejected():
    with pytest.raises(api.UsageError, match="time_budget"):
        api.find_bugs(f"{MISC}:validate", time_budget=0)
    with pytest.raises(api.UsageError, match="call_timeout"):
        api.find_bugs(f"{MISC}:validate", call_timeout=100)
    with pytest.raises(api.UsageError, match="not a directory"):
        api.find_bugs(f"{MISC}:validate", project_root="/definitely/not/here")
    with pytest.raises(api.UsageError, match="no attribute"):
        api.find_bugs(f"{MISC}:missing")
    with pytest.raises(api.UsageError, match="interpreter not found"):
        api.find_bugs(f"{MISC}:validate", python="/no/such/python")


def test_crashing_process_is_reported_not_fatal():
    with pytest.raises(api.UsageError, match="killed the worker"):
        find("crash_process")


def test_output_of_the_code_is_captured():
    r = find("noisy", symbolic=False)
    assert r["verdict"] == "no failures found"
    assert "hello from the code under test" in r["printed_by_your_code"]


def test_deliberate_raise_gets_a_pinning_test():
    r = find("validate", symbolic=False)
    (f,) = r["findings"]
    assert f["what_happened"]["raised_deliberately"]
    assert "pytest.raises(ValueError)" in f["regression_test"]
    assert f["regression_test_checked"].startswith("passes today")
    assert r["verdict"] == "1 deliberate raise to confirm"
    r = find("validate", symbolic=False, ignore_deliberate_raises=True)
    assert not r["findings"]


def test_hang_and_method_findings():
    r = find("forever", symbolic=False, time_budget=3)
    assert r["findings"][0]["what_happened"]["kind"] == "hang"
    assert r["findings"][0]["regression_test_checked"].startswith("fails today")
    r = find("takes_point", time_budget=8)
    # needs p.x == 7 and p.y == 7: random search rarely, symbolic search reliably
    assert any(f["what_happened"].get("exception") == "RuntimeError" for f in r["findings"]), r
    test = r["findings"][0]["regression_test"]
    assert "Point(x=7, y=7)" in test and "from misc import" in test


def test_method_regression_test_reconstructs_self():
    r = api.find_bugs(f"{MISC}:Point.norm1", ensures=["result < 5"], time_budget=4, symbolic=False)
    (f,) = r["findings"]
    assert "self = Point(" in f["regression_test"] and "self.norm1()" in f["regression_test"]
    assert f["regression_test_checked"].startswith("fails today")


def test_library_exception_is_located_in_user_code():
    r = find("load", symbolic=False)
    f = r["findings"][0]
    assert f["what_happened"]["exception"] == "json.decoder.JSONDecodeError"
    assert f["what_happened"]["your_line"] == "return json.loads(s)"
    assert f["regression_test_checked"].startswith("fails today")


def test_requires_that_reject_everything_are_reported():
    r = find("validate", requires=["n != n"], symbolic=False)
    assert not r["findings"]
    assert any("rejected" in p for p in r["problems"])


def test_compare_requires_matching_arity():
    with pytest.raises(api.UsageError, match="can't be compared"):
        api.compare_functions(f"{MISC}:validate", f"{MISC}:kwonly", time_budget=3)


def test_keyword_only_regression_test():
    r = find("kwonly", symbolic=False)
    (f,) = r["findings"]
    assert "scale=scale" in f["regression_test"]
    assert f["regression_test_checked"].startswith("fails today")


def test_no_cache_files_are_left_in_the_project(tmp_path):
    (tmp_path / "mod.py").write_text("def f(s: str) -> int:\n    return len(s)\n")
    r = api.find_bugs("mod.py:f", project_root=str(tmp_path), time_budget=3, symbolic=False)
    assert r["verdict"] == "no failures found"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["mod.py"]
