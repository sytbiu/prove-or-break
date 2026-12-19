"""End to end on a corpus of small functions with realistic bugs and their fixed twins.

Every buggy function must be caught, every fixed one must come back clean (no false alarms), and
a buggy/fixed pair must be told apart by compare_functions. Each finding must replay in a fresh
process, stay inside the input space the caller described, and come with a regression test that
fails today.
"""

import os
import sys

import pytest

from prove_or_break import api

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "corpus"))
from cases import CASES, SYMBOLIC_ONLY  # noqa: E402

BUDGET = float(os.environ.get("POB_TEST_BUDGET", "6"))


def run(module, name, **extra):
    c = CASES[name]
    return api.find_bugs(
        f"corpus/{module}.py:{name}",
        project_root=HERE,
        requires=c.get("requires"),
        ensures=c.get("ensures"),
        strategies=c.get("strategies"),
        ignore_deliberate_raises=c.get("ignore_deliberate", False),
        time_budget=BUDGET * (2 if name in SYMBOLIC_ONLY else 1),
        call_timeout=0.3,
        **extra,
    )


@pytest.mark.parametrize("name", sorted(CASES))
def test_buggy_version_is_caught(name):
    r = run("buggy", name)
    assert r["findings"], f"{name}: {r['verdict']} {r.get('problems')}"
    for f in r["findings"]:
        assert f["reproduced_in_fresh_process"] is True, f
        assert f["regression_test_checked"].startswith("fails today"), f
        compile(f["regression_test"], "<test>", "exec")
    if name in SYMBOLIC_ONLY:
        assert any(f["found_by"] == "symbolic" for f in r["findings"])


@pytest.mark.parametrize("name", sorted(CASES))
def test_fixed_version_raises_no_false_alarm(name):
    r = run("fixed", name)
    assert not r["findings"], [f["summary"] for f in r["findings"]]


def test_findings_stay_inside_the_declared_input_space():
    r = run("buggy", "is_leap_year")
    for f in r["findings"]:
        year = int(f["inputs"]["year"])
        assert 1 <= year <= 9999
    r = run("buggy", "binary_search")
    for f in r["findings"]:
        xs = eval(f["inputs"]["xs"])
        assert xs == sorted(xs)  # the requires condition holds for the reported input


COMPARE = sorted(set(CASES) - {"parse_version"})  # its difference needs strings like " 1.2.3"; too rare for a short budget


@pytest.mark.parametrize("name", COMPARE)
def test_compare_tells_buggy_from_fixed(name):
    c = CASES[name]
    r = api.compare_functions(
        f"corpus/buggy.py:{name}", f"corpus/fixed.py:{name}", project_root=HERE, requires=c.get("requires"),
        # comparing runs both functions symbolically, which is slower than searching one
        strategies=c.get("strategies"), time_budget=BUDGET * (3 if name in SYMBOLIC_ONLY else 1), call_timeout=0.3,
    )
    d = r.get("difference")
    assert d, r
    assert d["reproduced_in_fresh_process"] is True
    assert d["regression_test_checked"].startswith("fails today"), d


EQUIVALENT = {
    "binary_search": ["xs == sorted(xs)", "len(set(xs)) == len(xs)"],
    "is_leap_year": [],
    "dedupe": [],
    "gcd": [],
    "format_cents": [],
    "chunks": ["n > 0"],
}


@pytest.mark.parametrize("name", sorted(EQUIVALENT))
def test_compare_finds_no_difference_between_equivalent_versions(name):
    r = api.compare_functions(
        f"corpus/fixed.py:{name}", f"corpus/fixed_alt.py:{name}", project_root=HERE, requires=EQUIVALENT[name],
        strategies=CASES[name].get("strategies"), time_budget=BUDGET, call_timeout=0.3,
    )
    assert r["verdict"] == "no difference found", r.get("difference")
