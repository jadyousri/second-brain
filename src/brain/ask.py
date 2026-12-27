"""Ask from anywhere (phone included): a line starting with `?` in a daily note gets answered
by the local agents in that note's "Answers" block at the next run.

- Questions are read only outside automatic blocks (the user's text is never modified).
- A note still being typed is left alone (synced edits younger than QUIET_SECONDS).
- Answers are stored in .brain/answers.json, keyed by day + question, so editing a question
  asks it again and an answer is never recomputed.
- Local models only: questions and notes don't leave the Mac. The coding agent can't run
  from here (it needs a terminal confirmation).
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from .daily import daily_path
from .vault import get_auto_block, update_auto_block

log = logging.getLogger("brain")

QUESTION = re.compile(r"^\s*(?:[-*]\s+)?\?\s*(?P<q>\S.{2,})$")
BLOCK = re.compile(r"<!-- auto:start (\S+) -->.*?<!-- auto:end \1 -->", re.DOTALL)
QUIET_SECONDS = 120
PER_RUN = 2  # each answer takes 1-3 minutes on the local model
DAYS = 2  # today and yesterday


def _store(vault: Path) -> Path:
    return vault / ".brain" / "answers.json"


def load(vault: Path) -> dict:
    p = _store(vault)
    return json.loads(p.read_text()) if p.exists() else {}


def save(vault: Path, data: dict) -> None:
    _store(vault).write_text(json.dumps(data, indent=2, ensure_ascii=False))


def key(day: date, q: str) -> str:
    return hashlib.sha1(f"{day.isoformat()}\n{q.strip()}".encode()).hexdigest()[:16]


def questions(text: str) -> list[str]:
    human = BLOCK.sub("", text)
    out = []
    for line in human.splitlines():
        m = QUESTION.match(line)
        if m and m["q"].strip() not in out:
            out.append(m["q"].strip())
    return out


def pending(vault: Path, today: date, answers: dict, now: float | None = None) -> list[tuple[date, str]]:
    now = now or time.time()
    out = []
    for i in range(DAYS):
        day = today - timedelta(days=i)
        p = daily_path(vault, day)
        if not p.exists() or now - p.stat().st_mtime < QUIET_SECONDS:
            continue  # missing, or the user may still be typing
        out += [(day, q) for q in questions(p.read_text(encoding="utf-8")) if key(day, q) not in answers]
    return out


def answer(vault: Path, items: list[tuple[date, str]], ask_fn, limit: int = PER_RUN) -> int:
    """items: from `pending`, read at the START of a run (before the run itself writes to the
    daily note, which would look like typing). ask_fn(question) -> (answer, trace)."""
    answers = load(vault)
    done = 0
    for day, q in items[:limit]:
        if key(day, q) in answers:
            continue
        try:
            text, trace = ask_fn(q)
        except Exception as e:  # one failure must not block the run
            log.warning("ask failed: %s", e)
            text, trace = f"_(Could not answer: {e})_", []
        text = _strip_echo(text, q)
        agent = next((t[2:].split(" ")[0] for t in trace if t.startswith("→ ")), "orchestrator")
        answers[key(day, q)] = {"day": day.isoformat(), "q": q, "answer": text.strip(),
                                "agent": agent, "at": datetime.now().isoformat(timespec="minutes")}
        save(vault, answers)
        done += 1
    return done


def _strip_echo(text: str, q: str) -> str:
    """Small models often repeat the question and add 'Réponse :' before answering."""
    lines = text.strip().splitlines()
    norm = lambda s: re.sub(r"[\W_]+", "", s).lower()
    while lines and (not lines[0].strip() or norm(lines[0]) in (norm(q), norm("?" + q), "réponse", "reponse",
                                                                  "answer", "réponse", "")):
        lines.pop(0)
    return "\n".join(lines) or text


def render_block(day: date, qs: list[str], answers: dict) -> str:
    if not qs:
        return ""
    lines = ["## 💬 Answers"]
    for q in qs:
        a = answers.get(key(day, q))
        lines += ["", f"**{q}**"]
        if a:
            body = BLOCK.sub("", a["answer"]).replace("<!--", "&lt;!--")
            lines += [body, f"_{a['agent']} · {a['at'][11:16]}_"]
        else:
            lines.append("_⏳ Waiting: answered at the next run (every 15 min, 1-3 min each)._")
    return "\n".join(lines)


def render(vault: Path, today: date) -> None:
    """Write answers into each recent daily note (see daily.write_sections)."""
    from .daily import write_sections

    answers = load(vault)
    for i in range(DAYS):
        day = today - timedelta(days=i)
        p = daily_path(vault, day)
        if p.exists():
            write_sections(p, {"answers": render_block(day, questions(p.read_text(encoding="utf-8")), answers)})
