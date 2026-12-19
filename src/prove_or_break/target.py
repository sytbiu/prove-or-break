"""Finding the function to test and building Hypothesis strategies for its arguments."""

from __future__ import annotations

import importlib
import importlib.util
import inspect
import os
import sys
import typing
from dataclasses import dataclass
from types import ModuleType
from typing import Any, Callable


class TargetError(Exception):
    """The function could not be found or its arguments can't be generated. Message is for the user."""


@dataclass
class Target:
    spec: str
    module: ModuleType
    func: Callable[..., Any]
    qualname: str
    owner: type | None  # class for instance methods, else None
    params: list[inspect.Parameter]
    source_file: str | None


def _add_path(p: str) -> None:
    p = os.path.abspath(p)
    if p not in sys.path:
        sys.path.insert(0, p)


def _load_module(where: str, project_root: str | None) -> ModuleType:
    if project_root:
        _add_path(project_root)
    if where.endswith(".py") or os.sep in where or "/" in where:
        path = os.path.abspath(where if not project_root or os.path.isabs(where) else os.path.join(project_root, where))
        if not os.path.isfile(path):
            raise TargetError(f"no such file: {where}")
        # Import it under a package-qualified name when it lives inside the project root, so that
        # relative imports and "from pkg import x" inside it keep working.
        root = os.path.abspath(project_root) if project_root else None
        name = None
        if root and path.startswith(root + os.sep):
            rel = os.path.relpath(path, root)[:-3]
            parts = rel.split(os.sep)
            if parts[-1] == "__init__":
                parts = parts[:-1]
            if parts and all(p.isidentifier() for p in parts):
                name = ".".join(parts)
        if name is None:
            _add_path(os.path.dirname(path))
            name = os.path.splitext(os.path.basename(path))[0]
            if not name.isidentifier():
                name = "_pob_target_module"
        if name in sys.modules and getattr(sys.modules[name], "__file__", None) and os.path.abspath(
            sys.modules[name].__file__
        ) == path:
            return sys.modules[name]
        try:
            return importlib.import_module(name)
        except ModuleNotFoundError as e:
            if e.name and name.startswith(e.name):
                spec = importlib.util.spec_from_file_location(name, path)
                assert spec and spec.loader
                mod = importlib.util.module_from_spec(spec)
                sys.modules[name] = mod
                spec.loader.exec_module(mod)
                return mod
            raise TargetError(f"importing {where} failed: missing module {e.name!r}") from e
    try:
        return importlib.import_module(where)
    except ModuleNotFoundError as e:
        raise TargetError(f"cannot import {where!r}: missing module {e.name!r}") from e


def load_target(spec: str, project_root: str | None = None) -> Target:
    """spec is 'path/to/file.py:func', 'package.module:func', or with 'Class.method' after the colon."""
    if ":" not in spec:
        raise TargetError("target must look like 'path/to/file.py:function' or 'package.module:function'")
    where, _, name = spec.rpartition(":")
    if not where or not name:
        raise TargetError("target must look like 'path/to/file.py:function' or 'package.module:function'")
    try:
        mod = _load_module(where, project_root)
    except TargetError:
        raise
    except SyntaxError as e:
        raise TargetError(f"{where} has a syntax error: {e}") from e
    except Exception as e:  # the module itself failed while importing
        raise TargetError(f"importing {where} raised {type(e).__name__}: {e}") from e
    obj: Any = mod
    owner = None
    parts = name.split(".")
    for i, part in enumerate(parts):
        if not hasattr(obj, part):
            raise TargetError(f"{where} has no attribute {'.'.join(parts[: i + 1])!r}")
        parent = obj
        obj = getattr(obj, part)
        if i == len(parts) - 1 and inspect.isclass(parent):
            raw = inspect.getattr_static(parent, part)
            if isinstance(raw, staticmethod) or isinstance(raw, classmethod):
                owner = None
            else:
                owner = parent
                obj = raw
    if inspect.isclass(obj):
        raise TargetError(f"{name} is a class; name one of its methods, e.g. {name}.method")
    if not callable(obj):
        raise TargetError(f"{name} is not a function")
    if inspect.iscoroutinefunction(obj) or inspect.isasyncgenfunction(obj):
        raise TargetError(f"{name} is async; async functions are not supported yet")
    try:
        sig = inspect.signature(obj)
    except (TypeError, ValueError) as e:
        raise TargetError(f"cannot read the signature of {name}: {e}") from e
    params = list(sig.parameters.values())
    if owner is not None:
        params = params[1:]  # self
    for p in params:
        if p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD):
            raise TargetError(f"{name} takes *{p.name}; functions with *args or **kwargs are not supported yet")
    try:
        src = inspect.getsourcefile(obj)
    except TypeError:
        src = None
    return Target(spec, mod, obj, name, owner, params, os.path.abspath(src) if src else None)


