# prove-or-break（找茬器）

[English](README.md) | 简体中文

一个 MCP 服务器（也是命令行工具），它不去猜你的 Python 函数对不对，而是**主动想办法把它弄坏**。

AI 编程助手写出的代码往往看起来没问题，也能通过它自己写的测试，因为那些测试只覆盖了它想到的情况。
prove-or-break 专门去找没人想到的情况：

- **`find_bugs`**：找出能让函数抛异常、卡死，或违反你给出的性质（比如 `0 <= result <= price`）的最小输入。
- **`compare_functions`**：拿重构或“优化”后的函数和原来的版本对比，找出两者行为不一样的输入。

每个问题在报告之前都会在一个全新的进程里重放确认，并附带一段 pytest 回归测试。这段测试 prove-or-break
已经实际跑过：它现在会失败，修好 bug 之后就会通过。

## 例子

下面用的是 [`examples/shop.py`](examples/shop.py)。

**没人试过的输入导致崩溃**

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

**藏在随机测试碰不到的分支里的 bug**

`apply_coupon` 本来要给员工打七折，但一个笔误把它变成了加价 30%。这个 bug 只在优惠码以 `STAFF-`
开头、并且正好 10 个字符时才出现。单靠随机测试试了一千个输入也找不到；符号执行会对分支条件做推理，
把它找了出来：

```
$ prove-or-break find examples/shop.py:apply_coupon --requires "price_cents >= 0" --ensures "0 <= result <= price_cents"
examples/shop.py:apply_coupon: 1 broken condition

1. (price_cents=4, code='STAFF-aaaa') returns 5, which breaks: 0 <= result <= price_cents
   found by symbolic search; replayed in a fresh process: True
```

**改写后的函数其实不一样**

```
$ prove-or-break compare examples/shop.py:format_price examples/shop.py:format_price_fast
examples/shop.py:format_price  vs  examples/shop.py:format_price_fast: behaviour differs

  (cents=-1): old '-$0.01', new '$-0.01'  (different return value)
```

（以上输出有删减。工具本身的输出是英文。）

## 它是怎么找的

