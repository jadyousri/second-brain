"""The daily Claude pass: re-route waiting items with Claude and add a one-line summary.

Privacy: only items whose `kind` is in [privacy] claude_allowed_kinds, never
`private: strict`, never mail/messages/calendar unless allowed in config.
One call handles up to BATCH_SIZE items, to spare the Pro quota. If Claude is
unavailable, the local proposals simply stay.
"""

from __future__ import annotations

import logging
from pathlib import Path

from . import frontmatter
from .claude import ClaudeError, claude_json
from .hubs import load_hubs
from .route import MAX_SUBJECTS, Proposal
from .route import SYSTEM as ROUTE_RULES
from .subjects import TYPES

log = logging.getLogger("brain")
BATCH_SIZE = 25

SYSTEM = (ROUTE_RULES.split("Examples:")[0].replace(
    "Decide which subject(s) a note is about.",
    "Decide which subject(s) each note is about. You get several notes at once.")
    + "\nAlso write `summary`: one line (max 20 words) in the note's language.\n"
      "Return one item per note, with the same id.")


def eligible(vault: Path, stem: str, allowed: list[str]) -> bool:
    p = vault / "Inbox" / f"{stem}.md"
    if not p.exists():
        return False
    meta, _ = frontmatter.read(p)
    if str(meta.get("private", "")).lower() == "strict":
        return False
    return str(meta.get("kind", "thought")) in allowed


def _schema(names: list[str]) -> dict:
    return {
        "type": "object",
        "properties": {"items": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "id": {"type": "string"},
                "reason": {"type": "string"},
                "subjects": {"type": "array", "items": {"type": "string", "enum": names}},
                "new_subject_name": {"type": "string"},
                "new_subject_type": {"type": "string", "enum": [""] + sorted(TYPES)},
                "new_subject_description": {"type": "string"},
                "confidence": {"type": "number"},
                "summary": {"type": "string"},
                "category": {"type": "string"},
            },
            "required": ["id", "reason", "subjects", "new_subject_name", "new_subject_type",
                         "new_subject_description", "confidence", "summary", "category"],
        }}},
        "required": ["items"],
    }


def run_batch(vault: Path, queue: dict, cfg: dict, only: list[str] | None = None,
              call=None) -> tuple[int, int]:
    """Returns (#items sent, #proposals changed). Raises ClaudeError on failure."""
    call = call or claude_json
    allowed = list(cfg["privacy"]["claude_allowed_kinds"])
    stems = [s for s in (only or sorted(queue)) if s in queue and eligible(vault, s, allowed)
             and queue[s].get("by") != "claude"]
    if not stems:
        return 0, 0
    hubs = load_hubs(vault, routable_only=True)
    names = [h.name for h in hubs]
    subjects_txt = "\n".join(f'- "{h.name}" [{h.type}]: {h.description}' for h in hubs)
    model = cfg.get("claude", {}).get("model", "sonnet")
    sent = changed = 0
    for i in range(0, len(stems), BATCH_SIZE):
        chunk = stems[i:i + BATCH_SIZE]
        notes = []
        for s in chunk:
            _, body = frontmatter.read(vault / "Inbox" / f"{s}.md")
            local = queue[s]["proposal"]
            guess = ", ".join(local["subjects"]) or (local.get("new_subject") or {}).get("name", "?")
            notes.append(f'<note id="{s}" local_guess="{guess}">\n{body.strip()[:1500]}\n</note>')
        prompt = f"Existing subjects:\n{subjects_txt}\n\nNotes:\n" + "\n\n".join(notes)
        out = call(SYSTEM, prompt, _schema(names), model=model)
        for item in out.get("items", []):
            s = item.get("id")
            if s not in queue:
                continue
            subs = [x for x in dict.fromkeys(item.get("subjects") or []) if x in names][:MAX_SUBJECTS]
            new = None
            nn = str(item.get("new_subject_name") or "").strip()
            if not subs and nn:
                if nn in names:
                    subs = [nn]
                else:
                    t = item.get("new_subject_type") or "topic"
                    new = {"name": nn, "type": t if t in TYPES else "topic",
                           "description": str(item.get("new_subject_description") or "")}
            try:
                conf = max(0.0, min(1.0, float(item.get("confidence", 0))))
            except (TypeError, ValueError):
                conf = 0.0
            before = queue[s]["proposal"]
            p = Proposal(subjects=subs, confidence=conf if (subs or new) else 0.0,
                         reason=str(item.get("reason", "")).strip(), new_subject=new,
                         shortlist=before.get("shortlist", []),
                         category=str(item.get("category") or "").strip()[:40])
            if p.subjects != before["subjects"] or p.new_subject != before.get("new_subject"):
                changed += 1
            queue[s] = {**queue[s], "proposal": p.to_dict(), "local": before, "by": "claude",
                        "summary": str(item.get("summary", "")).strip()}
        sent += len(chunk)
    log.info("claude batch: %d sent, %d changed", sent, changed)
    return sent, changed


def due(state: dict, cfg: dict, now) -> bool:
    if state.get("claude_batch_date") == now.date().isoformat():
        return False
    after = str(cfg["schedule"].get("claude_batch_after", "18:00"))
    h, m = (int(x) for x in after.split(":"))
    if (now.hour, now.minute) < (h, m):
        return False
    last_fail = state.get("claude_batch_failed_at")
    if last_fail:
        from datetime import datetime
        if (now - datetime.fromisoformat(last_fail)).total_seconds() < 3600:
            return False  # retry at most hourly after a failure
    return True


__all__ = ["run_batch", "due", "eligible", "ClaudeError"]
