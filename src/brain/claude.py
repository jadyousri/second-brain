"""Calling Claude headlessly through the `claude` CLI (uses the Pro subscription).

Calls are stripped to the minimum: no tools, no skills, no MCP servers, no user
settings, an empty working directory. A bare call costs ~1k tokens of context
instead of ~100k with everything loaded, which matters on a Pro quota.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path


class ClaudeError(RuntimeError):
    pass


def claude_bin() -> str | None:
    return shutil.which("claude") or (
        str(Path.home() / ".local/bin/claude") if (Path.home() / ".local/bin/claude").exists() else None
    )


def claude_json(system: str, prompt: str, schema: dict, model: str = "sonnet",
                timeout: float = 600) -> dict:
    exe = claude_bin()
    if not exe:
        raise ClaudeError("claude CLI not found")
    cmd = [
        exe, "-p", "--output-format", "json", "--no-session-persistence",
        "--tools", "", "--strict-mcp-config", "--disable-slash-commands",
        "--setting-sources", "", "--model", model,
        "--system-prompt", system, "--json-schema", json.dumps(schema),
    ]
    with tempfile.TemporaryDirectory() as empty:
        try:
            r = subprocess.run(cmd, input=prompt, capture_output=True, text=True,
                               timeout=timeout, cwd=empty)
        except subprocess.TimeoutExpired as e:
            raise ClaudeError("claude timed out") from e
    try:
        out = json.loads(r.stdout)
    except json.JSONDecodeError as e:
        raise ClaudeError(f"unexpected claude output: {(r.stderr or r.stdout)[:300]}") from e
    if out.get("is_error") or "structured_output" not in out:
        raise ClaudeError(str(out.get("result") or out.get("subtype") or "claude error")[:300])
    return out["structured_output"]


def claude_code(task: str, cwd: Path, model: str = "sonnet", timeout: float = 1800) -> str:
    """Run Claude Code as a coding agent inside `cwd` (files can be edited there only)."""
    exe = claude_bin()
    if not exe:
        raise ClaudeError("claude CLI not found")
    cmd = [exe, "-p", "--output-format", "json", "--model", model,
           "--permission-mode", "acceptEdits", "--tools", "Read,Edit,Write,Glob,Grep,Bash",
           "--strict-mcp-config", "--setting-sources", ""]
    r = subprocess.run(cmd, input=task, capture_output=True, text=True, timeout=timeout, cwd=cwd)
    try:
        out = json.loads(r.stdout)
    except json.JSONDecodeError as e:
        raise ClaudeError((r.stderr or r.stdout)[:300]) from e
    if out.get("is_error"):
        raise ClaudeError(str(out.get("result"))[:300])
    return str(out.get("result", ""))
