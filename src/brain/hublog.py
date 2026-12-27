"""Subject pages: the "Linked thoughts" block is rebuilt from the notes themselves.

Source of truth = each filed note's `subjects:` frontmatter, so the list is always accurate
(a note moved or re-filed by hand is reflected) and nothing needs parsing back. Only the
`log` auto block is written; the About section and anything else on the page are the user's.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from datetime import date
from pathlib import Path

from . import frontmatter
from .hubs import load_hubs
from .vault import get_auto_block, update_auto_block

LINK = re.compile(r"\[\[([^\]|#]+)")


def _filed_date(meta: dict, path: Path) -> date:
    for key in ("filed", "created"):
        v = str(meta.get(key) or "")[:10]
        try:
            return date.fromisoformat(v)
        except ValueError:
            pass
    return date.fromtimestamp(path.stat().st_mtime)


def collect(vault: Path, include_private: bool = False) -> dict[str, list[tuple[date, Path]]]:
    """hub name -> [(date, note)] for every note whose `subjects` link to it.
    Private notes are left out unless asked (callers that filter and count them, like /build)."""
    out: dict[str, list[tuple[date, Path]]] = defaultdict(list)
    for p in (vault / "Notes").rglob("*.md"):
        meta, _ = frontmatter.read(p)
        if frontmatter.is_private(meta) and not include_private:
            continue  # never named on a subject page (those pages are indexed and readable via MCP)
        subjects = meta.get("subjects") or []
        if isinstance(subjects, str):
            subjects = [subjects]
        for s in subjects:
            m = LINK.search(str(s)) or re.match(r"(.+)", str(s))
            if m:
                out[m.group(1).strip()].append((_filed_date(meta, p), p))
    return out


def render(items: list[tuple[date, Path]], repos: list[str], builds: list[dict] | None = None) -> str:
    lines = []
    if repos:
        lines.append("💻 Code: " + " · ".join(f"[{r.split('/')[-1]}](https://github.com/{r})" for r in repos))
    for b in (builds or [])[:5]:
        where = f"[pull request]({b['pr']})" if b.get("pr") else (b.get("folder") or "")
        lines.append(f"- 🔨 {b['on']} · {b['title']}" + (f" · {where}" if where else ""))
    if lines:
        lines.append("")
    lines.append(f"## Linked thoughts ({len(items)})" if items else "## Linked thoughts")
    if not items:
        lines.append("_None yet._")
    cats = {p: str(frontmatter.read(p)[0].get("category") or "").strip() for _, p in items}
    newest = sorted(items, key=lambda x: (x[0], x[1].stem), reverse=True)
    if any(cats.values()):  # subdivisions: one section each (A-Z), uncategorised last
        order = sorted({c for c in cats.values() if c}, key=str.lower) + ([""] if "" in cats.values() else [])
        for c in order:
            group = [(d, p) for d, p in newest if cats[p] == c]
            lines += ["", f"### {c or 'Other'} ({len(group)})"]
            lines += [f"- {d.isoformat()} · {frontmatter.link(p)}" for d, p in group]
        return "\n".join(lines)
    month = None
    for d, p in newest:
        if (d.year, d.month) != month:
            month = (d.year, d.month)
            lines += ["", f"### {d:%B %Y}"]
        lines.append(f"- {d.day:02d} · {frontmatter.link(p)}")
    return "\n".join(lines)


def refresh(vault: Path) -> int:
    """Rebuild every hub's log block; returns how many pages changed."""
    by_hub = collect(vault)
    hubs = load_hubs(vault, include_archived=True)
    children: dict[str, list] = defaultdict(list)
    for h in hubs:
        if h.parent:
            children[h.parent].append(h)
    builds_file = vault / ".brain" / "builds.json"
    builds = json.loads(builds_file.read_text()) if builds_file.exists() else {}
    changed = 0
    for h in hubs:
        meta, _ = frontmatter.read(h.path)
        repos = [str(r) for r in (meta.get("repos") or [])]
        block = render(by_hub.get(h.name, []), repos, builds.get(h.name))
        head = []
        if h.parent:
            head.append(f"↑ Part of [[{h.parent}]]" + (f" › {h.group}" if h.group else ""))
        kids = children.get(h.name, [])
        if kids:
            counts = {k.name: len(by_hub.get(k.name, [])) for k in kids}
            head.append(f"## Sub-subjects ({len(kids)})")
            groups: dict[str, list] = defaultdict(list)
            for k in kids:
                groups[k.group].append(k)
            for g in sorted(groups, key=lambda x: (x == "", x.lower())):
                if g or len(groups) > 1:
                    head.append(f"\n### {g or 'Other'}")
                head += [f"- [[{k.name}]] ({counts[k.name]})" for k in sorted(groups[g], key=lambda k: k.name.lower())]
        if h.group_only and not by_hub.get(h.name):
            block = ""  # containers hold sub-subjects, not notes
        block = "\n\n".join(x for x in ["\n".join(head), block] if x)
        if get_auto_block(h.path.read_text(encoding="utf-8"), "log") == block:
            continue
        if update_auto_block(h.path, "log", block):
            changed += 1
    return changed
