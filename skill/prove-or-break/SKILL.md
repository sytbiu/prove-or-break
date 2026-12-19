---
name: prove-or-break
description: Use the prove-or-break MCP tools to hunt for inputs that break a Python function, or that make a rewrite behave differently from the original. Use after writing or changing a pure function, before claiming it is correct, when refactoring or optimising, and when a bug report mentions an input you can't reproduce. 用 prove-or-break 找出让 Python 函数出错的输入，或检查重构前后行为是否一致。
---

# prove-or-break

## When to use it

- You just wrote or changed a function with no side effects (parsing, formatting, maths, data
  transformation, validation). Run `find_bugs` before saying it works.
- You refactored, optimised or ported a function. Keep the old version under another name or in a
  scratch file and run `compare_functions` old against new.
- A test suite passes but you're unsure it covers edge cases.

Never run it on code that touches files, the network, databases, processes, or global state:
it calls the function thousands of times with generated inputs.

## How to call it

1. Make sure the function has type hints, or pass `strategies` for the arguments without them.
   Narrow a strategy only to match the real input space (`st.integers(1, 5)` for star ratings);
   don't narrow it to hide a bug.
2. State what must be true:
   - `requires`: preconditions the caller guarantees, e.g. `"xs == sorted(xs)"`.
   - `ensures`: properties of the result, e.g. `"0 <= result <= price_cents"`,
     `"sorted(result) == result"`, `"parse(format(x)) == x"`. Write them from the spec or the
     docstring, not from what the code currently does.
   - `allowed_exceptions` or `ignore_deliberate_raises` if raising on bad input is the contract.
3. Start with the default `time_budget` (60 s). Use more for functions with many branches.

## Reading the result

- Each finding has the input, what happened, where (`raised_at`, `in_your_code_at`), and whether
  it replayed in a fresh process. Trust findings with `reproduced_in_fresh_process: true`.
- `raised_deliberately: true` means a `raise` in the user's code. Ask yourself whether that input
  should be rejected; if yes, it's not a bug.
- `regression_test_checked` says whether the generated test fails today. Add the test to the
  project's tests, fix the code, and run the tests again.
- "no failures found" / "no difference found" is not a proof. Say so when you report it.

## Reporting to the user

Lead with the input and the consequence ("`average_rating([])` crashes with ZeroDivisionError"),
then the fix you propose, then the regression test. Don't paste the whole JSON.

---

## 中文说明

**什么时候用：** 刚写完或改完一个没有副作用的函数（解析、格式化、计算、数据转换、校验）时，先跑
`find_bugs` 再说它没问题；重构、优化或移植函数时，把旧版本留着，用 `compare_functions` 对比新旧版本。
不要对会读写文件、访问网络、改数据库或改全局状态的代码使用，因为它会用生成的输入调用函数成千上万次。

**怎么调用：** 函数要有类型标注，没有的参数就传 `strategies`；只按真实的输入范围收窄策略，不要为了躲 bug
而收窄。用 `requires` 写调用方保证的前提，用 `ensures` 写结果必须满足的性质（按需求或文档写，而不是按代码
现在的行为写）；如果对坏输入抛异常本来就是约定，就用 `allowed_exceptions` 或 `ignore_deliberate_raises`。

**怎么看结果：** 优先相信 `reproduced_in_fresh_process` 为 true 的问题。`raised_deliberately` 为 true 表示
是代码里主动 `raise` 的，先判断这个输入是否本来就该被拒绝。`regression_test_checked` 说明生成的测试现在是否
会失败：把它加进项目测试，修代码，再跑一遍。“没有发现问题”不等于证明正确，汇报时要说明。

**怎么向用户汇报：** 先说输入和后果（比如“`average_rating([])` 会抛 ZeroDivisionError”），再说建议的修法，
最后附上回归测试，不要直接贴整段 JSON。
