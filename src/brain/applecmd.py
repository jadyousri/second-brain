"""`@ai` commands written in Apple Notes (phone), answered IN the Apple note (owner's decision, 2026-12-25).

Only notes of the dedicated "Second Brain" folder. The result is APPENDED below the user's text,
between two marker lines; their text is never changed:

    ── 🤖 AI · 2026-12-25 13:20 · @ai improve ──
    ...result...
    ── fin AI ──

Safety:
- the note must have been quiet for 2 minutes (not being typed on the phone);
- the note's HTML is backed up to .brain/apple-backups/ before writing (restorable);
- the append is done only if the note is unchanged since it was read (same modification date);
- notes with attachments (photos, drawings, files) are never rewritten: the answer goes into a
  new note "🤖 <title>" next to it instead, because rewriting such notes can drop attachments;
- each command line runs once (ledger .brain/notecmds.json); text inside AI sections is ignored;
- `@ai poc` is not available here (it needs an Obsidian note).
"""

from __future__ import annotations

import html
import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from . import notecmd
from .applenotes import AppleNote, _find_copy, _jxa

log = logging.getLogger("brain")

START = "── 🤖 AI"
END = "── fin AI ──"
QUIET = timedelta(seconds=notecmd.QUIET_SECONDS)

_APPEND = r"""
function run(argv) {
  const Notes = Application("Notes");
  const n = Notes.notes.byId(argv[0]);
  if (n.modificationDate().toISOString() !== argv[1]) return "changed";
  if (n.attachments().length > 0) return "attachments";
  n.body = n.body() + argv[2];
  return "ok";
}
"""

_BODY = r"""
function run(argv) {
  const n = Application("Notes").notes.byId(argv[0]);
  return JSON.stringify({body: n.body(), modified: n.modificationDate().toISOString(),
                         attachments: n.attachments().length, name: n.name()});
}
"""

_NEW_NOTE = r"""
function run(argv) {
  const Notes = Application("Notes");
  const src = Notes.notes.byId(argv[0]);
  const f = src.container();
  Notes.make({new: "note", withProperties: {body: argv[1]}, at: f});
  return "ok";
}
"""


@dataclass
class AppleCommand:
    note: AppleNote
    line: str
    kind: str
    extra: str
    key: str


def human_lines(text: str) -> list[str]:
    """The user's lines: everything outside the AI sections this module appended."""
    out, inside = [], False
    for line in text.splitlines():
        s = line.strip()
        if s.startswith(START):
            inside = True
            continue
        if s == END:
            inside = False
            continue
        if not inside:
            out.append(line)
    return out


def scan(notes: list[AppleNote], ledger: dict, now: datetime) -> list[AppleCommand]:
    out = []
    for n in notes:
        if n.locked or now - n.modified < QUIET:
            continue
        for line in human_lines(n.text):
            parsed = notecmd.parse(line)
            if not parsed:
                continue
            key = "apple:" + notecmd._key(Path(n.id), line)
            if key not in ledger or ledger[key].get("status") == "retry":
                out.append(AppleCommand(n, line, parsed[0], parsed[1], key))
    return out


def to_html(markdown: str) -> str:
    """Plain HTML Apple Notes understands: one <div> per line, headings bold."""
    parts = []
    for line in markdown.splitlines():
        s = line.rstrip()
        if not s:
            parts.append("<div><br></div>")
            continue
        m = re.match(r"^#{1,6}\s+(.*)$", s)
        if m:
            parts.append(f"<div><b>{html.escape(m.group(1))}</b></div>")
            continue
        esc = html.escape(s)
        esc = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", esc)
        esc = re.sub(r"\[\[([^\]|]+)\|([^\]]+)\]\]", r"\2", esc)
        esc = re.sub(r"\[\[([^\]]+)\]\]", r"\1", esc)
        parts.append(f"<div>{esc}</div>")
    return "".join(parts)


def section(result: str, cmd: AppleCommand, now: datetime) -> str:
    head = f"{START} · {now:%Y-%m-%d %H:%M} · {cmd.line.strip()} ──"
    return "<div><br></div>" + to_html(head + "\n" + result.strip() + "\n" + END)


