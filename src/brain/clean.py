"""`brain clean` (first version of /clean): re-sort every note into the current subject tree and
archive the ones not worth keeping.

- Exact duplicates are found by script (same text) and the later copies archived.
- Claude reviews the rest in batches (notes allowed by config only; never `private: strict`):
  keep → subject(s) + category in today's tree; archive → only empty/test/gibberish/no lasting value.
  When unsure, keep.
- Applied in one git commit; "archive" = move to Archive/ (restorable). A report note lists every
  change with its reason: System/Clean reports/<date>.md.
"""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from . import filing, frontmatter, gitops
from .config import load_config
from .hubs import load_hubs
from .subjects import find_hub

log = logging.getLogger("brain")
BATCH = 25
_MARKER = re.compile(r"<!-- auto:(start|end)[^>]*-->")

SYSTEM = """You tidy the user's personal second brain (notes in French and English).
For EACH note decide:
- action "keep" or "archive". Archive ONLY if the note has no lasting value: empty, a test ("ok",
  "test"), random characters, an accidental fragment, or a dated one-off that is clearly over and
  useless now. Ideas, quotes, plans, course notes, links, numbers or codes that might matter: KEEP.
  When unsure: keep.
- subjects: 1 subject (2 only if the note is equally about both), chosen ONLY from the list.
  Specific beats generic (a course beats its school programme, a venture beats "Entrepreneurship").
- category: the sub-theme inside the subject, 1-3 words, reusing the categories shown when they fit
  ("Movies" in Culture, "Marketing" in Entrepreneurship); "" if none.
- reason: max 12 words, in the note's language.
Return one item per note with the same id."""


def _schema(names: list[str]) -> dict:
    return {"type": "object", "properties": {"items": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "id": {"type": "string"},
            "action": {"type": "string", "enum": ["keep", "archive"]},
            "subjects": {"type": "array", "items": {"type": "string", "enum": names}},
            "category": {"type": "string"},
            "reason": {"type": "string"},
        },
        "required": ["id", "action", "subjects", "category", "reason"]}}},
        "required": ["items"]}


@dataclass
class Change:
    path: Path
    action: str  # keep | archive | duplicate | skipped
    before: list[str] = field(default_factory=list)
    after: list[str] = field(default_factory=list)
    category: str = ""
    reason: str = ""
    dest: Path | None = None


def _subjects(meta: dict) -> list[str]:
    out = []
    for s in meta.get("subjects") or []:
        m = re.search(r"\[\[([^\]|#]+)", str(s))
        out.append(m.group(1).strip() if m else str(s).strip())
    return out


def _text(path: Path) -> str:
    _, body = frontmatter.read(path)
    return _MARKER.sub("", body).strip()


def tree(vault: Path) -> str:
    """The subject list as Claude sees it: parent › group, description, known categories."""
    cats: dict[str, set[str]] = {}
    for p in (vault / "Notes").rglob("*.md"):
        meta, _ = frontmatter.read(p)
        c = str(meta.get("category") or "").strip()
        for s in _subjects(meta):
            if c:
                cats.setdefault(s, set()).add(c)
    lines = []
    for h in sorted(load_hubs(vault, routable_only=True), key=lambda h: (h.parent, h.group, h.name)):
        where = f"{h.parent} › {h.group} › " if h.parent and h.group else (f"{h.parent} › " if h.parent else "")
        known = f" [categories: {', '.join(sorted(cats[h.name]))}]" if cats.get(h.name) else ""
        lines.append(f'- "{h.name}" ({where}{h.type}): {h.description}{known}')
    return "\n".join(lines)


def candidates(vault: Path) -> list[Path]:
    return sorted((vault / "Inbox").glob("*.md")) + sorted((vault / "Notes").rglob("*.md"))


def find_duplicates(paths: list[Path]) -> dict[Path, Path]:
    """later copy -> first copy, for notes with the same normalised text (non-trivial length)."""
    seen: dict[str, Path] = {}
    dups = {}
    for p in sorted(paths, key=lambda p: (p.stat().st_mtime, p.name)):
        norm = re.sub(r"\W+", " ", _text(p).lower()).strip()
        if len(norm) < 20:
            continue
        h = hashlib.sha1(norm.encode()).hexdigest()
        if h in seen:
            dups[p] = seen[h]
        else:
            seen[h] = p
    return dups


def review(vault: Path, paths: list[Path], call=None) -> dict[Path, dict]:
    """Claude's verdict per note (allowed kinds, not private)."""
    from .claude import claude_json

    call = call or claude_json
    cfg = load_config(vault)
    allowed = cfg["privacy"]["claude_allowed_kinds"]
    names = [h.name for h in load_hubs(vault, routable_only=True)]
    subject_tree = tree(vault)
    ok = []
    for p in paths:
        meta, _ = frontmatter.read(p)
        if str(meta.get("private", "")).lower() != "strict" and str(meta.get("kind", "thought")) in allowed:
            ok.append(p)
    ids = {f"n{i}": p for i, p in enumerate(ok)}
    out: dict[Path, dict] = {}
    items = list(ids.items())
    for start in range(0, len(items), BATCH):
        chunk = items[start:start + BATCH]
        notes = []
        for nid, p in chunk:
            meta, _ = frontmatter.read(p)
            now = ", ".join(_subjects(meta)) or "none"
            notes.append(f'<note id="{nid}" current="{now}">\n{_text(p)[:1200]}\n</note>')
        prompt = f"Subjects:\n{subject_tree}\n\nNotes:\n" + "\n\n".join(notes)
        res = call(SYSTEM, prompt, _schema(names))
        for item in res.get("items", []):
            p = ids.get(item.get("id"))
            if p is not None:
                item["subjects"] = [s for s in dict.fromkeys(item.get("subjects") or []) if s in names][:2]
                out[p] = item
        log.info("clean: reviewed %d/%d", min(start + BATCH, len(items)), len(items))
    return out


