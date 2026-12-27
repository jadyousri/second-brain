"""The "To file" checklist and filing itself.

Flow per run:
  1. harvest: read ticked lines ("- [x]") from recent daily notes and file them,
     using the subjects written on the line (so editing a link = correcting).
  2. propose: route new Inbox items (local LLM) and store proposals in
     .brain/queue.json; in auto mode, confident ones are filed directly.
  3. render: today's "To file" block lists what is still waiting; older
     blocks are reset so each proposal appears in one place only.

Filing = add `subjects/status/filed` to the note's frontmatter (body untouched),
move it Inbox/ → Notes/, and add a dated link in each subject hub's log block.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from . import frontmatter
from .daily import EMPTY_TOFILE, daily_path
from .hubs import load_hubs, hub_vectors
from .llm import LLM
from .route import Proposal, route
from .subjects import TYPES, Subject, create_subject, find_hub
from .vault import get_auto_block, update_auto_block

log = logging.getLogger("brain")

LINE_RE = re.compile(r"^\s*- \[(?P<mark>.)\] \[\[(?P<item>[^\]|#]+)[^\]]*\]\](?P<rest>.*)$")
LINK_RE = re.compile(r"\[\[([^\]|#]+)[^\]]*\]\]")
NEW_RE = re.compile(r"🆕\s*\[\[([^\]|#]+)[^\]]*\]\]\s*(?:\((\w+)\))?")
HARVEST_DAYS = 14


@dataclass
class Decision:
    item: str  # note name (stem)
    subjects: list[str] = field(default_factory=list)
    new: list[tuple[str, str]] = field(default_factory=list)  # (name, type)
    archive: bool = False  # ticked in the "🗑 Archive?" group


# ── queue ─────────────────────────────────────────────────────────────────
def _queue_path(vault: Path) -> Path:
    return vault / ".brain" / "queue.json"


def load_queue(vault: Path) -> dict:
    p = _queue_path(vault)
    return json.loads(p.read_text()) if p.exists() else {}


def save_queue(vault: Path, q: dict) -> None:
    _queue_path(vault).parent.mkdir(parents=True, exist_ok=True)
    _queue_path(vault).write_text(json.dumps(q, indent=2, ensure_ascii=False))


def inbox_items(vault: Path) -> list[Path]:
    return sorted(p for p in (vault / "Inbox").glob("*.md"))


# ── checklist text ────────────────────────────────────────────────────────
UNSURE_HEADING = "### ❓ Not sure: replace `?` with a subject, then tick"
USELESS_HEADING = "### 🗑 Archive? Looks useless: tick to archive (or add `→ [[subject]]` to keep it)"


def _group(entry: dict) -> tuple:
    """Sort/group key: existing subjects first, then new subjects, then unsure."""
    p = Proposal.from_dict(entry["proposal"])
    if (entry.get("flags") or {}).get("useless"):
        return (3, "", ())
    if p.new_subject:
        return (1, p.new_subject["name"].lower(), tuple(p.subjects))
    if p.subjects:
        return (0, " + ".join(p.subjects).lower(), ())
    return (2, "", ())


def _heading(p: Proposal, entry: dict | None = None) -> str:
    if ((entry or {}).get("flags") or {}).get("useless"):
        return USELESS_HEADING
    if p.new_subject:
        extra = "".join(f" + [[{s}]]" for s in p.subjects)
        return f"### 🆕 [[{p.new_subject['name']}]] ({p.new_subject['type']}){extra} · new subject"
    if p.subjects:
        return "### " + " + ".join(f"[[{s}]]" for s in p.subjects)
    return UNSURE_HEADING


def ordered(queue: dict) -> list[tuple[str, dict]]:
    return sorted(queue.items(), key=lambda kv: (_group(kv[1]), kv[0]))


def render_block(queue: dict, titles: dict[str, str] | None = None) -> str:
    if not queue:
        return EMPTY_TOFILE
    titles = titles or {}
    lines = [f"## 📥 To file ({len(queue)})",
             "_Tick to accept. Wrong subject? Add `→ [[Other subject]]` at the end of the line, then tick._"]
    current = None
    for stem, e in ordered(queue):
        p = Proposal.from_dict(e["proposal"])
        head = _heading(p, e)
        if head != current:
            lines += ["", head]
            current = head
        title = titles.get(stem) or stem
        cloud = " ☁︎" if e.get("by") == "claude" else ""
        useless = (e.get("flags") or {}).get("useless")
        unsure = " → [[?]]" if not p.subjects and not p.new_subject and not useless else ""
        task = " ✅ task" if (e.get("flags") or {}).get("task") else ""
        task = (f" · {p.category}" if p.category and not useless else "") + task
        lines.append(f"- [ ] [[{stem}|{title}]]{task}{cloud}{unsure}")
    return "\n".join(lines)


def _targets(text: str) -> tuple[list[str], list[tuple[str, str]]]:
    new = [(n.strip(), (t or "topic").lower()) for n, t in NEW_RE.findall(text)]
    names = {n for n, _ in new}
    subjects = [s.strip() for s in LINK_RE.findall(text) if s.strip() not in names and s.strip() != "?"]
    return subjects, new


def parse_ticked(block: str) -> list[Decision]:
    """Ticked lines → decisions. Subjects come from `→ …` on the line if present, else from
    the group heading above it (new layout). Old one-line layout is still understood."""
    out: list[Decision] = []
    group: tuple[list[str], list[tuple[str, str]]] = ([], [])
    in_tofile, archive_group = True, False
    for line in block.splitlines():
        if line.startswith("## "):  # other sections (answers, tasks, archived) are not filing
            in_tofile = "To file" in line
            continue
        if not in_tofile:
            continue
        if line.startswith("### "):
            archive_group = line.startswith("### 🗑")
            group = ([], []) if line.startswith(("### ❓", "### 🗑")) else _targets(line)
            continue
        m = LINE_RE.match(line)
        if not m or m.group("mark").lower() != "x":
            continue
        rest = m.group("rest")
        if "→" in rest:
            subjects, new = _targets(rest.split("→", 1)[1].split(" · ", 1)[0])
            archive = False
        else:
            subjects, new = group
            archive = archive_group
        out.append(Decision(m.group("item").strip(), list(subjects), list(new), archive))
    return out


# ── filing ────────────────────────────────────────────────────────────────
def _unique(path: Path) -> Path:
    candidate, i = path, 1
    while candidate.exists():
        i += 1
        candidate = path.with_name(f"{path.stem}-{i}{path.suffix}")
    return candidate


def _preview(path: Path, width: int = 60) -> str:
    _, body = frontmatter.read(path)
    first = next((l.strip() for l in body.splitlines() if l.strip()), "")
    return first[:width] + ("…" if len(first) > width else "")


def apply_decision(vault: Path, d: Decision, queue: dict, today: date, via: str = "tick") -> Path | None:
    """`via`: tick (the owner reviewed it) | auto | clean, recorded for routing accuracy."""
    item = vault / "Inbox" / f"{d.item}.md"
    if not item.exists():
        queue.pop(d.item, None)
        return None  # already filed or moved by hand
    proposal = Proposal.from_dict(queue[d.item]["proposal"]) if d.item in queue else None

    final: list[str] = []
    for name, typ in d.new:
        if not find_hub(vault, name):
            desc = ""
            if proposal and proposal.new_subject and proposal.new_subject["name"] == name:
                desc = proposal.new_subject.get("description", "")
            create_subject(vault, Subject(name, typ if typ in TYPES else "topic", desc), today)
            log.info("created subject %s", name)
        final.append(name)
    for s in d.subjects:
        if find_hub(vault, s):
            final.append(s)
        else:
            log.warning("unknown subject [[%s]] for %s (mark new ones with 🆕)", s, d.item)
    final = list(dict.fromkeys(final))
    if not final:
        return None  # nothing valid: stays in the queue

    preview = _preview(item)
    keys = {"subjects": [f"[[{s}]]" for s in final], "status": "filed", "filed": today.isoformat()}
    if d.item in queue and queue[d.item].get("summary"):
        keys["summary"] = queue[d.item]["summary"]
    if d.item in queue and (queue[d.item].get("flags") or {}).get("task"):
        keys["task"] = "open"
    if proposal and proposal.category and (not d.subjects or set(d.subjects) <= set(proposal.subjects)):
        keys["category"] = proposal.category  # only when the user kept the proposed subject
    frontmatter.set_keys(item, **keys)
    from .names import readable_path
    dest = readable_path(item, vault / "Notes")  # named after its title, not a timestamp
    dest.parent.mkdir(parents=True, exist_ok=True)
    item.rename(dest)

    proposed = (proposal.subjects + ([proposal.new_subject["name"]] if proposal.new_subject else [])
                if proposal else [])
    with (vault / ".brain" / "feedback.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({
            "at": datetime.now().isoformat(timespec="seconds"), "item": dest.stem,
            "text": preview, "proposed": proposed, "final": final,
            "corrected": sorted(proposed) != sorted(final), "via": via,
        }, ensure_ascii=False) + "\n")
    queue.pop(d.item, None)
    log.info("filed %s → %s", dest.stem, final)
    return dest


def harvest(vault: Path, today: date, queue: dict) -> list[Path]:
    filed: list[Path] = []
    for i in range(HARVEST_DAYS):
        p = daily_path(vault, today - timedelta(days=i))
        if not p.exists():
            continue
        block = get_auto_block(p.read_text(encoding="utf-8"), "tofile")
        for d in parse_ticked(block or ""):
            if d.archive:
                from .organise import archive
                if archive(vault, d.item, "useless (ticked)", today):
                    queue.pop(d.item, None)
                continue
            dest = apply_decision(vault, d, queue, today)
            if dest:
                filed.append(dest)
    return filed


def propose(vault: Path, llm: LLM, cfg: dict, queue: dict, today: date) -> tuple[int, list[Path]]:
    """Route Inbox items without a proposal. Returns (#proposed, auto-filed paths)."""
    stems = {p.stem for p in inbox_items(vault)}
    for gone in [s for s in queue if s not in stems]:  # moved/deleted by hand
        queue.pop(gone)
    todo = [p for p in inbox_items(vault) if p.stem not in queue]
    if not todo:
        return 0, []
    hubs = load_hubs(vault, routable_only=True)
    vectors = hub_vectors(vault, hubs, llm, cfg["models"]["embed"])
    count, auto_filed = 0, []
    for p in todo:
        _, body = frontmatter.read(p)
        if not body.strip():
            continue
        prop = route(body.strip(), hubs, vectors, llm)
        queue[p.stem] = {"proposal": prop.to_dict(), "proposed_at": today.isoformat()}
        count += 1
    return count, auto_filed  # auto-filing happens after classification (organise.auto_file)


def render(vault: Path, today: date, queue: dict, extras: dict | None = None) -> None:
    """Today's note shows the checklist (+ extras: tasks, archived); older notes are reset
    after harvest so each item appears in one place only."""
    from .daily import write_sections

    for i in range(1, HARVEST_DAYS):
        p = daily_path(vault, today - timedelta(days=i))
        if p.exists():
            write_sections(p, {"tofile": EMPTY_TOFILE})
    p = daily_path(vault, today)
    titles = {}
    for stem in queue:
        item = vault / "Inbox" / f"{stem}.md"
        if item.exists():
            titles[stem] = frontmatter.title_of(item)
    if p.exists():
        if get_auto_block(p.read_text(encoding="utf-8"), "tofile") is None:
            log.warning("tofile block missing in today's note; checklist not shown")
            return
        write_sections(p, {"tofile": render_block(queue, titles), **(extras or {})})


def numbered(queue: dict) -> list[tuple[int, str, dict]]:
    """Waiting items in checklist order, numbered from 1 (for `brain accept N`)."""
    return [(i, stem, e) for i, (stem, e) in enumerate(ordered(queue), 1)]


def mark_accepted(vault: Path, today: date, stem: str, subjects: list[str] | None,
                  new: tuple[str, str] | None) -> bool:
    """Tick an item's line in today's checklist, optionally replacing its targets."""
    p = daily_path(vault, today)
    text = p.read_text(encoding="utf-8")
    block = get_auto_block(text, "tofile") or ""
    out, done = [], False
    for line in block.splitlines():
        m = LINE_RE.match(line)
        if m and m.group("item").strip() == stem and not done:
            if subjects is None and new is None:
                line = line.replace("- [ ]", "- [x]", 1)
            else:
                targets = [f"[[{s}]]" for s in subjects or []]
                if new:
                    targets.append(f"🆕 [[{new[0]}]] ({new[1]})")
                line = f"- [x] [[{stem}]] → {', '.join(targets)}"
            done = True
        out.append(line)
    return done and update_auto_block(p, "tofile", "\n".join(out))
