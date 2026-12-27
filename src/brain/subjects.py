"""Subject hubs: one note per project / business / area / course / topic.

A hub has frontmatter the router reads (description, aliases, keywords), a
human section (never touched) and an auto `log` block where filed thoughts are
linked. Archived hubs live in Archive/Subjects/ and are not routing targets.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from .vault import auto_block, write_new

TYPES = {
    "project": "Projects",
    "business": "Business",
    "area": "Areas",
    "course": "Courses",
    "topic": "Topics",
}
STATUSES = {"active", "idea", "past", "archived"}


@dataclass
class Subject:
    name: str
    type: str
    description: str
    status: str = "active"
    aliases: list[str] = field(default_factory=list)
    keywords: list[str] = field(default_factory=list)
    parent: str | None = None  # name of a parent hub, e.g. the school for a course
    group: str | None = None  # subdivision inside the parent, e.g. "Current studies"
    about: str = ""  # optional starting text for the human section


def _yaml_list(items: list[str]) -> str:
    return "[" + ", ".join(_yaml_str(i) for i in items) + "]"


def _yaml_str(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def safe_filename(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|#^\[\]]', "-", name).strip()


# Where NEW subjects of a type go when the parent exists (owner's layout, 2026-12-25).
DEFAULT_HOME = {
    "course": ("School", "Current studies"),
    "business": ("Entrepreneurship", "Ventures"),
}


def hub_path(vault: Path, s: Subject) -> Path:
    base = vault / "Archive" / "Subjects" if s.status == "archived" else vault / "Subjects"
    if s.parent and s.status != "archived":
        parent = find_hub(vault, s.parent)
        if parent and parent.is_relative_to(vault / "Subjects"):
            folder = parent.parent / s.group if s.group else parent.parent
            return folder / f"{safe_filename(s.name)}.md"
    return base / TYPES[s.type] / f"{safe_filename(s.name)}.md"


def find_hub(vault: Path, name: str) -> Path | None:
    fname = f"{safe_filename(name)}.md"
    for root in (vault / "Subjects", vault / "Archive" / "Subjects"):
        for p in root.rglob(fname) if root.exists() else []:
            return p
    return None


def render(s: Subject, today: date) -> str:
    lines = [
        "---",
        f"type: {s.type}",
        f"status: {s.status}",
        f"description: {_yaml_str(s.description)}",
        f"aliases: {_yaml_list(s.aliases)}",
        f"keywords: {_yaml_list(s.keywords)}",
    ]
    if s.parent:
        lines.append(f'parent: "[[{s.parent}]]"')
    if s.group:
        lines.append(f"group: {_yaml_str(s.group)}")
    lines += [f"created: {today.isoformat()}", "---", "", f"# {s.name}", ""]
    if s.parent:
        lines += [f"Part of [[{s.parent}]].", ""]
    lines += ["## About", "", s.about.strip(), "", ""]
    lines.append(auto_block("log", "## Linked thoughts\n_None yet._"))
    return "\n".join(lines) + "\n"


def create_subject(vault: Path, s: Subject, today: date | None = None) -> tuple[Path, bool]:
    """Create a hub. Returns (path, created). Never touches an existing hub."""
    if s.type not in TYPES:
        raise ValueError(f"unknown type {s.type!r}; expected one of {sorted(TYPES)}")
    if s.status not in STATUSES:
        raise ValueError(f"unknown status {s.status!r}; expected one of {sorted(STATUSES)}")
    existing = find_hub(vault, s.name)
    if existing:
        return existing, False
    if not s.parent and s.type in DEFAULT_HOME and find_hub(vault, DEFAULT_HOME[s.type][0]):
        s.parent, s.group = DEFAULT_HOME[s.type]
    return write_new(hub_path(vault, s), render(s, today or date.today())), True
