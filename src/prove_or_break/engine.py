"""The search itself. Runs inside a worker process, never in the MCP server process.

Two searches share one test body: Hypothesis with its normal random generation and shrinking, and
Hypothesis driven by CrossHair, which explores the function's branches symbolically and finds
inputs that random testing almost never hits (a == 1000, a particular string prefix, ...).
Every failure is replayed concretely, shrunk to a small input by a generic shrinker that only
accepts candidates that still fail the same way, and reported with where it happened.
"""

from __future__ import annotations

import ast
import copy
import math
import os
import pickle
import signal
import time
import traceback
from dataclasses import dataclass, field
from typing import Any, Callable

from .target import Target, TargetError, shrinkable_args, strategies_for

REPR_LIMIT = 400
MIN_EXAMPLES = 30  # a search always tries at least this many inputs, even past its time share


class _Alarm(BaseException):
    """Raised by the per-call timer. BaseException so user code's `except Exception` can't swallow it."""


class _StopSearch(BaseException):
    """Raised from the test body when a search's time is up; Hypothesis lets it through untouched."""


@dataclass
class Outcome:
    kind: str  # "return" | "raise" | "hang"
    value: Any = None
    exc_type: str | None = None
    exc_message: str | None = None
    raised_at: tuple[str, int] | None = None  # last frame
    raised_line: str | None = None
    user_frame: tuple[str, int] | None = None  # last frame inside the user's code
    user_line: str | None = None
    deliberate: bool = False

    def key(self) -> tuple:
        if self.kind == "raise":
            return ("raise", self.exc_type, self.raised_at)
        return (self.kind,)


def short_repr(v: Any, limit: int = REPR_LIMIT) -> str:
    try:
        r = repr(v)
    except Exception as e:  # a broken __repr__ is itself worth seeing
        r = f"<repr failed: {type(e).__name__}>"
    if len(r) > limit:
        r = r[: limit - 20] + f"... ({len(r)} chars)"
    return r


def is_literal(v: Any) -> bool:
    """True if repr(v) evaluates back to an equal value, so a regression test can inline it."""
    try:
        r = repr(v)
        back = ast.literal_eval(r)
    except Exception:
        return False
    try:
        return type(back) is type(v) and _same_value(back, v)
    except Exception:
        return False


def reconstructible(v: Any, namespace: dict[str, Any]) -> list[str] | None:
    """If repr(v) evaluates back to an equal value using only names from the module that defines
    the code under test (e.g. a dataclass), return those names; else None."""
    try:
        r = repr(v)
        tree = ast.parse(r, mode="eval")
    except Exception:
        return None
    names = sorted({n.id for n in ast.walk(tree) if isinstance(n, ast.Name)})
    if any(n not in namespace or not isinstance(namespace[n], type) for n in names):
        return None
    for node in ast.walk(tree):  # only literals, names and calls on names
        if isinstance(node, (ast.Attribute, ast.Lambda, ast.NamedExpr, ast.Subscript, ast.Starred)):
            return None
    try:
        back = eval(compile(tree, "<repr>", "eval"), {"__builtins__": {}}, {n: namespace[n] for n in names})  # noqa: S307
        return names if _same_value(back, v) else None
    except Exception:
        return None


def _same_value(a: Any, b: Any) -> bool:
    if type(a) is not type(b):
        return False
    if isinstance(a, float):
        return a == b or (math.isnan(a) and math.isnan(b))
    if isinstance(a, (list, tuple)):
        return len(a) == len(b) and all(_same_value(x, y) for x, y in zip(a, b))
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_same_value(a[k], b[k]) for k in a)
    if isinstance(a, (set, frozenset)):
        return a == b
    try:
        eq = a == b
        if isinstance(eq, bool):
            return eq
    except Exception:
        pass
    return short_repr(a, 10**6) == short_repr(b, 10**6)


