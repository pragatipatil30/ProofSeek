"""Minimal stdio MCP protocol probe for the installed Produck server.

Uses only Python's standard library because the MCP Python SDK is not installed.
This lists MCP tool names only and never calls a provider tool.
"""
from __future__ import annotations

import asyncio
import json
import re
import subprocess
import sys
from pathlib import Path

PLUGIN_ROOT = Path(r"C:\Users\Pragati\.codex\plugins\cache\produck\produck\0.2.0-824.1")
LAUNCHER = PLUGIN_ROOT / "runtime" / "produck-mcp.cmd"
TARGETS = {"TINYFISH_SEARCH_WEB", "EXA_GET_CONTENTS_ACTION"}
TIMEOUT_SECONDS = 120


def redact(value: str) -> str:
    value = re.sub(r"(?i)\bbearer\s+[A-Za-z0-9._~+/-]+=*", "Bearer [REDACTED]", value)
    return re.sub(
        r"(?i)(\b(?:access[_-]?token|refresh[_-]?token|api[_-]?key|password|authorization|secret|token)\b\s*[:=]\s*)[^\s,;}]+",
        r"\1[REDACTED]",
        value,
    )


async def read_message(stdout: asyncio.StreamReader) -> dict:
    while True:
        line = await asyncio.wait_for(stdout.readline(), TIMEOUT_SECONDS)
        if not line:
            raise RuntimeError("server closed stdout before replying")
        try:
            message = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        if isinstance(message, dict):
            return message


async def request(proc: asyncio.subprocess.Process, message: dict, expected_id: int) -> dict:
    assert proc.stdin is not None and proc.stdout is not None
    proc.stdin.write((json.dumps(message, separators=(",", ":")) + "\n").encode("utf-8"))
    await proc.stdin.drain()
    while True:
        response = await read_message(proc.stdout)
        if response.get("id") == expected_id:
            return response


async def main() -> int:
    if not LAUNCHER.is_file():
        print(f"launch_error: launcher not found: {LAUNCHER}")
        return 2
    try:
        git_exec = subprocess.run(["git", "--exec-path"], check=True, capture_output=True, text=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        print("launch_error: could not resolve Git for Windows sh.exe")
        return 2
    git_sh = (Path(git_exec) / ".." / ".." / ".." / "bin" / "sh.exe").resolve()
    if not git_sh.is_file():
        print("launch_error: Git for Windows sh.exe not found")
        return 2

    command = [str(git_sh), str(PLUGIN_ROOT / "runtime" / "produck-local"), "mcp"]
    proc = await asyncio.create_subprocess_exec(
        *command,
        cwd=str(PLUGIN_ROOT),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    result_code = 1
    try:
        initialized = await request(
            proc,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "proofseek-stdio-check", "version": "0.1.0"},
                },
            },
            1,
        )
        if "error" in initialized:
            print("initialize_error:", redact(json.dumps(initialized["error"], ensure_ascii=False)))
            return 1
        proc.stdin.write((json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n").encode("utf-8"))
        await proc.stdin.drain()
        listed = await request(proc, {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}, 2)
        if "error" in listed:
            print("tools_list_error:", redact(json.dumps(listed["error"], ensure_ascii=False)))
            return 1
        tools = listed.get("result", {}).get("tools", [])
        names = sorted(tool.get("name", "") for tool in tools if isinstance(tool, dict))
        print("initialize: success")
        print("tools/list: success")
        print("tool_names:", json.dumps(names, ensure_ascii=False))
        for target in sorted(TARGETS):
            print(f"{target}: {'present' if target in names else 'absent'}")
        result_code = 0
        return 0
    except Exception as exc:
        print("probe_error:", redact(f"{type(exc).__name__}: {exc}"))
        return 1
    finally:
        if proc.stdin is not None:
            proc.stdin.close()
            try:
                await proc.stdin.wait_closed()
            except Exception:
                pass
        try:
            await asyncio.wait_for(proc.wait(), timeout=5)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
        if proc.stderr is not None:
            stderr_bytes = await proc.stderr.read()
            print("server_exit_code:", proc.returncode)
            if stderr_bytes and result_code != 0:
                print("server_exit_code:", proc.returncode)
                print("server_stderr_redacted:", redact(stderr_bytes.decode("utf-8", errors="replace")[-4000:]))


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