def _backup(vault: Path, cmd: AppleCommand, body: str, now: datetime) -> Path:
    d = vault / ".brain" / "apple-backups"
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{cmd.note.key}-{now:%Y%m%d-%H%M%S}.html"
    p.write_text(body, encoding="utf-8")
    return p


def produce(vault: Path, cmd: AppleCommand, llm, now: datetime, claude_call=None, writer=None) -> str:
    """The text to append (Markdown)."""
    note = "\n".join(l for l in human_lines(cmd.note.text) if l != cmd.line).strip()
    if cmd.kind == "poc":
        return "@ai poc only works in Obsidian notes (it builds code on the Mac): write it there."
    if cmd.kind == "tasks":
        copy = _find_copy(vault, cmd.note.id)
        if copy is None:
            return "Tasks: this note isn't in the second brain yet; try again in 5 minutes."
        made = notecmd.do_tasks(vault, notecmd.Command(copy, cmd.line, "tasks", cmd.extra, cmd.key),
                                note, llm, now.date())
        return (f"✅ {len(made)} task(s) added to the Tasks list of today's daily note:\n"
                + "\n".join(f"- {p.stem}" for p in made)) if made else "No concrete task found in this note."
    copy = _find_copy(vault, cmd.note.id)
    allowed = notecmd._claude_allowed(vault, copy) if copy else True
    if allowed:
        p = notecmd.plan(vault, notecmd.Command(copy or Path(cmd.note.name), cmd.line, cmd.kind, cmd.extra,
                                                cmd.key), note, claude_call, allowed=True)
    else:  # private: strict copy → never to Claude, local writer with the standard instructions
        task = notecmd.TASK_TEMPLATE.get(cmd.kind, "Do what the user asks with this note")
        p = {"agent": "writer", "instructions": task + (f"\nThe user's request: {cmd.extra}" if cmd.extra else ""),
             "by": "local"}
    return notecmd._clean_output((writer or notecmd.run_writer)(vault, p["agent"], p["instructions"], note, llm))


def write_back(vault: Path, cmd: AppleCommand, result: str, now: datetime, jxa=_jxa) -> str:
    info = json.loads(jxa(_BODY, cmd.note.id))
    if datetime.fromisoformat(info["modified"].replace("Z", "+00:00")) > cmd.note.modified + timedelta(seconds=1):
        return "changed"
    _backup(vault, cmd, info["body"], now)
    payload = section(result, cmd, now)
    if info["attachments"]:
        title = f"<div><b>🤖 {html.escape(info['name'])}</b></div>"
        jxa(_NEW_NOTE, cmd.note.id, title + payload)
        return "new note"
    return jxa(_APPEND, cmd.note.id, info["modified"], payload).strip()


def step(vault: Path, notes: list[AppleNote], llm, now: datetime, claude_call=None, writer=None,
         jxa=_jxa) -> str:
    ledger = notecmd.load(vault)
    todo = scan(notes, ledger, now)
    done = []
    for cmd in todo[:notecmd.PER_RUN]:
        entry = {"apple_id": cmd.note.id, "line": cmd.line, "kind": cmd.kind,
                 "at": now.isoformat(timespec="minutes")}
        try:
            result = produce(vault, cmd, llm, now, claude_call, writer)
            if not result:
                raise RuntimeError("empty result")
            outcome = write_back(vault, cmd, result, now, jxa)
            if outcome == "changed":
                done.append("note changed meanwhile: retry next run")
                continue  # not in ledger: picked up again next run
            entry.update(status="done", outcome=outcome)
            done.append(f"{cmd.kind}: {outcome}")
        except Exception as e:  # one failure must not stop the run
            tries = ledger.get(cmd.key, {}).get("tries", 0) + 1
            entry.update(status="retry" if tries < 3 else "failed", tries=tries, error=str(e)[:200])
            log.warning("apple note command failed: %s", e)
            done.append(f"failed: {e}")
        ledger[cmd.key] = entry
        notecmd.save(vault, ledger)
    for d in done:
        log.info("apple note command: %s", d)
    return f"{len(done)} done · {now:%H:%M}" if todo else ""