class Runner:
    """Calls the target with a per-call time limit and turns what happened into an Outcome."""

    def __init__(self, target: Target, timeout: float, user_roots: list[str]):
        self.t = target
        self.timeout = timeout
        self.user_roots = [os.path.abspath(r) + os.sep for r in user_roots if r]
        self._fn = target.func

    def _is_user(self, filename: str) -> bool:
        f = os.path.abspath(filename)
        if self.t.source_file and f == self.t.source_file:
            return True
        if "site-packages" in f or "dist-packages" in f:
            return False
        return any(f.startswith(r) for r in self.user_roots)

    def call(self, kw: dict[str, Any], timeout: float | None = None) -> Outcome:
        kw = dict(kw)
        this = kw.pop("self", None)
        args = [kw[p.name] for p in self.t.params if p.kind != p.KEYWORD_ONLY]
        kwonly = {p.name: kw[p.name] for p in self.t.params if p.kind == p.KEYWORD_ONLY}
        limit = self.timeout if timeout is None else timeout
        use_alarm = limit > 0 and hasattr(signal, "setitimer")
        armed = [False]
        old = None

        def _on_alarm(signum, frame):  # noqa: ARG001
            if armed[0]:
                raise _Alarm()

        def disarm() -> None:
            armed[0] = False
            if use_alarm:
                signal.setitimer(signal.ITIMER_REAL, 0)

        if use_alarm:
            old = signal.signal(signal.SIGALRM, _on_alarm)
        try:
            try:
                if use_alarm:
                    armed[0] = True
                    # The timer repeats: an alarm that lands somewhere it gets swallowed (a bare
                    # except in the code under test, a __del__ during garbage collection) is
                    # followed by another one until the call really stops.
                    signal.setitimer(signal.ITIMER_REAL, limit, 0.05)
                if this is not None:
                    value = self._fn(this, *args, **kwonly)
                else:
                    value = self._fn(*args, **kwonly)
                disarm()
                return Outcome("return", value=value)
            except _Alarm:
                disarm()
                return Outcome("hang")
            except Exception as e:
                disarm()
                return self._raised(e)
        except _Alarm:  # landed in our own bookkeeping after the limit had passed
            disarm()
            return Outcome("hang")
        finally:
            disarm()
            if use_alarm:
                signal.signal(signal.SIGALRM, old)

    def _raised(self, e: BaseException) -> Outcome:
        frames = traceback.extract_tb(e.__traceback__)[1:]  # drop Runner.call
        last = frames[-1] if frames else None
        user = None
        for fr in reversed(frames):
            if self._is_user(fr.filename):
                user = fr
                break
        line = (last.line or "").strip() if last else ""
        return Outcome(
            "raise",
            exc_type=type(e).__qualname__ if type(e).__module__ == "builtins" else f"{type(e).__module__}.{type(e).__qualname__}",
            exc_message=short_repr(str(e), 300)[1:-1] if str(e) else "",
            raised_at=(last.filename, last.lineno) if last else None,
            raised_line=line or None,
            user_frame=(user.filename, user.lineno) if user else None,
            user_line=(user.line or "").strip() if user else None,
            deliberate=bool(last) and self._is_user(last.filename) and line.startswith("raise"),
        )


@dataclass
class Conditions:
    requires: list[str] = field(default_factory=list)
    ensures: list[str] = field(default_factory=list)
    allowed: list[str] = field(default_factory=list)  # exception names that are fine
    ignore_deliberate: bool = False  # exceptions from a raise statement in the user's code are fine


def _compile(exprs: list[str], what: str) -> list[Any]:
    out = []
    for e in exprs:
        try:
            out.append(compile(e, f"<{what}>", "eval"))
        except SyntaxError as err:
            raise TargetError(f"{what} {e!r} is not a valid Python expression: {err.msg}") from err
    return out


class Checker:
    """Decides whether one input is a failure, and which kind."""

    def __init__(self, target: Target, runner: Runner, cond: Conditions):
        self.t = target
        self.runner = runner
        self.cond = cond
        self.req = _compile(cond.requires, "requires")
        self.ens = _compile(cond.ensures, "ensures")
        self.env = dict(vars(target.module))

    def admissible(self, kw: dict[str, Any]) -> bool:
        # One namespace, used as globals: comprehensions in the condition can then see the arguments.
        ns = {**self.env, **kw}
        for code in self.req:
            try:
                if not eval(code, ns):  # noqa: S307 - user's own condition
                    return False
            except Exception:
                return False
        return True

    def _allowed(self, out: Outcome) -> bool:
        if out.kind != "raise" or not out.exc_type:
            return False
        if self.cond.ignore_deliberate and out.deliberate:
            return True
        short = out.exc_type.rsplit(".", 1)[-1]
        return out.exc_type in self.cond.allowed or short in self.cond.allowed

    def judge(self, kw: dict[str, Any]) -> tuple[tuple | None, Outcome, dict | None]:
        """Returns (failure key or None, outcome, detail for condition failures)."""
        out = self.runner.call(kw)
        if out.kind == "hang":
            return ("hang",), out, None
        if out.kind == "raise":
            if self._allowed(out):
                return None, out, None
            return out.key(), out, None
        for i, code in enumerate(self.ens):
            env = {**self.env, **kw, "result": out.value}
            try:
                ok = eval(code, env)  # noqa: S307
            except Exception as e:
                return ("ensures", i), out, {"condition": self.cond.ensures[i], "error": f"{type(e).__name__}: {e}"}
            if not ok:
                return ("ensures", i), out, {"condition": self.cond.ensures[i]}
        return None, out, None


