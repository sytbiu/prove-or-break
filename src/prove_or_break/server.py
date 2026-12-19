"""The MCP server: two tools that try to break Python functions and report what they find."""

from __future__ import annotations

from typing import Any, Optional

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from . import __version__, api

INSTRUCTIONS = """\
Tries to break Python functions instead of guessing whether they work. find_bugs searches for the
smallest inputs that make a function raise, hang, or violate a property you state (ensures, using
`result` and the argument names); compare_functions checks a rewritten function against the old one
and returns an input where they behave differently. Inputs come from type hints, random testing with
shrinking (Hypothesis) and symbolic execution (CrossHair). Every finding is replayed in a fresh
process and comes with a regression test that has itself been run. The tools execute the code under
test with generated inputs, so only point them at functions without side effects (no file, network,
database or process changes). 'No failures found' is evidence, not proof.
"""

RUNS_CODE = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=False)

server = MCPServer(name="prove-or-break", version=__version__, instructions=INSTRUCTIONS)


def _run(fn, **kwargs) -> dict[str, Any]:
    try:
        return fn(**kwargs)
    except api.UsageError as e:
        raise ToolError(str(e)) from e


@server.tool(
    name="find_bugs",
    title="Search for inputs that break a function",
    annotations=RUNS_CODE,
    description=(
        "Search for the smallest inputs that make a Python function raise an unexpected exception, "
        "run past call_timeout, or break a property. 'target' is 'path/to/file.py:function', "
        "'package.module:function' or '...:Class.method'. Arguments are generated from type hints, "
        "or from 'strategies' (Hypothesis expressions such as {\"n\": \"st.integers(0, 100)\"}). "
        "'requires' are Python expressions over the arguments that inputs must satisfy; 'ensures' "
        "are expressions over the arguments and 'result' that must hold after the call, e.g. "
        "[\"result >= 0\", \"sorted(result) == result\"]. 'allowed_exceptions' lists exception names "
        "that are part of the contract. Exceptions raised by a raise statement in the user's code are "
        "flagged as deliberate; set ignore_deliberate_raises to treat them as intended input "
        "validation and report only accidental crashes. Runs the function many times: never use it on code with side effects."
    ),
)
def find_bugs(
    target: str,
    project_root: Optional[str] = None,
    requires: Optional[list[str]] = None,
    ensures: Optional[list[str]] = None,
    allowed_exceptions: Optional[list[str]] = None,
    strategies: Optional[dict[str, str]] = None,
    ignore_deliberate_raises: bool = False,
    time_budget: float = 60.0,
    call_timeout: float = 2.0,
    symbolic: bool = True,
    python: Optional[str] = None,
) -> dict[str, Any]:
    return _run(
        api.find_bugs,
        target=target,
        project_root=project_root,
        requires=requires,
        ensures=ensures,
        allowed_exceptions=allowed_exceptions,
        strategies=strategies,
        ignore_deliberate_raises=ignore_deliberate_raises,
        time_budget=time_budget,
        call_timeout=call_timeout,
        symbolic=symbolic,
        python=python,
    )


@server.tool(
    name="compare_functions",
    title="Check a rewrite against the original",
    annotations=RUNS_CODE,
    description=(
        "Search for an input where two versions of a function behave differently: a different "
        "return value, a different exception, one finishing and the other not, or (by default) a "
        "different change to a mutable argument. Use it after refactoring or optimising: 'old' and "
        "'new' are targets like 'src/pkg/mod.py:parse' and 'src/pkg/mod_new.py:parse' (arguments are "
        "matched by position). Returns the smallest differing input found, both outcomes, and a "
        "regression test. Runs both functions many times: never use it on code with side effects."
    ),
)
def compare_functions(
    old: str,
    new: str,
    project_root: Optional[str] = None,
    requires: Optional[list[str]] = None,
    strategies: Optional[dict[str, str]] = None,
    compare_exception_messages: bool = False,
    compare_argument_mutation: bool = True,
    time_budget: float = 60.0,
    call_timeout: float = 2.0,
    symbolic: bool = True,
    python: Optional[str] = None,
) -> dict[str, Any]:
    return _run(
        api.compare_functions,
        old=old,
        new=new,
        project_root=project_root,
        requires=requires,
        strategies=strategies,
        compare_exception_messages=compare_exception_messages,
        compare_argument_mutation=compare_argument_mutation,
        time_budget=time_budget,
        call_timeout=call_timeout,
        symbolic=symbolic,
        python=python,
    )


def main() -> None:
    server.run()