def _hints(t: Target) -> dict[str, Any]:
    try:
        return typing.get_type_hints(t.func, globalns=vars(t.module), include_extras=False)
    except Exception:
        return {p.name: p.annotation for p in t.params if p.annotation is not inspect.Parameter.empty}


EDGE_STRINGS = [
    "", " ", "0", "1", "-1", "+1", "00", "1.5", "-0", "1e3", "nan", "inf", "None", "null", "true",
    "\n", "\t", " 1 ", "a b", "\x00", "é", "e\u0301", "\u0301", "ß", "İ", "ﬁ", "😀", "٣", "１２",
    "a" * 1000, "'", '"', "\\", "<script>", "%s", "{}", "../",
]


def _install_edge_cases() -> None:
    """Make every generated str (also inside lists, dicts, dataclasses...) mix plain random text with
    number-like strings and a dictionary of strings that often break parsers and normalisers."""
    from hypothesis import strategies as st

    st.register_type_strategy(
        str,
        st.one_of(
            st.text(),
            st.from_regex(r"\A\s?[-+]?\d{1,7}(\.\d{1,3})?\s?\Z"),
            st.sampled_from(EDGE_STRINGS),
        ),
    )


def strategies_for(t: Target, overrides: dict[str, str] | None = None) -> dict[str, Any]:
    """Hypothesis strategies for each argument: from user-given expressions, else from type hints."""
    from hypothesis import strategies as st

    _install_edge_cases()

    overrides = overrides or {}
    names = {p.name for p in t.params}
    unknown = set(overrides) - names - ({"self"} if t.owner else set())
    if unknown:
        raise TargetError(f"strategies given for unknown arguments: {', '.join(sorted(unknown))}")
    hints = _hints(t)
    env = {"st": st, **vars(t.module)}
    out: dict[str, Any] = {}

    def from_expr(n: str, expr: str) -> Any:
        try:
            s = eval(expr, env)  # noqa: S307 - the caller's own strategy expression, run locally
        except Exception as e:
            raise TargetError(f"strategy for {n!r} ({expr}) failed: {type(e).__name__}: {e}") from e
        if not isinstance(s, st.SearchStrategy):
            raise TargetError(f"strategy for {n!r} must be a Hypothesis strategy, e.g. st.integers(); got {s!r}")
        return s

    if t.owner is not None:
        out["self"] = from_expr("self", overrides["self"]) if "self" in overrides else st.builds(t.owner)
    missing = []
    for p in t.params:
        if p.name in overrides:
            out[p.name] = from_expr(p.name, overrides[p.name])
        elif p.name in hints and hints[p.name] is not typing.Any:
            out[p.name] = st.from_type(hints[p.name])
        elif p.default is not inspect.Parameter.empty:
            out[p.name] = st.just(p.default)
        else:
            missing.append(p.name)
    if missing:
        raise TargetError(
            "no type hint for " + ", ".join(missing) + "; add type hints or pass strategies, e.g. "
            + "{" + ", ".join(f'"{m}": "st.integers()"' for m in missing) + "}"
        )
    return out


_FREE_SCALARS = (int, float, str, bytes, bool, type(None))


def _is_free(hint: Any) -> bool:
    """True if every value of the Python type is a valid input, so shrinking within the type can't
    leave the input space (unlike Literal, Annotated, NewType or user strategies)."""
    if hint in _FREE_SCALARS:
        return True
    origin = typing.get_origin(hint)
    args = typing.get_args(hint)
    if origin in (list, set, frozenset, tuple, dict):
        if not args:
            return False
        if origin is tuple and len(args) == 2 and args[1] is Ellipsis:
            return _is_free(args[0])
        return all(_is_free(a) for a in args)
    if origin is typing.Union or (hasattr(__import__("types"), "UnionType") and isinstance(hint, __import__("types").UnionType)):
        return all(_is_free(a) for a in args)
    return False


def shrinkable_args(t: Target, overrides: dict[str, str] | None = None) -> set[str]:
    """Arguments that the generic shrinker may change: plain types, no user strategy."""
    overrides = overrides or {}
    hints = _hints(t)
    return {p.name for p in t.params if p.name not in overrides and p.name in hints and _is_free(hints[p.name])}