# ---------------------------------------------------------------------------
# Generic shrinking
# ---------------------------------------------------------------------------


def _int_candidates(n: int):
    if n == 0:
        return
    yield 0
    if n < 0:
        yield -n
    # binary search towards zero, keeping the sign
    lo, hi = 0, abs(n)
    sign = 1 if n > 0 else -1
    seen = set()
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if mid not in seen:
            seen.add(mid)
            yield sign * mid
        lo = mid
    if abs(n) > 1:
        yield sign * (abs(n) - 1)


def _float_candidates(x: float):
    if x != x or x in (math.inf, -math.inf):
        return
    if x != 0.0:
        yield 0.0
    if x < 0:
        yield -x
    if x != int(x) and abs(x) < 1e15:
        yield float(int(x))
        yield float(round(x, 1))
    if abs(x) > 1:
        yield x / 2


def _seq_candidates(s):
    n = len(s)
    if n == 0:
        return
    yield s[:0]
    chunk = n // 2
    while chunk >= 1:
        for i in range(0, n, chunk):
            yield s[:i] + s[i + chunk:]
        chunk //= 2


def _candidates(v: Any):
    """Smaller versions of v, simplest first."""
    if isinstance(v, bool):
        if v:
            yield False
        return
    if isinstance(v, int):
        yield from _int_candidates(v)
        return
    if isinstance(v, float):
        yield from _float_candidates(v)
        return
    if isinstance(v, str):
        yield from _seq_candidates(v)
        for i, ch in enumerate(v):
            if ch.isdigit():
                if ch != "0":
                    yield v[:i] + "0" + v[i + 1:]
            elif ch != "a" and (ch.isalpha() or not ch.isprintable() or not ch.isascii()):
                yield v[:i] + "a" + v[i + 1:]
        return
    if isinstance(v, bytes):
        yield from _seq_candidates(v)
        for i, b in enumerate(v):
            if b != 0:
                yield v[:i] + b"\x00" + v[i + 1:]
        return
    if isinstance(v, (list, tuple)):
        if isinstance(v, list):  # tuples usually have a fixed shape, so only their items shrink
            yield from _seq_candidates(v)
        for i, item in enumerate(v):
            for c in _candidates(item):
                yield v[:i] + type(v)([c]) + v[i + 1:] if isinstance(v, tuple) else v[:i] + [c] + v[i + 1:]
        return
    if isinstance(v, dict):
        keys = list(v)
        if keys:
            yield type(v)()
        for k in keys:
            d = dict(v)
            del d[k]
            yield type(v)(d) if type(v) is not dict else d
        for k in keys:
            for c in _candidates(v[k]):
                d = dict(v)
                d[k] = c
                yield d
        return
    if isinstance(v, (set, frozenset)):
        items = list(v)
        for i in range(len(items)):
            yield type(v)(items[:i] + items[i + 1:])
        return


def shrink(
    kw: dict[str, Any],
    still_fails: Callable[[dict[str, Any]], bool],
    budget: int = 3000,
    deadline: float = 20.0,
    only: set[str] | None = None,
) -> tuple[dict[str, Any], int]:
    """Greedy shrink: keep any simpler candidate that still fails the same way. Returns (kw, tries).
    Only arguments in `only` (default: all) are changed."""
    best = kw
    tries = 0
    stop = time.monotonic() + deadline
    improved = True
    while improved and tries < budget and time.monotonic() < stop:
        improved = False
        for name in list(best):
            if name == "self" or (only is not None and name not in only):
                continue
            for cand in _candidates(best[name]):
                if tries >= budget or time.monotonic() >= stop:
                    break
                trial = dict(best)
                trial[name] = cand
                tries += 1
                try:
                    ok = still_fails(copy.deepcopy(trial))
                except Exception:
                    ok = False
                if ok:
                    best = trial
                    improved = True
                    break
    return best, tries


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------


