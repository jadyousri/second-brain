"""macOS scheduling with launchd, plus installing the Claude Code skills.

Why the job runs an *installed* copy (`uv tool install .`) and not this repo:
macOS protects ~/Documents, and a background job reading code there would hit
privacy prompts. The installed copy lives in ~/.local and needs no permission.
"""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
from importlib import resources
from pathlib import Path

LABEL = "io.github.jadyousri.second-brain.run"
INTERVAL_SECONDS = 15 * 60


def plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def _domain() -> str:
    return f"gui/{os.getuid()}"


def interval_seconds(vault: Path) -> int:
    from .config import load_config

    minutes = float(load_config(vault)["schedule"].get("every_minutes", 15))
    return int(max(2, minutes) * 60)


def build_plist(brain_bin: str, vault: Path) -> dict:
    logs = vault / ".brain" / "logs"
    return {
        "Label": LABEL,
        "ProgramArguments": [brain_bin, "run"],
        "StartInterval": interval_seconds(vault),
        "RunAtLoad": True,  # catch up as soon as the Mac logs in / wakes the agent
        "ProcessType": "Background",
        "LowPriorityIO": True,
        "StandardOutPath": str(logs / "launchd.out.log"),
        "StandardErrorPath": str(logs / "launchd.err.log"),
        "EnvironmentVariables": {
            "BRAIN_VAULT": str(vault),
            "PATH": f"{Path.home()}/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin",
        },
    }


def is_loaded() -> bool:
    r = subprocess.run(
        ["launchctl", "print", f"{_domain()}/{LABEL}"], capture_output=True, text=True
    )
    return r.returncode == 0


def load() -> None:
    if not is_loaded():
        subprocess.run(["launchctl", "bootstrap", _domain(), str(plist_path())], check=True)


def unload() -> None:
    if is_loaded():
        subprocess.run(["launchctl", "bootout", f"{_domain()}/{LABEL}"], check=True)


def install_schedule(vault: Path) -> Path:
    brain_bin = shutil.which("brain") or str(Path.home() / ".local/bin/brain")
    (vault / ".brain" / "logs").mkdir(parents=True, exist_ok=True)
    p = plist_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    unload()
    with p.open("wb") as f:
        plistlib.dump(build_plist(brain_bin, vault), f)
    load()
    return p


def install_skills() -> list[Path]:
    """Copy bundled skills to ~/.claude/skills (only our own skill folders)."""
    dest_root = Path.home() / ".claude" / "skills"
    installed: list[Path] = []
    src_root = resources.files("brain") / "assets" / "skills"
    for skill in src_root.iterdir():
        if not skill.is_dir():
            continue
        dest = dest_root / skill.name
        dest.mkdir(parents=True, exist_ok=True)
        for f in skill.iterdir():
            if f.is_file():
                (dest / f.name).write_text(f.read_text(encoding="utf-8"), encoding="utf-8")
        installed.append(dest)
    return installed
