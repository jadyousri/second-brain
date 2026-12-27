"""Commands written inside notes: `@ai <command or any prompt>` (phone or Mac).

    @ai improve            clean up a scratch: fix, clarify, structure (keeps meaning, language)
    @ai format             put in form only: headings, bullets, no new content
    @ai develop            expand the idea, connect it to other notes, risks, next steps
    @ai tasks              pull the to-dos out into ✅ Tasks
    @ai poc                build a proof of concept from the note (Claude Code, local folder)
    @ai <anything else>    free prompt, e.g. "@ai fais-en un post LinkedIn"

Owner's decisions (2026-12-24): Claude orchestrates (reads the command + note, picks the local
specialist and writes precise instructions); local models do the writing; only code is done
by Claude. The note is rewritten IN PLACE and the original is kept, folded, at the bottom (and
in git). This is the only place automation rewrites the user's text, and only where they wrote `@ai`.

Safety: private-strict notes never reach Claude (local fallback picks the specialist); a note
being typed is skipped; a note changed while the AI was working is not overwritten.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from . import frontmatter

log = logging.getLogger("brain")

CMD = re.compile(r"^\s*(?:[-*]\s+)?@(?:ai|claude|ia)\b[:\s]*(?P<rest>.*)$", re.IGNORECASE)
BLOCK = re.compile(r"<!-- auto:start (\S+) -->.*?<!-- auto:end \1 -->", re.DOTALL)
SCAN_DIRS = ("Inbox", "Notes", "Daily", "Subjects")
RECENT_DAYS = 14
QUIET_SECONDS = 120
PER_RUN = 3

KINDS = {
    "improve": ("improve", "améliore", "ameliore", "amélioré", "rewrite", "réécris", "reecris", "reformule"),
    "format": ("format", "form", "forme", "mets", "mise", "structure"),
    "develop": ("develop", "développe", "developpe", "expand", "approfondis"),
    "tasks": ("tasks", "task", "tâches", "taches", "todo", "todos"),
    "poc": ("poc", "prototype", "code"),
}
AGENTS = ["writer", "business", "course", "secretary"]
TASK_TEMPLATE = {
    "improve": "Rewrite this scratch note into a clear, well-structured note: fix spelling and grammar, "
               "clarify sentences, add a short title (# ...) and headings or bullets where useful. "
               "Keep ALL of the user's ideas and their language. Don't add facts.",
    "format": "Put this note in form only: title, headings, bullet lists, bold for key terms. Keep the user's "
              "words as they are (fix only obvious typos). Add nothing.",
    "develop": "Develop this idea: what it is, why it matters, how it connects to the user's other notes "
               "(cite them as [[note]]), risks or open questions, 2-4 concrete next steps. Keep their "
               "original idea at the top, in their language.",
}


@dataclass
class Command:
    path: Path
    line: str
    kind: str  # improve | format | develop | tasks | poc | free
    extra: str  # text after the keyword (or the whole free prompt)
    key: str


def parse(line: str) -> tuple[str, str] | None:
    m = CMD.match(line)
    if not m:
        return None
    rest = m["rest"].strip()
    if not rest:
        return "improve", ""
    words = rest.split(maxsplit=1)
    first = words[0].lower().strip(":,.")
    for kind, keys in KINDS.items():
        if first in keys:
            extra = words[1] if len(words) > 1 else ""
            if kind == "format" and first in ("mets", "mise"):  # "mets en forme", "mise en forme"
                extra = re.sub(r"^(en\s+)?forme\b[:,.]?\s*", "", extra, flags=re.IGNORECASE)
            return kind, extra
    return "free", rest


# ── where the command applies ─────────────────────────────────────────────
def _is_daily(path: Path) -> bool:
    return path.parent.name == "Daily"


def region(text: str, daily: bool) -> tuple[int, int]:
    """(start, end) character span of the user's text the command applies to.
    Normal note: the body after frontmatter, up to the first automatic block.
    Daily note: the text of the "## Notes" section, up to the first automatic block."""
    _, body = frontmatter.split(text)
    start = len(text) - len(body)
    if daily:
        m = re.search(r"^## Notes[^\n]*\n", text[start:], re.MULTILINE)
        if m:
            start += m.end()
    nxt = text.find("<!-- auto:start", start)
    end = nxt if nxt != -1 else len(text)
    if not daily and nxt != -1:  # a note that is ONLY an automatic copy (Apple Notes): whole body
        before = text[start:nxt].strip()
        if not before or before.startswith("#") and "\n" not in before:
            end = len(text)
    return start, end


def _live_lines(text: str) -> list[str]:
    """Lines the user wrote that may hold commands: outside automatic blocks and folded originals."""
    return [l for l in BLOCK.sub("", text).splitlines() if not l.lstrip().startswith(">")]


def _key(path: Path, line: str) -> str:
    return hashlib.sha1(f"{path.name}\n{line.strip()}".encode()).hexdigest()[:16]


def scan(vault: Path, now: float | None = None) -> list[Command]:
    now = now or time.time()
    out = []
    for d in SCAN_DIRS:
        for p in (vault / d).rglob("*.md") if (vault / d).exists() else []:
            age = now - p.stat().st_mtime
            if age < QUIET_SECONDS or age > RECENT_DAYS * 86400:
                continue
            text = p.read_text(encoding="utf-8")
            if "@" not in text:
                continue
            for line in _live_lines(text):
                parsed = parse(line)
                if parsed:
                    out.append(Command(p, line, parsed[0], parsed[1], _key(p, line)))
    return out


# ── ledger ────────────────────────────────────────────────────────────────
def _ledger_path(vault: Path) -> Path:
    return vault / ".brain" / "notecmds.json"


def load(vault: Path) -> dict:
    p = _ledger_path(vault)
    return json.loads(p.read_text()) if p.exists() else {}


def save(vault: Path, d: dict) -> None:
    _ledger_path(vault).write_text(json.dumps(d, indent=2, ensure_ascii=False))


# ── orchestration ─────────────────────────────────────────────────────────
ORCH_SYSTEM = """You are the orchestrator of the user's second brain. The user wrote a command inside one of their notes.
Do NOT do the task yourself. Pick the LOCAL specialist that will do it and write its instructions.
Specialists: writer (rewriting, formatting, free requests about the note), business (ventures,
strategy, opportunities), course (studies: explanations, summaries, flashcards), secretary
(planning, organisation). The specialist is a small 8B model: be explicit and concrete, give the
exact structure expected, say to keep the user's language (French or English as in the note) and to
return only the new note in Markdown."""

ORCH_SCHEMA = {
    "type": "object",
    "properties": {"agent": {"type": "string", "enum": AGENTS}, "instructions": {"type": "string"}},
    "required": ["agent", "instructions"],
}


def _claude_allowed(vault: Path, path: Path) -> bool:
    from .config import load_config

    meta, _ = frontmatter.read(path)
    if str(meta.get("private", "")).lower() == "strict":
        return False
    allowed = load_config(vault)["privacy"]["claude_allowed_kinds"]
    return str(meta.get("kind", "thought")) in allowed


def _local_plan(vault: Path, cmd: Command) -> dict:
    """Fallback when Claude can't see the note or is unavailable."""
    agent = "writer"
    if cmd.kind == "develop":
        meta, _ = frontmatter.read(cmd.path)
        subs = " ".join(str(s) for s in meta.get("subjects") or [])
        from .hubs import load_hubs
        types = {h.name: h.type for h in load_hubs(vault)}
        if any(types.get(n) in ("business", "project") for n in re.findall(r"\[\[([^\]|]+)", subs)):
            agent = "business"
        elif any(types.get(n) == "course" for n in re.findall(r"\[\[([^\]|]+)", subs)):
            agent = "course"
    task = TASK_TEMPLATE.get(cmd.kind, "Do what the user asks with this note")
    if cmd.extra:
        task += f"\nThe user's request: {cmd.extra}"
    return {"agent": agent, "instructions": task, "by": "local"}


