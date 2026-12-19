# prove-or-break

English | [简体中文](README.zh-CN.md)

An MCP server (and command-line tool) that **tries to break your Python functions** instead of
guessing whether they work.

AI coding assistants write code that looks right and passes the tests they wrote themselves,
because those tests only cover the cases they thought of. prove-or-break goes looking for the
cases nobody thought of:

- **`find_bugs`** searches for the smallest input that makes a function raise, hang, or break a
  property you state, such as `0 <= result <= price`.
- **`compare_functions`** checks a refactored or "optimised" function against the original and
  returns an input where they behave differently.

Every finding is replayed in a fresh process before it is reported, and comes with a pytest
regression test that prove-or-break has already run, so you know it fails today and will pass once
the bug is fixed.

## Examples

These use [`examples/shop.py`](examples/shop.py).

**A crash on an input nobody tried**

```
$ prove-or-break find examples/shop.py:average_rating --strategy 'stars=st.lists(st.integers(1, 5))'
examples/shop.py:average_rating: 1 unexpected exception

1. (stars=[]) raises ZeroDivisionError: division by zero at examples/shop.py:13
   found by random search; replayed in a fresh process: True
   regression test (fails today, as it should until the bug is fixed):
     from shop import average_rating

     def test_average_rating_found_by_prove_or_break_1():
         stars = []
         average_rating(stars)
```

**A bug behind a condition that random testing never hits**

`apply_coupon` is meant to give staff 30% off, but a typo makes it a 30% *surcharge*. The bug only
shows for codes that start with `STAFF-` and are exactly 10 characters long. Random testing alone
tries a thousand inputs and finds nothing. The symbolic search reasons about the branches and finds
it:

```
$ prove-or-break find examples/shop.py:apply_coupon --requires "price_cents >= 0" --ensures "0 <= result <= price_cents"
examples/shop.py:apply_coupon: 1 broken condition

1. (price_cents=4, code='STAFF-aaaa') returns 5, which breaks: 0 <= result <= price_cents
   found by symbolic search; replayed in a fresh process: True
```

**A rewrite that isn't the same**

```
$ prove-or-break compare examples/shop.py:format_price examples/shop.py:format_price_fast
examples/shop.py:format_price  vs  examples/shop.py:format_price_fast: behaviour differs

  (cents=-1): old '-$0.01', new '$-0.01'  (different return value)
```

(Outputs are shortened.)

## How it finds things