@dataclass
class Found:
    key: tuple
    kw: dict[str, Any]
    outcome: Outcome
    detail: dict | None
    found_by: str
    pickled: bytes | None = None


def _hypothesis_search(
    strats: dict[str, Any],
    body: Callable[[dict[str, Any], bool], tuple | None],
    backend: str,
    max_examples: int,
    time_limit: float,
    known: set,
    report_unsatisfiable: bool = False,
) -> tuple[dict[tuple, dict], str | None]:
    """One Hypothesis run. body(kw, is_final) returns a failure key or None; failures with keys in
    `known` are rejected so the search moves on to new kinds. Returns ({key: kw}, problem)."""
    from hypothesis import HealthCheck, Phase, assume, given, settings
    from hypothesis.control import current_build_context
    from hypothesis.errors import Unsatisfiable

    found: dict[tuple, dict] = {}
    last_seen: dict[tuple, dict] = {}
    classes: dict[tuple, type] = {}
    stop_at = time.monotonic() + time_limit
    counts = {"valid": 0, "seen": 0}
    minimum = MIN_EXAMPLES if backend == "hypothesis" else 1  # symbolic examples are slow

    def bug_class(key: tuple) -> type:
        if key not in classes:
            classes[key] = type(f"Bug{len(classes)}", (Exception,), {})
        return classes[key]

    kwargs = dict(
        max_examples=max_examples,
        deadline=None,
        database=None,
        derandomize=True,
        report_multiple_bugs=True,
        suppress_health_check=list(HealthCheck),
        phases=[Phase.explicit, Phase.generate, Phase.shrink] if backend == "hypothesis" else [Phase.explicit, Phase.generate],
        print_blob=False,
    )
    if backend != "hypothesis":
        kwargs["backend"] = backend

    @settings(**kwargs)
    @given(**strats)
    def test(**kw):
        final = current_build_context().is_final
        counts["seen"] += 1
        if counts["seen"] > minimum and time.monotonic() > stop_at and not final:
            raise _StopSearch()
        snapshot = None
        if final or backend == "hypothesis":  # copying symbolic values would make them concrete
            try:
                snapshot = copy.deepcopy(kw)
            except Exception:
                snapshot = None
        key = body(kw, final)
        if key is None:
            counts["valid"] += 1
            return
        if key == "reject":
            assume(False)
        if key in known:
            assume(False)
        counts["valid"] += 1
        if snapshot is not None:
            last_seen[key] = snapshot
            if final:
                found[key] = snapshot
        raise bug_class(key)()

    problem = None
    try:
        test()
    except _StopSearch:
        pass
    except Unsatisfiable:
        if counts["valid"] == 0 and report_unsatisfiable:
            problem = "the requires conditions rejected (almost) every generated input; loosen them or pass strategies"
    except BaseException as e:  # failures (one or a group), Flaky, backend errors
        if isinstance(e, (KeyboardInterrupt, SystemExit)):
            raise
        if not classes:
            problem = f"{backend} search stopped: {type(e).__name__}: {short_repr(str(e), 300)}"
    for key, kw in last_seen.items():
        found.setdefault(key, kw)
    return found, problem