1. **根据类型标注生成输入。** 用 [Hypothesis](https://hypothesis.readthedocs.io) 按函数的类型标注生成参数，
   支持列表、字典、元组、dataclass 和构造函数带类型标注的类。所有生成的字符串（包括嵌套在里面的）都会混入
   像数字的字符串，以及一批经常让解析和规范化代码出错的字符串：空串、空白、`"nan"`、NUL、组合重音符、
   `İ`、`ﬁ`、emoji、阿拉伯数字和全角数字、超长字符串。任何参数都可以换成你自己的生成策略。
2. **随机搜索加缩小。** Hypothesis 用大量输入运行函数，并把每个失败缩小到很小的输入。
3. **符号执行。** [CrossHair](https://github.com/pschanely/CrossHair) 用符号值运行函数，借助 SMT 求解器走到
   随机输入几乎碰不到的分支，比如 `code.startswith("STAFF-") and len(code) == 10` 或 `a == 1000`。
4. **一次运行找出多个问题。** 找到一个问题后，搜索会跳过这一类继续找，所以一次可以分别报告崩溃、
   违反性质和卡死。
5. **报告之前先核实。** 符号执行找到的输入会再缩小一次，但只针对“类型本身就决定了合法输入”的参数，
   所以报告的输入不会超出你给的生成策略或 `requires` 条件。每个最终输入都会序列化后在新进程里重放，
   回归测试也会实际运行一遍，确认它现在会失败（对于代码里主动 `raise` 的情况，确认它会通过）。

被测代码总是在单独的工作进程里运行，每次调用有时间限制，整体有内存限制，所以崩溃、死循环、`print`
或 `os._exit` 都不会把服务器拖垮。

## 什么算问题

- 抛出异常，除非你把它列在 `allowed_exceptions` 里。由你自己代码里的 `raise` 语句抛出的异常会标记为
  **主动抛出**（多半是输入校验），并生成一个固定当前行为的测试；如果只想看意外崩溃，传
  `ignore_deliberate_raises`。库内部抛出的异常会指回你代码里调用它的那一行。
- 一次调用超过 `call_timeout`（默认 2 秒）：通常是死循环。
- 违反 `ensures` 条件：一个用参数和 `result` 写的 Python 表达式，可以使用被测模块里定义的名字。

`requires` 条件用来限定输入，例如 `["xs == sorted(xs)", "n > 0"]`。

## 安装

用 [uv](https://docs.astral.sh/uv/)：

```
uvx --from git+https://github.com/sytbiu/prove-or-break prove-or-break --help
```

MCP 客户端配置（Claude Desktop、Claude Code、Cursor 等）：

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

被测代码必须能被工作进程导入。默认情况下，工作进程使用和服务器相同的 Python，并把项目根目录
（或文件所在目录）加入导入路径。如果你的代码依赖项目虚拟环境里的包，就在那个环境里也装上
prove-or-break，然后传 `python: ".venv/bin/python"`。

[`skill/prove-or-break`](skill/prove-or-break/SKILL.md) 里还有一个 skill，告诉 AI 助手什么时候该用这些工具，
以及怎样把找到的问题变成修复。

## 工具

| 工具 | 主要参数 | 返回 |
|---|---|---|
| `find_bugs` | `target`（`path/file.py:func`、`pkg.mod:func` 或 `...:Class.method`）、`requires`、`ensures`、`allowed_exceptions`、`ignore_deliberate_raises`、`strategies`、`time_budget`、`call_timeout`、`symbolic`、`project_root`、`python` | 结论，以及每个问题的输入、发生了什么和在哪里、是怎么找到的、是否重放成功，和一段已验证的回归测试。 |
| `compare_functions` | `old`、`new`、`requires`、`strategies`、`compare_exception_messages`、`compare_argument_mutation`、`time_budget` 等 | 找到的最小差异输入、两边的结果、不同的原因和一段已验证的回归测试；或者“没有发现差异”。 |

`strategies` 把参数名映射到 Hypothesis 表达式，例如 `{"n": "st.integers(0, 100)"}`。以下情况算两个函数行为不同：
返回值不同（按值和类型比较）、抛出的异常类型不同、一个能结束另一个不能，或者（默认开启）对可变参数的修改不同。

## 局限

- “没有发现问题”只是证据，不是证明。搜索受 `time_budget` 限制。
- **只对没有副作用的函数使用。** 它会用生成的输入调用函数成百上千次。会写文件、发请求或改数据库的函数，
  就会拿这些输入去做这些事。
- 函数需要类型标注，或者给每个参数提供生成策略。暂不支持 `*args`、`**kwargs` 和 `async` 函数。
- 符号执行最擅长整数、布尔值、短字符串和小容器；遇到大量字符串处理和大数据结构会很慢，不过随机搜索照样会跑。
- 单次调用的时间限制依赖 `SIGALRM`，Windows 上没有；在 Windows 上，卡死只能靠整体超时发现。卡在 C 扩展里的
  代码要等它回到 Python 才能被打断。

## 测试情况

- 一组 13 个带有真实风格 bug 的小函数（差一位的二分查找、漏了 400 年规则的闰年判断、保留非 ASCII 字母的
  slug、处理不了负数金额的格式化、会死循环的 `gcd`、藏起来的折扣分支等），以及它们修好的版本。每个有 bug
  的版本都必须被抓到，并有重放成功的输入和会失败的回归测试；每个修好的版本都必须零报告；有 bug 和修好的
  版本必须能被 `compare_functions` 区分；等价的改写必须显示没有差异。
- 检查报告的输入始终在声明的生成策略和 `requires` 条件之内。
- 单元测试覆盖：加载目标（文件、带相对导入的包、方法）、单次调用计时器（包括会吞掉中断的代码）、异常定位、
  条件判断、缩小、回归测试生成、工作进程隔离、通过真实客户端调用 MCP 工具、命令行，以及被测代码会打印输出时
  stdio 服务器仍然正常。

在 Python 3.10 到 3.13 上运行。

## 许可证

MIT。本项目在 AI 编程助手的帮助下编写；所有结果都有上面的测试覆盖。
