"""Worker process: loads the user's code and runs a search or a replay. Reads JSON on stdin, writes
JSON on stdout. Keeping this out of the server process means the user's code can crash, hang in C,
print, or exhaust memory without taking the MCP server down."""

from __future__ import annotations

import base64
import contextlib
import io
import json
import os
import pickle
import sys
from typing import Any

from . import engine
from .engine import Conditions, Outcome, is_literal, short_repr
from .target import TargetError, load_target


def _limit_memory(mb: int) -> None:
    try:
        import resource

        soft = mb * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (soft, resource.getrlimit(resource.RLIMIT_AS)[1]))
    except Exception:
        pass  # not available on this platform (macOS ignores RLIMIT_AS, Windows has no resource)


def _rel(path: str | None, root: str | None) -> str | None:
    if not path:
        return None
    if root:
        try:
            r = os.path.relpath(path, root)
            if not r.startswith(".."):
                return r
        except ValueError:
            pass
    return path


def outcome_json(o: Outcome, root: str | None) -> dict[str, Any]:
    d: dict[str, Any] = {"kind": o.kind}
    if o.kind == "return":
        d["value"] = short_repr(o.value)
    elif o.kind == "raise":
        d["exception"] = o.exc_type
        d["message"] = o.exc_message
        if o.raised_at:
            d["raised_at"] = f"{_rel(o.raised_at[0], root)}:{o.raised_at[1]}"
            d["raised_line"] = o.raised_line
        if o.user_frame and o.user_frame != o.raised_at:
            d["in_your_code_at"] = f"{_rel(o.user_frame[0], root)}:{o.user_frame[1]}"
            d["your_line"] = o.user_line
        d["raised_deliberately"] = o.deliberate
    return d


def _inputs_json(kw: dict[str, Any], namespace: dict[str, Any] | None = None) -> dict[str, Any]:
    out = {}
    for k, v in kw.items():
        literal = is_literal(v)
        names = None if literal or namespace is None else engine.reconstructible(v, namespace)
        out[k] = {"repr": short_repr(v, 10**5) if (literal or names is not None) else short_repr(v),
                  "literal": literal or names is not None, "needs": names or []}
    return out


def _key_json(key: tuple) -> Any:
    return json.loads(json.dumps(key, default=str))


def _hypothesis_home() -> None:
    """Keep Hypothesis's cache files out of the user's project (by default it writes ./.hypothesis)."""
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    path = os.path.join(base, "prove-or-break", "hypothesis")
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        import tempfile

        path = os.path.join(tempfile.gettempdir(), "prove-or-break-hypothesis")
        os.makedirs(path, exist_ok=True)
    from hypothesis.configuration import set_hypothesis_home_dir

    set_hypothesis_home_dir(path)


def _warm_up(symbolic: bool) -> None:
    """Import the search libraries before the clock starts, so the time budget goes to searching."""
    import importlib

    importlib.import_module("hypothesis")
    if symbolic:
        try:
            importlib.import_module("hypothesis_crosshair_provider")
        except Exception:
            pass