def hunt(
    target: Target,
    cond: Conditions,
    strategies: dict[str, str] | None = None,
    max_examples: int = 1000,
    symbolic_examples: int = 300,
    time_budget: float = 60.0,
    call_timeout: float = 2.0,
    user_roots: list[str] | None = None,
    symbolic: bool = True,
) -> dict[str, Any]:
    t0 = time.monotonic()
    strats = strategies_for(target, strategies)
    runner = Runner(target, call_timeout, user_roots or [])
    checker = Checker(target, runner, cond)
    stats = {"random": 0, "symbolic": 0}
    found: dict[tuple, Found] = {}
    problems: list[str] = []

    def make_body(phase: str):
        def body(kw: dict[str, Any], final: bool):
            if not checker.admissible(kw):
                return "reject"
            stats[phase] += 1
            key, out, detail = checker.judge(kw)
            return key
        return body

    phases = [("random", "hypothesis", max_examples, 0.55)] if max_examples > 0 else []
    if symbolic and symbolic_examples > 0:
        phases.append(("symbolic", "crosshair", symbolic_examples, 0.35))
    for phase, backend, n, share in phases:
        known = set(found)
        phase_end = t0 + time_budget * (0.55 if phase == "random" else 0.9)
        for _round in range(6 if phase == "random" else 2):
            left = phase_end - time.monotonic()
            if left <= 0.5:
                if _round > 0 or phase != "random":
                    break
                left = 0.5  # the random search always gets its minimum number of examples
            got, problem = _hypothesis_search(strats, make_body(phase), backend, n, left, known,
                                              report_unsatisfiable=bool(cond.requires) and _round == 0)
            if problem:
                problems.append(problem)
            new = {k: v for k, v in got.items() if k not in found}
            for key, kw in new.items():
                k2, out, detail = checker.judge(copy.deepcopy(kw))
                if k2 != key:  # not reproducible as recorded; keep the concrete outcome we see now
                    if k2 is None:
                        problems.append("a failure found during the search did not happen again when replayed")
                        continue
                    key = k2
                if key not in found:
                    found[key] = Found(key, kw, out, detail, phase)
            if not new:
                break
            known = set(found)

    # Shrink each failure to a small input that fails the same way.
    results = []
    shrink_time = max(2.0, min(20.0, (t0 + time_budget) - time.monotonic()))
    free = shrinkable_args(target, strategies)
    for key, f in found.items():
        def still(kw, key=key):
            if not checker.admissible(kw):
                return False
            k, _, _ = checker.judge(kw)
            return k == key
        # Hypothesis already shrank what the random search found, within the input space. Symbolic
        # finds are shrunk here, but only for arguments whose type alone defines the input space.
        if f.found_by == "symbolic" and free:
            small, tries = shrink(f.kw, still, deadline=shrink_time / max(1, len(found)), only=free)
        else:
            small = f.kw
        k, out, detail = checker.judge(copy.deepcopy(small))
        if k != key:
            small, (k, out, detail) = f.kw, checker.judge(copy.deepcopy(f.kw))
        f.kw, f.outcome, f.detail = small, out, detail
        try:
            f.pickled = pickle.dumps(small)
        except Exception:
            f.pickled = None
        results.append(f)
    results.sort(key=lambda f: (f.outcome.kind != "raise", f.outcome.deliberate, str(f.key)))
    return {
        "findings": results,
        "examples_run": stats,
        "problems": problems,
        "seconds": round(time.monotonic() - t0, 2),
        "strategies": {k: short_repr(v, 200) for k, v in strats.items()},
    }


# ---------------------------------------------------------------------------
# Comparing two functions
# ---------------------------------------------------------------------------


def outcome_signature(out: Outcome, compare_messages: bool) -> tuple:
    if out.kind == "raise":
        return ("raise", out.exc_type, out.exc_message if compare_messages else None)
    return (out.kind,)


def same_behaviour(a: Outcome, b: Outcome, a_args: dict, b_args: dict, compare_messages: bool, compare_mutation: bool) -> str | None:
    """None if a and b behave the same, else a short description of the difference."""
    if a.kind != b.kind:
        return "different kind of result"
    if a.kind == "raise":
        if a.exc_type != b.exc_type:
            return "different exception"
        if compare_messages and a.exc_message != b.exc_message:
            return "different exception message"
    elif a.kind == "return":
        if not _same_value(a.value, b.value):
            return "different return value"
    if compare_mutation:
        for name in a_args:
            if name in b_args and not _same_value(a_args[name], b_args[name]):
                return f"argument {name!r} changed differently"
    return None


_IMMUTABLE = (int, float, complex, str, bytes, bool, type(None), frozenset)


def _isolate(v: Any, deep: bool) -> Any:
    """A copy of v that the function under test can mutate without affecting other calls. During the
    symbolic search a deep copy would force CrossHair to pick concrete values, so immutable values
    are passed through and containers are copied one level deep."""
    if deep:
        return copy.deepcopy(v)
    if isinstance(v, _IMMUTABLE):
        return v
    if isinstance(v, tuple):
        return tuple(_isolate(x, False) for x in v)
    if isinstance(v, list):
        return [_isolate(x, False) for x in v]
    if isinstance(v, dict):
        return {k: _isolate(x, False) for k, x in v.items()}
    if isinstance(v, set):
        return set(v)
    return copy.copy(v)


