"""Read System/config.toml from the vault, with defaults for anything missing."""

from __future__ import annotations

import copy
import tomllib
from pathlib import Path

DEFAULTS: dict = {
    "filing": {"auto_file": False, "threshold": 0.8},
    "privacy": {"claude_allowed_kinds": ["thought", "voice", "web", "github"]},
    "schedule": {"every_minutes": 15, "claude_batch_after": "18:00", "heavy_jobs_on_ac_only": True},
    "apple_notes": {"enabled": False, "folder": "Second Brain", "import_per_day": 20,
                    "check_every_minutes": 30},
    "models": {"chat": "qwen3:8b", "embed": "embeddinggemma", "agents": "qwen3-brain", "host": "http://localhost:11434"},
}


def load_config(vault: Path) -> dict:
    cfg = copy.deepcopy(DEFAULTS)
    p = vault / "System" / "config.toml"
    if p.exists():
        with p.open("rb") as f:
            user = tomllib.load(f)
        for section, values in user.items():
            if isinstance(values, dict):
                cfg.setdefault(section, {}).update(values)
    return cfg


ENV_FILE = Path.home() / ".config" / "second-brain" / ".env"


def load_env(path: Path | None = None) -> list[str]:
    """Load API keys from ~/.config/second-brain/.env (outside every repo, chmod 600) into the
    environment, without overriding variables already set. Returns the names loaded (never values)."""
    import os

    p = Path(os.environ.get("BRAIN_ENV", "")) if os.environ.get("BRAIN_ENV") else (path or ENV_FILE)
    if not p.exists():
        return []
    loaded = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.removeprefix("export ").strip(), v.strip().strip("'\"")
        if k and k not in os.environ:
            os.environ[k] = v
            loaded.append(k)
    return loaded


def projects_dir() -> Path:
    """Where local clones and new projects live: $BRAIN_PROJECTS_DIR (set it in
    ~/.config/second-brain/.env), default ~/Projects."""
    import os
    load_env()
    return Path(os.environ.get("BRAIN_PROJECTS_DIR") or Path.home() / "Projects").expanduser()
