"""Git history for the vault: every automated change is bracketed by commits."""

from __future__ import annotations

import subprocess
from contextlib import contextmanager
from pathlib import Path


def git(vault: Path, *args: str) -> str:
    out = subprocess.run(
        ["git", "-C", str(vault), *args], check=True, capture_output=True, text=True
    )
    return out.stdout


def has_changes(vault: Path) -> bool:
    return bool(git(vault, "status", "--porcelain").strip())


def commit_all(vault: Path, message: str) -> bool:
    if not has_changes(vault):
        return False
    git(vault, "add", "-A")
    git(vault, "commit", "-q", "-m", message)
    return True


@contextmanager
def transaction(vault: Path, label: str):
    """Snapshot human edits first, so any automated change can be reverted alone."""
    commit_all(vault, f"snapshot: human edits before {label}")
    yield
    commit_all(vault, f"auto: {label}")


def push_backup(vault: Path, timeout: int = 60) -> str:
    """Off-site backup: push to `origin` if the vault has one. Never raises (offline is fine)."""
    try:
        if "origin" not in git(vault, "remote").split():
            return "no remote"
        subprocess.run(["git", "-C", str(vault), "push", "-q", "origin", "HEAD"], check=True,
                       capture_output=True, text=True, timeout=timeout)
        return "ok"
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:
        err = getattr(e, "stderr", "") or "timeout"
        return f"failed: {str(err).strip().splitlines()[-1][:120] if str(err).strip() else e}"
