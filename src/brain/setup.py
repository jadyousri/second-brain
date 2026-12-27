"""Create the vault (idempotent: never touches files that already exist)."""

from __future__ import annotations

from pathlib import Path

from . import gitops
from .vault import FOLDERS, auto_block

CONFIG = """\
# Second Brain configuration (edit freely; read by the `brain` CLI)

[filing]
auto_file = false          # false: propose in the daily note; true: file above threshold
threshold = 0.8

[privacy]
# Kinds of items background jobs may send to Claude. Notes with `private: strict` never are.
claude_allowed_kinds = ["thought", "voice", "web", "github"]
# mail, message, calendar stay local unless added above.
# Words that mark work content (your employer, its group): such items are never imported.
work_terms = []

[apple_notes]
enabled = false            # `brain applenotes setup` turns it on
folder = "Second Brain"    # Apple Notes folder whose notes flow into Inbox/
import_per_day = 20        # old notes ticked in System/Apple Notes import.md
check_every_minutes = 30   # when Notes isn't already open (avoids launching it constantly)

[schedule]
every_minutes = 5             # background run interval (then: brain install)
claude_batch_after = "18:00"
heavy_jobs_on_ac_only = true
"""

GITIGNORE = """\
.DS_Store
.trash/
.obsidian/workspace*.json
.brain/logs/
.brain/state.json
.brain/metrics.jsonl
.brain/apple-backups/
.brain/lock
.brain/index.sqlite*
# Machine-generated, rebuilt every run: kept out of history to avoid noise commits.
System/Status.md
"""

STATUS = "# System status\n\n" + auto_block("status", "_No run yet._") + "\n"


def init_vault(vault: Path) -> list[str]:
    created: list[str] = []
    for folder in FOLDERS:
        p = vault / folder
        if not p.exists():
            p.mkdir(parents=True)
            created.append(folder + "/")
        keep = p / ".gitkeep"
        if not keep.exists() and not folder.startswith(".brain"):
            keep.touch()
    for rel, text in {
        "System/config.toml": CONFIG,
        "System/Status.md": STATUS,
        ".gitignore": GITIGNORE,
    }.items():
        p = vault / rel
        if not p.exists():
            p.write_text(text, encoding="utf-8")
            created.append(rel)
    if not (vault / ".git").exists():
        gitops.git(vault, "init", "-q", "-b", "main")
        # Local identity for automated commits (no personal email in history).
        gitops.git(vault, "config", "user.name", "second-brain")
        gitops.git(vault, "config", "user.email", "second-brain@localhost")
        created.append(".git")
    from .agents import ensure_default_agents
    created += [str(p.relative_to(vault)) for p in ensure_default_agents(vault)]
    gitops.commit_all(vault, "init: vault skeleton")
    return created
