"""What the MCP tools and the CLI call: run the worker, confirm findings in a fresh process, and
turn them into readable results with ready-to-paste regression tests."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from typing import Any


class UsageError(Exception):
    """Bad input; the message is for the user."""


MAX_BUDGET = 600.0


def _check_common(time_budget: float, call_timeout: float) -> None:
    if not (1 <= time_budget <= MAX_BUDGET):
        raise UsageError(f"time_budget must be between 1 and {MAX_BUDGET:g} seconds")
    if not (0.05 <= call_timeout <= 60):
        raise UsageError("call_timeout must be between 0.05 and 60 seconds")


def _root(project_root: str | None) -> str | None:
    if project_root is None:
        return None
    r = os.path.abspath(os.path.expanduser(project_root))
    if not os.path.isdir(r):
        raise UsageError(f"project_root is not a directory: {project_root}")
    return r


def _cwd() -> str | None:
    try:
        return os.getcwd()
    except OSError:
        return None


def _abs_target(target: str, root: str | None) -> str:
    """File paths in a target are relative to project_root if given, else to the current directory.
    The worker runs elsewhere, so make them absolute here."""
    if not isinstance(target, str) or ":" not in target:
        return target
    where, _, name = target.rpartition(":")
    if (where.endswith(".py") or "/" in where or os.sep in where) and not os.path.isabs(where):
        where = os.path.abspath(os.path.join(root, where) if root else where)
    return f"{where}:{name}"


def _worker(spec: dict[str, Any], python: str | None, timeout: float) -> dict[str, Any]:
    exe = python or sys.executable
    with tempfile.TemporaryDirectory(prefix="prove-or-break-") as tmp:
        result_path = os.path.join(tmp, "result.json")
        spec = {**spec, "result_path": result_path}
        env = dict(os.environ)
        env.setdefault("PYTHONHASHSEED", "0")
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        try:
            proc = subprocess.run(
                [exe, "-m", "prove_or_break.worker"],
                input=json.dumps(spec),
                capture_output=True,
                text=True,
                timeout=timeout,
                cwd=spec.get("project_root") or tmp,
                env=env,
            )
        except subprocess.TimeoutExpired:
            raise UsageError(
                "the search did not finish in time; the code may be stuck in a call that can't be "
                "interrupted (C code or a blocking system call). Try a smaller time_budget or call_timeout."
            ) from None
        except FileNotFoundError:
            raise UsageError(f"python interpreter not found: {exe}") from None
        if not os.path.exists(result_path):
            err = (proc.stderr or "").strip().splitlines()
            tail = "\n".join(err[-8:])
            if "No module named prove_or_break" in (proc.stderr or ""):
                raise UsageError(f"prove-or-break is not installed in {exe}; install it there or leave 'python' out")
            raise UsageError(f"the code under test killed the worker process (exit code {proc.returncode}). {tail}".strip())
        with open(result_path, encoding="utf-8") as fh:
            data = json.load(fh)
    if not data.get("ok"):
        raise UsageError(data.get("error", "unknown error"))
    res = data["result"]
    if data.get("printed"):
        res["printed_by_your_code"] = data["printed"]
    return res


# ---------------------------------------------------------------------------
# Regression tests
# ---------------------------------------------------------------------------


def _call_expr(func: str, params: list[str], kwonly: list[str]) -> str:
    pos = [p for p in params if p not in kwonly]
    parts = pos + [f"{p}={p}" for p in kwonly]
    return f"{func}({', '.join(parts)})"


def _assignments(inputs: dict[str, Any], pickled: str | None) -> tuple[list[str], bool]:
    """Lines that set up the inputs. Plain literals are inlined; otherwise the exact input is
    restored from a pickle so the test reproduces the failure."""
    if all(v["literal"] for v in inputs.values()):
        return [f"{name} = {v['repr']}" for name, v in inputs.items()], False
    if not pickled:
        return [f"{name} = {v['repr']}  # not a plain literal; adjust" for name, v in inputs.items()], False
    names = ", ".join(inputs)
    shown = ", ".join(f"{k}={v['repr']}" for k, v in inputs.items())
    lines = [f"# exact inputs, saved by prove-or-break (shown: {shown})"]
    lines.append(f'_inputs = pickle.loads(base64.b64decode("{pickled}"))')
    lines.append(f"{names}{',' if len(inputs) == 1 else ''} = {', '.join(f'_inputs[{k!r}]' for k in inputs)}")
    return lines, True


def _test_name(func: str, n: int) -> str:
    base = func.replace(".", "_").lower()
    return f"test_{base}_found_by_prove_or_break_{n}"


def regression_test(res: dict[str, Any], f: dict[str, Any], n: int) -> str:
    module, qual = res["module"], res["qualname"]
    top = qual.split(".")[0]
    inputs = dict(f["inputs"])
    is_method = res["is_method"]
    self_in = inputs.pop("self", None) if is_method else None
    all_inputs = ({"self": self_in} if self_in else {}) | inputs
    setup, uses_pickle = _assignments(all_inputs, f.get("pickled"))
    call_target = f"self.{qual.split('.', 1)[1]}" if is_method else qual
    if is_method:
        call_target = "self." + qual.rsplit(".", 1)[1]
    call = _call_expr(call_target, res["params"], res["kwonly"])
    o = f["outcome"]
    needed = {n for v in all_inputs.values() for n in v.get("needs", [])}
    if uses_pickle:
        imports = [f"import {module}  # noqa: F401  (needed to unpickle)"] if is_method else [f"from {module} import {top}"]
    else:
        names = sorted(needed | (set() if is_method else {top}))
        imports = [f"from {module} import {', '.join(names)}"] if names else []
    if uses_pickle:
        imports = ["import base64", "import pickle"] + imports
    body: list[str] = []
    if o["kind"] == "raise" and o.get("raised_deliberately"):
        imports.insert(0, "import pytest")
        body.append(f"# {qual} raises {o['exception']} on purpose here. If that is intended, this test")
        body.append("# documents it; if not, change the expectation and fix the code.")
        body.append(f"with pytest.raises({o['exception'].rsplit('.', 1)[-1]}):")
        body.append(f"    {call}")
    elif o["kind"] == "raise":
        body.append(f"# Fails today: {o['exception']}: {o.get('message', '')}".rstrip(": "))
        body.append(call)
    elif o["kind"] == "hang":
        body.append("# Fails today: this call did not finish within the time limit.")
        body.append(call)
    else:
        cond = (f.get("condition") or {}).get("condition", "")
        body.append(f"# Fails today: returns {o.get('value')}")
        body.append(f"result = {call}")
        body.append(f"assert {cond}")
    lines = imports + ["", "", f"def {_test_name(qual, n)}():"]
    lines += ["    " + s for s in setup + body]
    return "\n".join(lines) + "\n"


def _compare_test(res: dict[str, Any], d: dict[str, Any], compare_mutation: bool) -> str:
    a, b = res["a"], res["b"]
    ta, tb = a["qualname"].split(".")[0], b["qualname"].split(".")[0]
    inputs = dict(d["inputs"])
    setup, uses_pickle = _assignments(inputs, d.get("pickled"))
    imports = ["import base64", "import copy", "import pickle"] if uses_pickle else ["import copy"]
    needed = sorted({n for v in inputs.values() for n in v.get("needs", [])} - {ta, tb})
    if needed and not uses_pickle:
        imports.append(f"from {a['module']} import {', '.join(needed)}")
    if ta == tb and a["module"] != b["module"]:
        imports += [f"from {a['module']} import {ta} as old_{ta}", f"from {b['module']} import {tb} as new_{tb}"]
        name_a, name_b = f"old_{a['qualname']}", f"new_{b['qualname']}"
    else:
        imports += [f"from {a['module']} import {ta}"] + ([f"from {b['module']} import {tb}"] if (a["module"], ta) != (b["module"], tb) else [])
        name_a, name_b = a["qualname"], b["qualname"]
    pos = [p for p in a["params"] if p not in a["kwonly"]]
    kwa = [p for p in a["params"] if p in a["kwonly"]]
    kwb = {pa: pb for pa, pb in zip(a["params"], b["params"]) if pa in a["kwonly"]}
    tup = "(" + ", ".join(pos) + ("," if len(pos) == 1 else "") + ")"
    kwd_a = "{" + ", ".join(f"{p!r}: {p}" for p in kwa) + "}"
    kwd_b = "{" + ", ".join(f"{kwb[p]!r}: {p}" for p in kwa) + "}"
    body = list(setup)
    body.append(f"# {d['why']}: old returns {_describe(d['a'])}, new returns {_describe(d['b'])}")
    body += [
        "def outcome(f, args, kwargs):",
        "    try:",
        "        return ('returned', f(*args, **kwargs))",
        "    except Exception as e:",
        "        return ('raised', type(e))",
        "",
        f"old_args, old_kwargs = copy.deepcopy({tup}), copy.deepcopy({kwd_a})",
        f"new_args, new_kwargs = copy.deepcopy({tup}), copy.deepcopy({kwd_b})",
        f"assert outcome({name_b}, new_args, new_kwargs) == outcome({name_a}, old_args, old_kwargs)",
    ]
    if compare_mutation:
        body.append("assert new_args == old_args and list(new_kwargs.values()) == list(old_kwargs.values())")
    name = f"test_{b['qualname'].replace('.', '_').lower()}_matches_{a['qualname'].replace('.', '_').lower()}"
    lines = imports + ["", "", f"def {name}():"] + [("    " + x) if x else "" for x in body]
    return "\n".join(lines) + "\n"


def _describe(o: dict[str, Any]) -> str:
    if o["kind"] == "return":
        return o["value"]
    if o["kind"] == "raise":
        return f"raises {o['exception']}"
    return "does not finish"


# ---------------------------------------------------------------------------
# Public functions
# ---------------------------------------------------------------------------


def _check_test(code: str, targets: list[str], root: str | None, python: str | None, timeout: float, expect: str) -> str:
    """Run a generated regression test once and say whether it behaves as intended."""
    try:
        r = _worker({"mode": "run_test", "code": code, "targets": targets, "project_root": root, "timeout": timeout},
                    python, timeout=timeout * 3 + 60)
    except UsageError as e:
        return f"could not run it: {e}"
    if r["result"] == "error":
        return f"could not run it: {r.get('detail')}"
    if r["result"] == expect:
        return "fails today, as it should until the bug is fixed" if expect == "failed" else "passes today (it pins down the current behaviour)"
    return f"unexpectedly {r['result']}" + (f" ({r['detail']})" if r.get("detail") else "")


def _summary(f: dict[str, Any]) -> str:
    o = f["outcome"]
    args = ", ".join(f"{k}={v['repr']}" for k, v in f["inputs"].items())
    if o["kind"] == "raise":
        where = o.get("in_your_code_at") or o.get("raised_at") or "?"
        tail = " (raised on purpose by your code)" if o.get("raised_deliberately") else ""
        return f"({args}) raises {o['exception']}: {o.get('message', '')} at {where}{tail}"
    if o["kind"] == "hang":
        return f"({args}) does not finish within the time limit"
    c = f.get("condition") or {}
    extra = f" (evaluating it raised {c['error']})" if c.get("error") else ""
    return f"({args}) returns {o.get('value')}, which breaks: {c.get('condition')}{extra}"


def find_bugs(
    target: str,
    project_root: str | None = None,
    requires: list[str] | None = None,
    ensures: list[str] | None = None,
    allowed_exceptions: list[str] | None = None,
    strategies: dict[str, str] | None = None,
    ignore_deliberate_raises: bool = False,
    time_budget: float = 60.0,
    call_timeout: float = 2.0,
    symbolic: bool = True,
    python: str | None = None,
) -> dict[str, Any]:
    _check_common(time_budget, call_timeout)
    root = _root(project_root)
    shown_target, target = target, _abs_target(target, root)
    spec = {
        "mode": "hunt",
        "display_root": root or _cwd(),
        "target": target,
        "project_root": root,
        "requires": requires or [],
        "ensures": ensures or [],
        "allowed_exceptions": allowed_exceptions or [],
        "ignore_deliberate": ignore_deliberate_raises,
        "strategies": strategies or {},
        "time_budget": time_budget,
        "call_timeout": call_timeout,
        "symbolic": symbolic,
    }
    res = _worker(spec, python, timeout=time_budget * 1.5 + 60)
    findings = []
    for i, f in enumerate(res["findings"], 1):
        confirmed = None
        if f.get("pickled"):
            try:
                rep = _worker({"mode": "replay", "target": target, "project_root": root, "pickled": f["pickled"],
                               "requires": requires or [], "ensures": ensures or [],
                               "allowed_exceptions": allowed_exceptions or [],
                               "ignore_deliberate": ignore_deliberate_raises, "call_timeout": call_timeout},
                              python, timeout=call_timeout * 4 + 60)
                confirmed = rep["key"] == f["key"]
            except UsageError:
                confirmed = False
        test_code = regression_test(res, f, i)
        expect = "passed" if f["outcome"].get("raised_deliberately") else "failed"
        entry = {
            "summary": _summary(f),
            "inputs": {k: v["repr"] for k, v in f["inputs"].items()},
            "what_happened": f["outcome"],
            "found_by": f["found_by"],
            "reproduced_in_fresh_process": confirmed,
            "regression_test": test_code,
            "regression_test_checked": _check_test(test_code, [target], root, python, max(1.0, call_timeout * 2), expect),
        }
        if f.get("condition"):
            entry["broken_condition"] = f["condition"]
        findings.append(entry)
    out: dict[str, Any] = {
        "target": shown_target,
        "verdict": _verdict(findings),
        "findings": findings,
        "searched": {
            "random_examples": res["examples_run"]["random"],
            "symbolic_examples": res["examples_run"]["symbolic"],
            "seconds": res["seconds"],
            "inputs_generated_from": res["strategies"],
        },
        "note": (
            "No failure found means none was found in this search, not that the function is correct."
            if not findings else
            "Each input was replayed in a fresh process; regression tests fail until the bug is fixed "
            "(or, for deliberate raises, document the current behaviour)."
        ),
    }
    if res.get("problems"):
        out["problems"] = sorted(set(res["problems"]))
    if res.get("printed_by_your_code"):
        out["printed_by_your_code"] = res["printed_by_your_code"]
    return out


def _verdict(findings: list[dict[str, Any]]) -> str:
    if not findings:
        return "no failures found"
    crashes = sum(1 for f in findings if f["what_happened"]["kind"] == "raise" and not f["what_happened"].get("raised_deliberately"))
    deliberate = sum(1 for f in findings if f["what_happened"].get("raised_deliberately"))
    hangs = sum(1 for f in findings if f["what_happened"]["kind"] == "hang")
    broken = sum(1 for f in findings if f["what_happened"]["kind"] == "return")
    parts = []
    if crashes:
        parts.append(f"{crashes} unexpected exception{'s' if crashes > 1 else ''}")
    if broken:
        parts.append(f"{broken} broken condition{'s' if broken > 1 else ''}")
    if hangs:
        parts.append("a call that does not finish")
    if deliberate:
        parts.append(f"{deliberate} deliberate raise{'s' if deliberate > 1 else ''} to confirm")
    return ", ".join(parts)


def compare_functions(
    old: str,
    new: str,
    project_root: str | None = None,
    requires: list[str] | None = None,
    strategies: dict[str, str] | None = None,
    compare_exception_messages: bool = False,
    compare_argument_mutation: bool = True,
    time_budget: float = 60.0,
    call_timeout: float = 2.0,
    symbolic: bool = True,
    python: str | None = None,
) -> dict[str, Any]:
    _check_common(time_budget, call_timeout)
    root = _root(project_root)
    shown = (old, new)
    old, new = _abs_target(old, root), _abs_target(new, root)
    spec = {
        "mode": "compare",
        "display_root": root or _cwd(),
        "a": old,
        "b": new,
        "project_root": root,
        "requires": requires or [],
        "strategies": strategies or {},
        "compare_messages": compare_exception_messages,
        "compare_mutation": compare_argument_mutation,
        "time_budget": time_budget,
        "call_timeout": call_timeout,
        "symbolic": symbolic,
    }
    res = _worker(spec, python, timeout=time_budget * 1.5 + 60)
    out: dict[str, Any] = {
        "old": shown[0],
        "new": shown[1],
        "searched": {
            "random_examples": res["examples_run"]["random"],
            "symbolic_examples": res["examples_run"]["symbolic"],
            "seconds": res["seconds"],
        },
    }
    d = res["difference"]
    if d is None:
        out["verdict"] = "no difference found"
        out["note"] = ("No difference was found in this search. That is evidence, not a proof that the "
                       "two functions are equivalent.")
    else:
        confirmed = None
        if d.get("pickled"):
            try:
                rep = _worker({"mode": "replay", "a": old, "b": new, "project_root": root, "pickled": d["pickled"],
                               "compare_messages": compare_exception_messages,
                               "compare_mutation": compare_argument_mutation, "call_timeout": call_timeout},
                              python, timeout=call_timeout * 8 + 60)
                confirmed = rep["why"] is not None
            except UsageError:
                confirmed = False
        args = ", ".join(f"{k}={v['repr']}" for k, v in d["inputs"].items())
        test_code = _compare_test(res, d, compare_argument_mutation)
        out["verdict"] = "behaviour differs"
        out["difference"] = {
            "summary": f"({args}): old {_describe(d['a'])}, new {_describe(d['b'])}",
            "why": d["why"],
            "inputs": {k: v["repr"] for k, v in d["inputs"].items()},
            "old": d["a"],
            "new": d["b"],
            "found_by": d["found_by"],
            "reproduced_in_fresh_process": confirmed,
            "regression_test": test_code,
            "regression_test_checked": _check_test(test_code, [old, new], root, python, max(1.0, call_timeout * 4), "failed"),
        }
    if res.get("problems"):
        out["problems"] = sorted(set(res["problems"]))
    if res.get("printed_by_your_code"):
        out["printed_by_your_code"] = res["printed_by_your_code"]
    return out