def plan(vault: Path, cmd: Command, note_text: str, claude_call=None, allowed: bool | None = None) -> dict:
    if not (allowed if allowed is not None else _claude_allowed(vault, cmd.path)):
        return _local_plan(vault, cmd)
    from .claude import ClaudeError, claude_json

    call = claude_call or claude_json
    request = TASK_TEMPLATE.get(cmd.kind, "")
    prompt = (f"Command: @ai {cmd.kind if cmd.kind != 'free' else ''} {cmd.extra}".strip()
              + (f"\nWhat this command means: {request}" if request else "")
              + f"\n\nNote:\n\"\"\"\n{note_text[:8000]}\n\"\"\"")
    try:
        out = call(ORCH_SYSTEM, prompt, ORCH_SCHEMA)
        if out.get("agent") in AGENTS and out.get("instructions"):
            return {"agent": out["agent"], "instructions": out["instructions"], "by": "claude"}
    except ClaudeError as e:
        log.warning("orchestrator (Claude) unavailable, local plan: %s", e)
    return _local_plan(vault, cmd)


# ── doing it ──────────────────────────────────────────────────────────────
def _clean_output(text: str) -> str:
    text = text.strip()
    m = re.match(r"^```(?:markdown|md)?\n(.*)\n```$", text, re.DOTALL)
    if m:
        text = m.group(1).strip()
    lines = text.splitlines()
    while lines and re.match(r"^(voici|here is|here's|sure|bien sûr)\b", lines[0].strip(), re.IGNORECASE):
        lines.pop(0)
    out: list[str] = []
    for line in (l.rstrip() for l in lines):
        if line.startswith("#") and out and out[-1]:
            out.append("")  # blank line before a heading (readable in any editor)
        out.append(line)
        if line.startswith("#"):
            out.append("")
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


