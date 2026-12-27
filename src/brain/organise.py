"""Automatic organising (owner's decisions, 2026-12-24):

- empty notes in Inbox/ → Archive/Inbox/ directly, listed in the daily note with a box to
  restore them (archive = never deleted, and git keeps every version);
- each waiting note is classified by the local model: `useless`? `task`?
  useless → proposed in a "🗑 Archive?" group (the user ticks), task → also listed in ✅ Tasks;
- auto-filing (config `filing.auto_file`): notes that fit EXISTING subjects are filed
  directly; proposals that would create a new subject still wait for a tick.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import date
from pathlib import Path

from . import frontmatter

log = logging.getLogger("brain")

ARCHIVE = Path("Archive") / "Inbox"
SHOW_ARCHIVED_DAYS = 7
CLASSIFY_PER_RUN = 40
_MARKER = re.compile(r"<!-- auto:(start|end)[^>]*-->")
_PLACEHOLDER_TITLES = {"", "new note", "nouvelle note", "untitled", "sans titre", "note"}

CLASSIFY_SYSTEM = """You sort notes from the user's personal inbox. Answer two questions about the note.
useless: true ONLY if the note has no content worth keeping: a test ("test", "ok", "aaa"),
  random keystrokes, an accidental empty list, a lone emoji. If it could be a code, a number,
  a name, a link, a quote or anything the user might want later, useless = false. When unsure: false.
task: true if the note is mainly something the user has to DO (to-do, reminder, errand, deadline,
  "appeler…", "acheter…", "renouveler…", "send…"). Ideas, notes and information are not tasks."""

CLASSIFY_SCHEMA = {
    "type": "object",
    "properties": {"useless": {"type": "boolean"}, "task": {"type": "boolean"}},
    "required": ["useless", "task"],
}


# ── empty notes ───────────────────────────────────────────────────────────
def is_empty(path: Path) -> bool:
    meta, body = frontmatter.read(path)
    if str(meta.get("keep", "")).lower() == "true":
        return False
    text = _MARKER.sub("", body)
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    if not lines:
        return True
    # only a heading like "# Nouvelle note" and nothing else
    return len(lines) == 1 and lines[0].startswith("#") and \
        lines[0].lstrip("# ").strip().lower() in _PLACEHOLDER_TITLES


def _ledger_path(vault: Path) -> Path:
    return vault / ".brain" / "archived.json"


def load_ledger(vault: Path) -> dict:
    p = _ledger_path(vault)
    return json.loads(p.read_text()) if p.exists() else {}


def _save_ledger(vault: Path, d: dict) -> None:
    _ledger_path(vault).write_text(json.dumps(d, indent=2, ensure_ascii=False))


def archive(vault: Path, stem: str, why: str, today: date) -> Path | None:
    src = vault / "Inbox" / f"{stem}.md"
    if not src.exists():
        return None
    dest = vault / ARCHIVE / src.name
    i = 1
    while dest.exists():
        i += 1
        dest = dest.with_name(f"{src.stem}-{i}.md")
    dest.parent.mkdir(parents=True, exist_ok=True)
    src.rename(dest)
    ledger = load_ledger(vault)
    ledger[dest.stem] = {"from": stem, "why": why, "on": today.isoformat()}
    _save_ledger(vault, ledger)
    log.info("archived %s (%s)", stem, why)
    return dest


def archive_empty(vault: Path, queue: dict, today: date) -> int:
    n = 0
    for p in sorted((vault / "Inbox").glob("*.md")):
        if is_empty(p) and archive(vault, p.stem, "empty", today):
            queue.pop(p.stem, None)
            n += 1
    return n


def restore(vault: Path, archived_stem: str) -> Path | None:
    """Back to Inbox, marked keep so it is never archived automatically again."""
    src = vault / ARCHIVE / f"{archived_stem}.md"
    ledger = load_ledger(vault)
    if not src.exists():
        ledger.pop(archived_stem, None)
        _save_ledger(vault, ledger)
        return None
    original = ledger.get(archived_stem, {}).get("from", archived_stem)
    dest = vault / "Inbox" / f"{original}.md"
    if dest.exists():
        dest = dest.with_name(f"{archived_stem}-restored.md")
    src.rename(dest)
    frontmatter.set_keys(dest, keep=True)
    ledger.pop(archived_stem, None)
    _save_ledger(vault, ledger)
    log.info("restored %s", dest.stem)
    return dest


def render_archived(vault: Path, today: date) -> str:
    recent = [(s, e) for s, e in load_ledger(vault).items()
              if (today - date.fromisoformat(e["on"])).days < SHOW_ARCHIVED_DAYS]
    if not recent:
        return ""
    lines = [f"## 🗑 Archived ({len(recent)}): tick one to bring it back"]
    for stem, e in sorted(recent, key=lambda x: x[1]["on"], reverse=True):
        p = vault / ARCHIVE / f"{stem}.md"
        title = frontmatter.title_of(p) if p.exists() else stem
        lines.append(f"- [ ] [[{stem}|{title}]] · {e['why']}")
    return "\n".join(lines)


# ── classification ────────────────────────────────────────────────────────
def classify(vault: Path, queue: dict, llm, limit: int = CLASSIFY_PER_RUN) -> int:
    """Add flags {useless, task} to queue entries that don't have them yet."""
    n = 0
    for stem, e in sorted(queue.items()):
        if "flags" in e or n >= limit:
            continue
        p = vault / "Inbox" / f"{stem}.md"
        if not p.exists():
            continue
        _, body = frontmatter.read(p)
        text = _MARKER.sub("", body).strip()[:1500]
        try:
            out = llm.chat_json(CLASSIFY_SYSTEM, text, CLASSIFY_SCHEMA)
            e["flags"] = {"useless": bool(out.get("useless")), "task": bool(out.get("task"))}
        except Exception as ex:  # try again next run
            log.warning("classify failed for %s: %s", stem, ex)
            continue
        n += 1
    return n


