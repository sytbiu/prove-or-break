"""Command line: run the MCP server, or search from the terminal."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from . import __version__


def _strategies(items: list[str] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in items or []:
        name, sep, expr = item.partition("=")
        if not sep or not name.strip() or not expr.strip():
            raise SystemExit(f"error: --strategy must look like name=EXPR, e.g. n='st.integers(0, 9)' (got {item!r})")
        out[name.strip()] = expr.strip()
    return out


def _print_find(r: dict[str, Any]) -> None:
    s = r["searched"]
    print(f"{r['target']}: {r['verdict']}")
    print(f"  searched {s['random_examples']} random and {s['symbolic_examples']} symbolic inputs in {s['seconds']} s")
    for i, f in enumerate(r["findings"], 1):
        print()
        print(f"{i}. {f['summary']}")
        print(f"   found by {f['found_by']} search; replayed in a fresh process: {f['reproduced_in_fresh_process']}")
        print(f"   regression test ({f['regression_test_checked']}):")
        for line in f["regression_test"].rstrip().splitlines():
            print("     " + line)
    for p in r.get("problems", []):
        print(f"\nnote: {p}")
    if not r["findings"]:
        print("  " + r["note"])


def _print_compare(r: dict[str, Any]) -> None:
    s = r["searched"]
    print(f"{r['old']}  vs  {r['new']}: {r['verdict']}")
    print(f"  searched {s['random_examples']} random and {s['symbolic_examples']} symbolic inputs in {s['seconds']} s")
    d = r.get("difference")
    if d:
        print()
        print(f"  {d['summary']}  ({d['why']})")
        print(f"  found by {d['found_by']} search; replayed in a fresh process: {d['reproduced_in_fresh_process']}")
        print(f"  regression test ({d['regression_test_checked']}):")
        for line in d["regression_test"].rstrip().splitlines():
            print("    " + line)
    else:
        print("  " + r["note"])
    for p in r.get("problems", []):
        print(f"\nnote: {p}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="prove-or-break",
        description="Search for inputs that break a Python function, or that make two versions differ. "
        "With no command, runs the MCP server on stdio.",
    )
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd")

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--project-root", help="directory to import from (default: next to the file)")
        p.add_argument("--requires", action="append", help="precondition expression (repeatable)")
        p.add_argument("--strategy", action="append", metavar="NAME=EXPR", help="Hypothesis strategy for an argument")
        p.add_argument("--budget", type=float, default=60.0, help="seconds to search (default 60)")
        p.add_argument("--call-timeout", type=float, default=2.0, help="seconds before a call counts as hanging")
        p.add_argument("--no-symbolic", action="store_true", help="random testing only, skip CrossHair")
        p.add_argument("--python", help="interpreter to run the code under test (must have prove-or-break installed)")
        p.add_argument("--json", action="store_true", help="print the full JSON result")

    f = sub.add_parser("find", help="search for inputs that break a function")
    f.add_argument("target", help="path/to/file.py:function, package.module:function or ...:Class.method")
    f.add_argument("--ensures", action="append", help="postcondition over the arguments and `result` (repeatable)")
    f.add_argument("--allow", action="append", help="exception name that is part of the contract (repeatable)")
    f.add_argument("--ignore-deliberate", action="store_true", help="exceptions from a raise statement in your code are fine")
    common(f)
    c = sub.add_parser("compare", help="search for an input where two versions of a function differ")
    c.add_argument("old")
    c.add_argument("new")
    c.add_argument("--messages", action="store_true", help="also compare exception messages")
    c.add_argument("--ignore-mutation", action="store_true", help="don't compare how arguments are changed")
    common(c)
    sub.add_parser("serve", help="run the MCP server on stdio (the default)")
    args = ap.parse_args(argv)

    if args.cmd in (None, "serve"):
        from .server import main as serve

        serve()
        return 0

    from . import api

    try:
        if args.cmd == "find":
            r = api.find_bugs(
                args.target, args.project_root, args.requires, args.ensures, args.allow, _strategies(args.strategy),
                args.ignore_deliberate, args.budget, args.call_timeout, not args.no_symbolic, args.python,
            )
            print(json.dumps(r, indent=2, ensure_ascii=False)) if args.json else _print_find(r)
            return 1 if r["findings"] else 0
        r = api.compare_functions(
            args.old, args.new, args.project_root, args.requires, _strategies(args.strategy), args.messages,
            not args.ignore_mutation, args.budget, args.call_timeout, not args.no_symbolic, args.python,
        )
        print(json.dumps(r, indent=2, ensure_ascii=False)) if args.json else _print_compare(r)
        return 1 if r.get("difference") else 0
    except api.UsageError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