HELP = """# Commands you can write in notes

Write one of these on its own line, in any note (phone or Mac). It runs at the next update
(every 15 min while the Mac is awake). Your original text is kept, folded, at the bottom.

| Write | What happens |
|---|---|
| `@ai improve` | Cleans up a scratch: fixes, clarifies, structures. Keeps your ideas and language. |
| `@ai format` | Puts it in form only (title, headings, bullets). Keeps your words. |
| `@ai develop` | Develops the idea: links to your other notes, risks, next steps. |
| `@ai tasks` | Pulls the to-dos out into ✅ Tasks in the daily note. |
| `@ai poc` | Claude Code builds a small proof of concept in a new local folder. |
| `@ai <anything>` | Free request, e.g. `@ai fais-en un post LinkedIn`, `@ai translate to English`. |
| `? question` | (daily note) Asks your second brain; the answer appears under 💬 Answers. |

**In Apple Notes** (notes in the "Second Brain" folder, e.g. on your phone): write the same
`@ai …` line. The answer is added at the end of that Apple note, between "── 🤖 AI" and
"── fin AI ──"; your text is never changed (a backup is kept on the Mac). Notes with photos or
attachments get the answer as a new note "🤖 <title>" instead. `@ai poc` works only in Obsidian.

Add details after the command: `@ai improve plus court`, `@ai develop côté marketing`.
Claude plans the work and local models write it; notes marked `private: strict` never go to Claude.
To undo: copy the text back from the folded original (or restore from git).
"""


def ensure_help(vault: Path) -> None:
    p = vault / "System" / "Commands.md"
    if not p.exists():
        p.write_text(HELP, encoding="utf-8")


def original_callout(original: str, now: datetime) -> str:
    quoted = "\n".join(f"> {l}" if l.strip() else ">" for l in original.strip().splitlines())
    return f"> [!quote]- Original ({now:%Y-%m-%d %H:%M})\n{quoted}"


def _replace_region(path: Path, before: str, start: int, end: int, new: str) -> bool:
    """Write only if the file is unchanged since we read it (the user may have edited meanwhile)."""
    current = path.read_text(encoding="utf-8")
    if current != before:
        return False
    sep = "\n\n" if end < len(before) else "\n"
    path.write_text(before[:start] + new.strip() + sep + before[end:].lstrip("\n"), encoding="utf-8")
    return True


def _without(text: str, line: str) -> str:
    return "\n".join(l for l in text.splitlines() if l != line).strip()


