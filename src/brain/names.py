"""Readable file names: notes are named after their title ("Idée classement hebdo.md"), not a
timestamp, so Obsidian's graph, tabs, search and file list show real titles. The capture date is
kept in the `created:` property.

- `readable_path`: the name a note gets when it is filed (Inbox → Notes).
- `rename_all`: one-time migration of existing timestamped notes, with every link to them
  rewritten across the vault (what Obsidian does when you rename a file) and the ledgers updated.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from . import frontmatter
from .subjects import safe_filename

TIMESTAMPED = re.compile(r"^(?P<date>\d{4}-\d{2}-\d{2})-(?:\d{6}-|task-)?")
MAX_LEN = 70


def readable_stem(path: Path) -> str:
    title = frontmatter.title_of(path, width=MAX_LEN).rstrip("…").strip()
    stem = safe_filename(title).strip(" .-")
    stem = re.sub(r"\s+", " ", stem)
    return stem or path.stem


def readable_path(path: Path, folder: Path, taken: set[str] | None = None) -> Path:
    """A free path in `folder` named after the note's title ("Title (2).md" on collision)."""
    stem = readable_stem(path)
    taken = taken if taken is not None else set()
    candidate, i = stem, 1
    while (folder / f"{candidate}.md").exists() or candidate.lower() in taken:
        if folder / f"{candidate}.md" == path:
            break
        i += 1
        candidate = f"{stem} ({i})"
    taken.add(candidate.lower())
    return folder / f"{candidate}.md"


def rewrite_links(vault: Path, mapping: dict[str, str]) -> int:
    """[[old]] / [[old|x]] / [[old#x]] → new, in every Markdown file of the vault."""
    if not mapping:
        return 0
    pat = re.compile(r"\[\[(" + "|".join(re.escape(k) for k in sorted(mapping, key=len, reverse=True))
                     + r")(?=[\]|#])")
    changed = 0
    for p in vault.rglob("*.md"):
        if ".git" in p.parts or ".brain" in p.parts:
            continue
        text = p.read_text(encoding="utf-8")
        new = pat.sub(lambda m: "[[" + mapping[m.group(1)], text)
        if new != text:
            p.write_text(new, encoding="utf-8")
            changed += 1
    return changed


def _update_ledgers(vault: Path, mapping: dict[str, str], paths: dict[str, Path]) -> None:
    b = vault / ".brain"
    an = b / "applenotes.json"
    if an.exists():
        d = json.loads(an.read_text())
        for e in d.values():
            if isinstance(e, dict) and e.get("file", "").removesuffix(".md") in mapping:
                e["file"] = mapping[e["file"].removesuffix(".md")] + ".md"
        an.write_text(json.dumps(d, indent=2, ensure_ascii=False))
    nc = b / "notecmds.json"
    if nc.exists():
        d = json.loads(nc.read_text())
        for e in d.values():
            old = Path(e.get("path", "")).stem
            if old in paths:
                e["path"] = str(paths[old])
        nc.write_text(json.dumps(d, indent=2, ensure_ascii=False))


def rename_all(vault: Path) -> dict[str, str]:
    """Rename timestamped notes in Notes/ to their titles. Returns {old stem: new stem}."""
    mapping: dict[str, str] = {}
    paths: dict[str, Path] = {}
    for folder in sorted({p.parent for p in (vault / "Notes").rglob("*.md")}):
        taken: set[str] = set()
        for p in sorted(folder.glob("*.md")):
            m = TIMESTAMPED.match(p.name)
            if not m:
                continue
            meta, _ = frontmatter.read(p)
            if not meta.get("created"):
                frontmatter.set_keys(p, created=m.group("date"))
            dest = readable_path(p, folder, taken)
            if dest == p:
                continue
            p.rename(dest)
            mapping[p.stem], paths[p.stem] = dest.stem, dest
    rewrite_links(vault, mapping)
    _update_ledgers(vault, mapping, paths)
    return mapping