def compare(
    a: Target,
    b: Target,
    strategies: dict[str, str] | None = None,
    requires: list[str] | None = None,
    max_examples: int = 1000,
    symbolic_examples: int = 300,
    time_budget: float = 60.0,
    call_timeout: float = 2.0,
    compare_messages: bool = False,
    compare_mutation: bool = True,
    user_roots: list[str] | None = None,
    symbolic: bool = True,
) -> dict[str, Any]:
    t0 = time.monotonic()
    if len(a.params) != len(b.params):
        raise TargetError(
            f"{a.qualname} takes {len(a.params)} arguments but {b.qualname} takes {len(b.params)}; they can't be compared"
        )
    if (a.owner is None) != (b.owner is None):
        raise TargetError("compare two functions, or two methods; not one of each")
    strats = strategies_for(a, strategies)
    ra = Runner(a, call_timeout, user_roots or [])
    rb = Runner(b, call_timeout, user_roots or [])
    chk = Checker(a, ra, Conditions(requires=requires or []))
    # b is called with a's argument names mapped by position
    mapping = {pa.name: pb.name for pa, pb in zip(a.params, b.params)}
    stats = {"random": 0, "symbolic": 0}

    def run_both(kw: dict[str, Any], deep: bool = True):
        ka = {k: _isolate(v, deep) for k, v in kw.items()}
        kb = {mapping.get(k, k): _isolate(v, deep) for k, v in kw.items()}
        oa = ra.call(ka)
        ob = rb.call(kb)
        kb_back = {k: kb[mapping.get(k, k)] for k in ka}
        return oa, ob, ka, kb_back

    def diff_key(kw: dict[str, Any], deep: bool = True):
        oa, ob, ka, kb = run_both(kw, deep)
        why = same_behaviour(oa, ob, ka, kb, compare_messages, compare_mutation)
        if why is None:
            return None, oa, ob, why
        return ("diff", why, outcome_signature(oa, compare_messages), outcome_signature(ob, compare_messages)), oa, ob, why

    def make_body(phase):
        def body(kw, final):
            if not chk.admissible(kw):
                return "reject"
            stats[phase] += 1
            key, _, _, _ = diff_key(kw, deep=(phase == "random" or final))
            return None if key is None else ("diff",)
        return body

    found_kw = None
    found_by = None
    problems = []
    phases = [("random", "hypothesis", max_examples, 0.55)]
    if symbolic and symbolic_examples > 0:
        phases.append(("symbolic", "crosshair", symbolic_examples, 0.9))
    for phase, backend, n, share in phases:
        left = t0 + time_budget * share - time.monotonic()
        if left <= 0.5:
            if phase != "random":
                continue
            left = 0.5  # the random search always gets its minimum number of examples
        got, problem = _hypothesis_search(strats, make_body(phase), backend, n, left, set(),
                                          report_unsatisfiable=bool(requires))
        if problem:
            problems.append(problem)
        if got:
            kw = next(iter(got.values()))
            if diff_key(copy.deepcopy(kw))[0] is not None:
                found_kw, found_by = kw, phase
                break
            problems.append("a difference found during the search did not happen again when replayed")
    if found_kw is None:
        return {"difference": None, "examples_run": stats, "problems": problems, "seconds": round(time.monotonic() - t0, 2)}
    key0 = diff_key(copy.deepcopy(found_kw))[0]

    def still(kw):
        if not chk.admissible(kw):
            return False
        k = diff_key(kw)[0]
        return k is not None and k[1] == key0[1]

    free = shrinkable_args(a, strategies)
    if found_by == "symbolic" and free:
        small, _ = shrink(found_kw, still, deadline=max(2.0, min(20.0, t0 + time_budget - time.monotonic())), only=free)
    else:
        small = found_kw
    key, oa, ob, why = diff_key(copy.deepcopy(small))
    if key is None:
        small = found_kw
        key, oa, ob, why = diff_key(copy.deepcopy(small))
    try:
        pickled = pickle.dumps(small)
    except Exception:
        pickled = None
    return {
        "difference": {"kw": small, "a": oa, "b": ob, "why": why, "found_by": found_by, "pickled": pickled},
        "examples_run": stats,
        "problems": problems,
        "seconds": round(time.monotonic() - t0, 2),
    }