def run_writer(vault: Path, agent: str, instructions: str, note: str, embed=None, model=None) -> str:
    from .agents import AgentSpec, Deps, build_agent, ensure_default_agents, load_agents, local_model

    ensure_default_agents(vault)
    specs = load_agents(vault)
    spec = specs.get(agent) or specs.get("writer") or AgentSpec("writer", "local", [], "", "")
    a = build_agent(spec, model or local_model(vault))
    prompt = (f"{instructions}\n\nThe note:\n\"\"\"\n{note}\n\"\"\"\n\n"
              "Return ONLY the new note in Markdown, nothing before or after.")
    return str(a.run_sync(prompt, deps=Deps(vault, embed, request=instructions)).output)


TASKS_SCHEMA = {"type": "object", "properties": {"tasks": {"type": "array", "items": {"type": "string"}}},
                "required": ["tasks"]}
TASKS_SYSTEM = ("Extract the concrete actions the user has to do from their note: one short imperative line each, "
                "in the note's language. Ideas and information are not tasks. No tasks: empty list.")


def do_tasks(vault: Path, cmd: Command, note: str, llm, today: date) -> list[Path]:
    from .capture import slugify
    from .vault import write_new

    tasks = [t.strip() for t in llm.chat_json(TASKS_SYSTEM, note, TASKS_SCHEMA).get("tasks", []) if t.strip()]
    meta, _ = frontmatter.read(cmd.path)
    subjects = meta.get("subjects") or []
    made = []
    for t in tasks[:15]:
        keys = {"created": datetime.now().astimezone().isoformat(timespec="seconds"), "source": "ai",
                "kind": "task", "status": "filed", "filed": today.isoformat(), "task": "open",
                "from": f"[[{cmd.path.stem}]]"}
        if subjects:
            keys["subjects"] = subjects
        from .subjects import safe_filename
        name = f"{safe_filename(t)[:70].strip(' .-') or 'Task'}.md"
        made.append(write_new(vault / "Notes" / name, frontmatter.join(keys, f"\n{t}\n")))
    return made