def run(spec: dict[str, Any]) -> dict[str, Any]:
    _hypothesis_home()
    if spec["mode"] in ("hunt", "compare"):
        _warm_up(spec.get("symbolic", True))
    root = spec.get("project_root")
    shown = spec.get("display_root") or root
    if root:
        os.chdir(root)
    roots = [r for r in [root] if r]
    mode = spec["mode"]
    if mode == "hunt":
        t = load_target(spec["target"], root)
        if t.source_file:
            roots.append(os.path.dirname(t.source_file))
        cond = Conditions(spec.get("requires") or [], spec.get("ensures") or [], spec.get("allowed_exceptions") or [],
                          bool(spec.get("ignore_deliberate")))
        res = engine.hunt(
            t,
            cond,
            spec.get("strategies"),
            max_examples=spec.get("max_examples", 1000),
            symbolic_examples=spec.get("symbolic_examples", 300),
            time_budget=spec.get("time_budget", 60.0),
            call_timeout=spec.get("call_timeout", 2.0),
            user_roots=roots,
            symbolic=spec.get("symbolic", True),
        )
        findings = []
        for f in res["findings"]:
            findings.append(
                {
                    "key": _key_json(f.key),
                    "inputs": _inputs_json(f.kw, vars(t.module)),
                    "outcome": outcome_json(f.outcome, shown),
                    "condition": f.detail,
                    "found_by": f.found_by,
                    "pickled": base64.b64encode(f.pickled).decode() if f.pickled else None,
                }
            )
        return {
            "module": t.module.__name__,
            "qualname": t.qualname,
            "is_method": t.owner is not None,
            "params": [p.name for p in t.params],
            "kwonly": [p.name for p in t.params if p.kind == p.KEYWORD_ONLY],
            "findings": findings,
            "examples_run": res["examples_run"],
            "problems": res["problems"],
            "seconds": res["seconds"],
            "strategies": res["strategies"],
        }
    if mode == "compare":
        a = load_target(spec["a"], root)
        b = load_target(spec["b"], root)
        for t in (a, b):
            if t.source_file:
                roots.append(os.path.dirname(t.source_file))
        res = engine.compare(
            a,
            b,
            spec.get("strategies"),
            spec.get("requires"),
            max_examples=spec.get("max_examples", 1000),
            symbolic_examples=spec.get("symbolic_examples", 300),
            time_budget=spec.get("time_budget", 60.0),
            call_timeout=spec.get("call_timeout", 2.0),
            compare_messages=spec.get("compare_messages", False),
            compare_mutation=spec.get("compare_mutation", True),
            user_roots=roots,
            symbolic=spec.get("symbolic", True),
        )
        out: dict[str, Any] = {
            "a": {"module": a.module.__name__, "qualname": a.qualname, "params": [p.name for p in a.params],
                  "kwonly": [p.name for p in a.params if p.kind == p.KEYWORD_ONLY]},
            "b": {"module": b.module.__name__, "qualname": b.qualname, "params": [p.name for p in b.params],
                  "kwonly": [p.name for p in b.params if p.kind == p.KEYWORD_ONLY]},
            "is_method": a.owner is not None,
            "examples_run": res["examples_run"],
            "problems": res["problems"],
            "seconds": res["seconds"],
            "difference": None,
        }
        d = res["difference"]
        if d:
            out["difference"] = {
                "inputs": _inputs_json(d["kw"], vars(a.module)),
                "a": outcome_json(d["a"], shown),
                "b": outcome_json(d["b"], shown),
                "why": d["why"],
                "found_by": d["found_by"],
                "pickled": base64.b64encode(d["pickled"]).decode() if d["pickled"] else None,
            }
        return out
    if mode == "replay":
        # Load the code first: the pickled inputs may contain instances of its classes.
        if "b" in spec:
            a = load_target(spec["a"], root)
            b = load_target(spec["b"], root)
            kw = pickle.loads(base64.b64decode(spec["pickled"]))  # noqa: S301 - produced by our own worker
            ra = engine.Runner(a, spec.get("call_timeout", 2.0), roots)
            rb = engine.Runner(b, spec.get("call_timeout", 2.0), roots)
            mapping = {pa.name: pb.name for pa, pb in zip(a.params, b.params)}
            import copy

            ka = copy.deepcopy(kw)
            kb = {mapping.get(k, k): v for k, v in copy.deepcopy(kw).items()}
            oa, ob = ra.call(ka), rb.call(kb)
            why = engine.same_behaviour(oa, ob, ka, {k: kb[mapping.get(k, k)] for k in ka},
                                        spec.get("compare_messages", False), spec.get("compare_mutation", True))
            return {"why": why}
        t = load_target(spec["target"], root)
        kw = pickle.loads(base64.b64decode(spec["pickled"]))  # noqa: S301 - produced by our own worker
        if t.source_file:
            roots.append(os.path.dirname(t.source_file))
        cond = Conditions(spec.get("requires") or [], spec.get("ensures") or [], spec.get("allowed_exceptions") or [],
                          bool(spec.get("ignore_deliberate")))
        checker = engine.Checker(t, engine.Runner(t, spec.get("call_timeout", 2.0), roots), cond)
        key, _, _ = checker.judge(kw)
        return {"key": _key_json(key) if key else None}
    if mode == "run_test":
        # Same import setup as the search, then run the generated test functions directly.
        for spec_target in spec["targets"]:
            load_target(spec_target, root)
        ns: dict[str, Any] = {"__name__": "prove_or_break_regression"}
        try:
            exec(compile(spec["code"], "<regression test>", "exec"), ns)  # noqa: S102 - code we generated
        except Exception as e:
            return {"result": "error", "detail": f"{type(e).__name__}: {e}"}
        tests = [v for k, v in ns.items() if k.startswith("test_") and callable(v)]
        import signal as _signal

        def _on_alarm(signum, frame):  # noqa: ARG001
            raise engine._Alarm()

        for fn in tests:
            old = None
            if hasattr(_signal, "setitimer"):
                old = _signal.signal(_signal.SIGALRM, _on_alarm)
                _signal.setitimer(_signal.ITIMER_REAL, spec.get("timeout", 5.0), 0.05)
            try:
                fn()
            except engine._Alarm:
                return {"result": "failed", "detail": "timed out"}
            except BaseException as e:  # AssertionError, the bug's own exception, pytest's Failed
                if isinstance(e, (KeyboardInterrupt, SystemExit)):
                    raise
                return {"result": "failed", "detail": f"{type(e).__name__}: {short_repr(str(e), 200)[1:-1]}"}
            finally:
                if hasattr(_signal, "setitimer"):
                    _signal.setitimer(_signal.ITIMER_REAL, 0)
                    _signal.signal(_signal.SIGALRM, old)
        return {"result": "passed"}
    raise ValueError(f"unknown mode {mode}")


def main() -> int:
    spec = json.loads(sys.stdin.read())
    _limit_memory(int(spec.get("memory_mb", 4096)))
    real_stdout = sys.stdout
    captured = io.StringIO()
    # The user's code may print; keep stdout for our JSON only.
    noise = io.StringIO()
    with contextlib.redirect_stdout(captured), contextlib.redirect_stderr(noise):
        try:
            result: dict[str, Any] = {"ok": True, "result": run(spec)}
        except TargetError as e:
            result = {"ok": False, "error": str(e)}
        except MemoryError:
            result = {"ok": False, "error": "the code under test ran out of memory"}
    if captured.getvalue():
        result["printed"] = short_repr(captured.getvalue(), 2000)[1:-1]
    text = json.dumps(result)
    if spec.get("result_path"):
        with open(spec["result_path"], "w", encoding="utf-8") as fh:
            fh.write(text)
    else:
        real_stdout.write(text)
        real_stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