def auto_file(vault: Path, queue: dict, cfg: dict, today: date) -> list[Path]:
    """File classified, non-useless notes that fit existing subjects (no new subject)."""
    from .filing import Decision, apply_decision
    from .route import Proposal

    if not cfg["filing"].get("auto_file"):
        return []
    threshold = float(cfg["filing"].get("threshold", 0.8))
    filed = []
    for stem, e in sorted(queue.items()):
        flags = e.get("flags")
        p = Proposal.from_dict(e["proposal"])
        if flags is None or flags["useless"] or not p.subjects or p.new_subject or p.confidence < threshold:
            continue
        dest = apply_decision(vault, Decision(stem, list(p.subjects)), queue, today, via="auto")
        if dest:
            filed.append(dest)
    return filed


# ── tasks ─────────────────────────────────────────────────────────────────
TASK_LINE = re.compile(r"^\s*- \[(?P<mark>.)\] \[\[(?P<item>[^\]|#]+)")


def open_tasks(vault: Path) -> list[Path]:
    out = []
    for p in sorted((vault / "Notes").rglob("*.md")):
        if str(frontmatter.read(p)[0].get("task", "")) == "open":
            out.append(p)
    return out


def render_tasks(vault: Path) -> str:
    tasks = open_tasks(vault)
    if not tasks:
        return ""
    lines = [f"## ✅ Tasks ({len(tasks)}): tick when done"]
    for p in tasks:
        subs = frontmatter.read(p)[0].get("subjects") or []
        where = f" · {', '.join(str(s) for s in subs)}" if subs else ""
        lines.append(f"- [ ] {frontmatter.link(p)}{where}")
    return "\n".join(lines)


def sections(text: str) -> dict[str, list[str]]:
    """Lines grouped by their '## ' heading (emoji-prefixed headings used in the daily note)."""
    out: dict[str, list[str]] = {}
    current = ""
    for line in text.splitlines():
        if line.startswith("## "):
            current = line[3:]
        out.setdefault(current, []).append(line)
    return out


def harvest(vault: Path, block_texts: list[str], today: date) -> tuple[int, int]:
    """Ticks in ✅ Tasks (done) and 🗑 Archived (restore). Returns (#done, #restored)."""
    done = restored = 0
    for text in block_texts:
        for head, lines in sections(text).items():
            for line in lines:
                m = TASK_LINE.match(line)
                if not m or m["mark"].lower() != "x":
                    continue
                stem = m["item"].strip()
                if head.startswith("✅ Tasks"):
                    note = next((vault / "Notes").rglob(f"{stem}.md"), None)
                    if note and str(frontmatter.read(note)[0].get("task")) == "open":
                        frontmatter.set_keys(note, task="done", task_done=today.isoformat())
                        done += 1
                elif head.startswith("🗑 Archived"):
                    if restore(vault, stem):
                        restored += 1
    return done, restored
