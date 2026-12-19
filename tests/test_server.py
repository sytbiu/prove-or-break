import json
import os
import subprocess
import sys

import anyio
from mcp import Client

from prove_or_break.server import server

HERE = os.path.dirname(__file__)
MISC = os.path.join(HERE, "samples", "misc.py")


async def _call(name, args):
    async with Client(server) as c:
        return await c.call_tool(name, args)


def call(name, args):
    return anyio.run(_call, name, args)


def test_tools_listed_and_marked_as_running_code():
    async def go():
        async with Client(server) as c:
            return (await c.list_tools()).tools

    tools = anyio.run(go)
    assert {t.name for t in tools} == {"find_bugs", "compare_functions"}
    for t in tools:
        assert t.annotations.read_only_hint is False and t.annotations.destructive_hint is True


def test_find_bugs_through_mcp():
    r = call("find_bugs", {"target": f"{MISC}:kwonly", "time_budget": 4, "symbolic": False})
    assert not r.is_error, r.content
    assert r.structured_content["findings"][0]["what_happened"]["exception"] == "ZeroDivisionError"
    json.dumps(r.structured_content)


def test_compare_through_mcp():
    corpus = os.path.join(HERE, "corpus")
    r = call("compare_functions", {"old": f"{corpus}/buggy.py:dedupe", "new": f"{corpus}/fixed.py:dedupe",
                                   "time_budget": 4, "symbolic": False})
    assert not r.is_error, r.content
    assert r.structured_content["verdict"] == "behaviour differs"


def test_errors_come_back_readable():
    r = call("find_bugs", {"target": f"{MISC}:no_hints", "time_budget": 3})
    assert r.is_error and "no type hint for x" in r.content[0].text


def test_cli_exit_codes():
    ok = subprocess.run([sys.executable, "-m", "prove_or_break", "find", f"{MISC}:noisy", "--budget", "3", "--no-symbolic"],
                        capture_output=True, text=True)
    assert ok.returncode == 0, ok.stderr
    assert "no failures found" in ok.stdout
    bug = subprocess.run([sys.executable, "-m", "prove_or_break", "find", f"{MISC}:kwonly", "--budget", "3", "--no-symbolic", "--json"],
                         capture_output=True, text=True)
    assert bug.returncode == 1, bug.stderr
    assert json.loads(bug.stdout)["findings"]
    err = subprocess.run([sys.executable, "-m", "prove_or_break", "find", f"{MISC}:missing"], capture_output=True, text=True)
    assert err.returncode == 2 and "no attribute" in err.stderr


def test_stdio_stays_clean_while_code_under_test_prints():
    msgs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
         "params": {"name": "find_bugs", "arguments": {"target": f"{MISC}:noisy", "time_budget": 3, "symbolic": False}}},
    ]
    proc = subprocess.Popen([sys.executable, "-m", "prove_or_break"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True)
    got = {}
    try:
        for m in msgs:
            proc.stdin.write(json.dumps(m) + "\n")
            proc.stdin.flush()
            if "id" in m:
                while True:
                    line = proc.stdout.readline()
                    assert line, proc.stderr.read()
                    data = json.loads(line)  # every line on stdout must be JSON-RPC
                    if data.get("id") == m["id"]:
                        got[m["id"]] = data
                        break
    finally:
        proc.stdin.close()
        proc.wait(timeout=30)
    assert "result" in got[2], got[2]
    assert not got[2]["result"].get("isError"), got[2]
    assert "hello" in got[2]["result"]["structuredContent"]["printed_by_your_code"]