def start_poc(vault: Path, cmd: Command, ledger: dict) -> str:
    """Detached: Claude Code builds the POC in a new local folder; the next run reports it."""
    from .build import PROJECTS_DIR, slug

    title = frontmatter.title_of(cmd.path)
    folder = PROJECTS_DIR / f"{slug(title)}-poc"
    i = 1
    while folder.exists():
        i += 1
        folder = PROJECTS_DIR / f"{slug(title)}-poc-{i}"
    ledger[cmd.key].update({"status": "building", "folder": str(folder)})
    save(vault, ledger)
    subprocess.Popen([sys.executable, "-m", "brain.cli", "_poc", cmd.key],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    return str(folder)


def poc_worker(vault: Path, key: str) -> None:
    """Runs in its own process (see start_poc)."""
    from .build import prepare
    from .claude import ClaudeError, claude_code

    ledger = load(vault)
    e = ledger[key]
    folder = Path(e["folder"])
    try:
        prepare(None, "poc", new=folder.name)
        note = Path(e["path"]).read_text(encoding="utf-8")
        _, body = frontmatter.split(note)
        task = (f"Build a small, runnable proof of concept from this idea note. {e.get('extra', '')}\n\n"
                f"Note:\n\"\"\"\n{BLOCK.sub('', body)[:6000]}\n\"\"\"\n\n"
                "Work only in this folder. Keep it small: a README (what it does, how to run), the code, "
                "and a few tests. No paid services, no secrets, no remote repositories.")
        result = claude_code(task, folder)
        e.update({"status": "done", "summary": result[:600]})
    except (ClaudeError, SystemExit, OSError, subprocess.SubprocessError) as ex:
        e.update({"status": "failed", "summary": str(ex)[:300]})
    ledger = load(vault)  # reload: the run may have written meanwhile
    ledger[key] = e
    save(vault, ledger)


def execute(vault: Path, cmd: Command, ledger: dict, llm, now: datetime, claude_call=None,
            writer=None) -> str:
    """Do one command. Returns a short status for the log."""
    before = cmd.path.read_text(encoding="utf-8")
    daily = _is_daily(cmd.path)
    start, end = region(before, daily)
    original = before[start:end]
    note = BLOCK.sub(lambda m: m.group(0)[m.group(0).find("-->") + 3:m.group(0).rfind("<!--")].strip(),
                     _without(original, cmd.line))
    ledger[cmd.key] = {"path": str(cmd.path), "line": cmd.line, "kind": cmd.kind, "extra": cmd.extra,
                       "at": now.isoformat(timespec="minutes")}

    if cmd.kind == "poc":
        if not _claude_allowed(vault, cmd.path):
            new = _without(original, cmd.line) + "\n\n> [!warning] POC not started: this note is private (never sent to Claude)."
        else:
            folder = start_poc(vault, cmd, ledger)
            marker = f"> [!info] ⏳ POC being built by Claude Code in `{folder}` (started {now:%H:%M})"
            ledger[cmd.key]["marker"] = marker
            new = _without(original, cmd.line) + "\n\n" + marker
        status = "poc started"
    elif cmd.kind == "tasks":
        made = do_tasks(vault, cmd, note, llm, now.date())
        new = (_without(original, cmd.line) + f"\n\n> [!check] {len(made)} task(s) added to ✅ Tasks "
               f"({now:%Y-%m-%d %H:%M})")
        status = f"{len(made)} tasks"
    else:
        p = plan(vault, cmd, note, claude_call)
        result = _clean_output((writer or run_writer)(vault, p["agent"], p["instructions"], note, llm))
        if not result:
            return "empty result: note left unchanged"
        new = result + "\n\n" + original_callout(original, now)
        ledger[cmd.key].update({"agent": p["agent"], "planned_by": p["by"]})
        status = f"{cmd.kind} by {p['agent']} (plan: {p['by']})"
    if not _replace_region(cmd.path, before, start, end, new):
        ledger.pop(cmd.key, None)  # try again at the next run
        return "note changed meanwhile: retry next run"
    ledger[cmd.key]["status"] = ledger[cmd.key].get("status", "done")
    save(vault, ledger)
    return status


def finish_pocs(vault: Path) -> int:
    """Replace the '⏳ POC being built' line with the result once the worker is done."""
    ledger, n = load(vault), 0
    for e in ledger.values():
        if e.get("kind") != "poc" or e.get("status") not in ("done", "failed") or e.get("reported"):
            continue
        p = Path(e["path"])
        if p.exists() and e.get("marker") and e["marker"] in (text := p.read_text(encoding="utf-8")):
            if e["status"] == "done":
                summary = " ".join(e.get("summary", "").split())[:300]
                line = f"> [!success] POC ready in `{e['folder']}`: {summary}"
            else:
                line = f"> [!failure] POC failed: {e.get('summary', '')}"
            p.write_text(text.replace(e["marker"], line, 1), encoding="utf-8")
            n += 1
        e["reported"] = True
    save(vault, ledger)
    return n


def step(vault: Path, cmds: list[Command], llm, now: datetime, claude_call=None, writer=None) -> str:
    ensure_help(vault)
    finished = finish_pocs(vault)
    ledger = load(vault)
    todo = [c for c in cmds if c.path.exists() and
            (c.key not in ledger or ledger[c.key].get("status") == "retry")]
    done = []
    for c in todo[:PER_RUN]:
        try:
            done.append(execute(vault, c, ledger, llm, now, claude_call, writer))
        except Exception as e:  # one failing command must not stop the run
            log.warning("note command failed in %s: %s", c.path.name, e)
            tries = ledger.get(c.key, {}).get("tries", 0) + 1
            ledger[c.key] = {"path": str(c.path), "line": c.line, "kind": c.kind, "tries": tries}
            if tries < 3:  # retried next run; after 3 failures it is left alone
                ledger[c.key]["status"] = "retry"
            save(vault, ledger)
            done.append(f"failed: {e}")
    for d in done:
        log.info("note command: %s", d)
    if not todo and not finished:
        return ""
    return f"{len(done)} done, {max(0, len(todo) - len(done))} waiting, {finished} POC(s) reported · {now:%H:%M}"