1. **Inputs from type hints.** Arguments are generated from the function's type hints with
   [Hypothesis](https://hypothesis.readthedocs.io), including lists, dicts, tuples, dataclasses
   and classes with typed constructors. Every generated string, at any depth, mixes random text
   with number-like strings and a list of strings that often break parsers and normalisers (empty,
   whitespace, `"nan"`, NUL, combining accents, `İ`, `ﬁ`, emoji, Arabic and full-width digits,
   very long strings). You can give your own strategy for any argument.
2. **Random search with shrinking.** Hypothesis runs the function on many inputs and shrinks each
   failure to a small one.
3. **Symbolic search.** [CrossHair](https://github.com/pschanely/CrossHair) runs the function on
   symbolic values and uses an SMT solver to reach branches that random inputs almost never hit,
   like `code.startswith("STAFF-") and len(code) == 10` or `a == 1000`.
4. **More than one failure per run.** Once a failure is found, the search continues and skips that
   kind, so one run can report a crash, a broken property and a hang separately.
5. **Checked before it is reported.** Symbolic finds are shrunk again, but only for arguments whose
   type alone defines the valid inputs, so a reported input never falls outside the strategy or
   `requires` you gave. Every final input is pickled and replayed in a new process, and the
   regression test is run to confirm it fails (or, for a deliberate `raise`, passes).

The code under test always runs in a separate worker process with a per-call time limit and a
memory limit, so a crash, an infinite loop, a `print`, or `os._exit` cannot take the server down.

## What counts as a failure

- An exception, unless you list it in `allowed_exceptions`. Exceptions raised by a `raise`
  statement in your own code are marked **deliberate** (likely input validation) and get a test
  that pins the current behaviour; pass `ignore_deliberate_raises` to report only accidental
  crashes. An exception raised inside a library points back to the line in your code that called
  it.
- A call that runs longer than `call_timeout` (default 2 s): usually an infinite loop.
- A broken `ensures` condition: a Python expression over the arguments and `result`. Names
  defined in the target's module are available.

`requires` conditions restrict the inputs: `["xs == sorted(xs)", "n > 0"]`.

## Install

With [uv](https://docs.astral.sh/uv/):

```
uvx --from git+https://github.com/sytbiu/prove-or-break prove-or-break --help
```

MCP client configuration (Claude Desktop, Claude Code, Cursor and others):

```json
{
  "mcpServers": {
    "prove-or-break": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/sytbiu/prove-or-break", "prove-or-break"]
    }
  }
}
```

The code under test has to be importable by the worker. By default the worker uses the same
Python as the server and adds the project root (or the file's directory) to the import path. If
your code needs packages from your project's virtual environment, install prove-or-break there and
pass `python: ".venv/bin/python"`.

There is also a skill in [`skill/prove-or-break`](skill/prove-or-break/SKILL.md) that tells an
assistant when to reach for these tools and how to turn findings into fixes.

## Tools

| Tool | Main inputs | Returns |
|---|---|---|
| `find_bugs` | `target` (`path/file.py:func`, `pkg.mod:func`, `...:Class.method`), `requires`, `ensures`, `allowed_exceptions`, `ignore_deliberate_raises`, `strategies`, `time_budget`, `call_timeout`, `symbolic`, `project_root`, `python` | A verdict, and for each failure: the input, what happened and where, how it was found, whether it replayed, and a checked regression test. |
| `compare_functions` | `old`, `new`, `requires`, `strategies`, `compare_exception_messages`, `compare_argument_mutation`, `time_budget`, ... | The smallest differing input found, both outcomes, why they differ, and a checked regression test; or "no difference found". |

`strategies` maps argument names to Hypothesis expressions, e.g. `{"n": "st.integers(0, 100)"}`.
Two functions differ if they return different values (compared by value and type), raise different
exception types, one finishes and the other doesn't, or (by default) they change a mutable argument
differently.

## Limits

- "No failures found" is evidence, not proof. The search is bounded by `time_budget`.
- **Only use it on functions without side effects.** It calls the function hundreds or thousands
  of times with generated inputs. A function that writes files, sends requests or changes a
  database will do so with those inputs.
- Functions need type hints, or a strategy for each argument. `*args`, `**kwargs` and `async`
  functions aren't supported yet.
- The symbolic search is strongest on integers, booleans, short strings and small containers, and
  slow on heavy string processing and big data structures. Random search still runs there.
- The per-call time limit uses `SIGALRM`, which isn't available on Windows; there, a hang is only
  caught by the overall timeout. Code stuck inside a C extension can't be interrupted until it
  returns to Python.

## How it is tested

- A corpus of 13 small functions with realistic bugs (an off-by-one binary search, a leap-year rule
  missing the 400-year case, a slug that keeps non-ASCII letters, a negative-amount formatter, a
  `gcd` that loops forever, a hidden discount branch, ...) and their fixed twins. Every buggy
  version must be caught with a replayed input and a regression test that fails; every fixed
  version must come back with no findings; buggy and fixed versions must be told apart by
  `compare_functions`; and equivalent rewrites must show no difference.
- Reported inputs are checked to stay inside the declared strategies and `requires`.
- Unit tests for loading targets (files, packages with relative imports, methods), the per-call
  timer (including code that swallows the interrupt), exception locations, conditions, shrinking,
  regression-test generation, worker isolation, the MCP tools through a real client, the CLI, and
  a stdio server whose code under test prints.

Run on Python 3.10 to 3.13.

## License

MIT. Written with the help of an AI coding assistant; every result is covered by the tests above.