def _archive(vault: Path, p: Path) -> Path:
    rel = p.relative_to(vault)
    dest = vault / "Archive" / rel
    i = 1
    while dest.exists():
        i += 1
        dest = dest.with_name(f"{p.stem}-{i}.md")
    dest.parent.mkdir(parents=True, exist_ok=True)
    p.rename(dest)
    return dest


def apply(vault: Path, verdicts: dict[Path, dict], dups: dict[Path, Path], today: date) -> list[Change]:
    changes: list[Change] = []
    queue = filing.load_queue(vault)
    for p, first in dups.items():
        if not p.exists():
            continue
        meta, _ = frontmatter.read(p)
        if str(meta.get("keep", "")).lower() == "true":
            continue
        dest = _archive(vault, p)
        queue.pop(p.stem, None)
        changes.append(Change(p, "duplicate", _subjects(meta), reason=f"same text as [[{first.stem}]]", dest=dest))
    for p, v in verdicts.items():
        if not p.exists():
            continue
        meta, _ = frontmatter.read(p)
        before = _subjects(meta)
        keep_flag = str(meta.get("keep", "")).lower() == "true"
        if v["action"] == "archive" and not keep_flag:
            dest = _archive(vault, p)
            queue.pop(p.stem, None)
            changes.append(Change(p, "archive", before, reason=v.get("reason", ""), dest=dest))
            continue
        after, cat = v.get("subjects") or [], str(v.get("category") or "").strip()[:40]
        if not after:
            changes.append(Change(p, "skipped", before, reason="no subject decided: left as is"))
            continue
        if p.parent == vault / "Inbox":
            if p.stem in queue:
                prop = queue[p.stem]["proposal"]
                prop["subjects"], prop["new_subject"], prop["category"] = after, None, cat
            dest = filing.apply_decision(vault, filing.Decision(p.stem, after), queue, today)
            if dest and cat:
                frontmatter.set_keys(dest, category=cat)
            changes.append(Change(p, "keep", before, after, cat, v.get("reason", ""), dest))
        elif sorted(after) != sorted(before) or cat != str(meta.get("category") or ""):
            keys = {"subjects": [f"[[{s}]]" for s in after]}
            if cat or meta.get("category"):
                keys["category"] = cat
            frontmatter.set_keys(p, **keys)
            changes.append(Change(p, "keep", before, after, cat, v.get("reason", "")))
    filing.save_queue(vault, queue)
    return changes


def report(vault: Path, changes: list[Change], now: datetime) -> Path:
    from .vault import write_new

    def link(c: Change) -> str:
        target = c.dest or c.path
        return frontmatter.link(target) if target.exists() else c.path.stem

    archived = [c for c in changes if c.action in ("archive", "duplicate")]
    moved = [c for c in changes if c.action == "keep" and c.before != c.after]
    recat = [c for c in changes if c.action == "keep" and c.before == c.after]
    lines = [f"# Clean report {now:%Y-%m-%d %H:%M}", "",
             f"**{len(archived)} archived** · **{len(moved)} moved to another subject** · "
             f"**{len(recat)} given a subdivision** · {sum(c.action == 'skipped' for c in changes)} left as is.", "",
             "Undo one: move the file back from `Archive/` (or change its `subjects:`). Undo all: "
             "`git revert` the commit \"clean: …\" in the vault.", ""]
    if archived:
        lines += ["## 🗑 Archived", ""] + [f"- {link(c)} · {c.reason}" for c in archived] + [""]
    if moved:
        lines += ["## ↪ Moved", ""] + [
            f"- {link(c)}: {', '.join(c.before) or 'Inbox'} → **{', '.join(c.after)}**"
            + (f" › {c.category}" if c.category else "") for c in moved] + [""]
    if recat:
        lines += ["## 🏷 Subdivision added", ""] + [
            f"- {link(c)}: {', '.join(c.after)} › {c.category}" for c in recat] + [""]
    return write_new(vault / "System" / "Clean reports" / f"{now:%Y-%m-%d}.md", "\n".join(lines))


def run_clean(vault: Path, now: datetime | None = None, call=None) -> tuple[list[Change], Path]:
    now = now or datetime.now()
    with gitops.transaction(vault, f"clean: re-sort and archive ({now:%Y-%m-%d %H:%M})"):
        paths = candidates(vault)
        dups = find_duplicates(paths)
        verdicts = review(vault, [p for p in paths if p not in dups], call)
        changes = apply(vault, verdicts, dups, now.date())
        path = report(vault, changes, now)
        from .hublog import refresh
        refresh(vault)
    return changes, path
