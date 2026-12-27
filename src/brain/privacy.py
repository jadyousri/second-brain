"""Privacy review: find sensitive notes with the LOCAL model and propose `private: strict`.

- A local model (never Claude) reads each note once and says whether it is sensitive: health,
  money, relationships, identity documents, credentials, intimate. Obvious secrets (password,
  IBAN, card number…) are flagged by rule, without any model.
- Flagged notes are listed in System/Privacy review.md (System/ is never indexed nor served by
  MCP). Tick a line → the note gets `private: strict`. Tick with `→ public` at the end → it stays
  as it is and is not proposed again (unless its text changes).
- Until the owner decides, a flagged note is treated as private for every cloud call
  (`cloud_ok`), so nothing sensitive reaches Claude while it waits for a tick.

Ledger: .brain/privacy.json  {stem: {hash, sensitive, category, reason, status}}
status: clear | proposed | accepted | declined
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from pathlib import Path

from . import frontmatter
from .vault import auto_block, update_auto_block, write_new

log = logging.getLogger("brain")

REVIEW = Path("System") / "Privacy review.md"
CATEGORIES = ["health", "money", "relationships", "identity", "credentials", "intimate", "none"]
SCHEMA = {
    "type": "object",
    "properties": {
        "reason": {"type": "string"},
        "category": {"type": "string", "enum": CATEGORIES},
        "sensitive": {"type": "boolean"},
    },
    "required": ["reason", "category", "sensitive"],
}
SYSTEM = """You protect the privacy of someone's personal notes (French or English).
Is this note SENSITIVE, i.e. something they would not want a cloud AI to read?
Sensitive: health (illness, therapy, medication), money (salary, debts, account details),
relationships (feelings about named people, conflicts, family matters), identity (ID or passport
numbers, address, social security), credentials (passwords, codes, keys), intimate (sexuality,
private diary). NOT sensitive: ideas, course notes, plans, shopping lists, film lists, public facts.
When unsure: not sensitive. reason: max 10 words, in the note's language."""
_MARKER = re.compile(r"<!-- auto:(start|end)[^>]*-->")


def _ledger_path(vault: Path) -> Path:
    return vault / ".brain" / "privacy.json"


def load(vault: Path) -> dict:
    p = _ledger_path(vault)
    return json.loads(p.read_text()) if p.exists() else {}


def save(vault: Path, d: dict) -> None:
    """Writes only when the content changes (an idle run must not create a commit)."""
    p = _ledger_path(vault)
    text = json.dumps(d, indent=2, ensure_ascii=False)
    if not d and not p.exists() or p.exists() and p.read_text() == text:
        return
    p.write_text(text)


def _notes(vault: Path) -> list[Path]:
    return sorted((vault / "Inbox").glob("*.md")) + sorted((vault / "Notes").rglob("*.md"))


def _hash(body: str) -> str:
    return hashlib.sha256(body.encode()).hexdigest()[:16]


def flagged(vault: Path) -> set[str]:
    """Notes waiting for the owner's decision (file names AND content hashes, so a note that was
    filed and renamed meanwhile is still recognised): treated as private for the cloud."""
    out = set()
    for s, e in load(vault).items():
        if e.get("status") == "proposed":
            out |= {s, "#" + e.get("hash", "")}
    return out


def _text_hash(path: Path) -> str:
    _, body = frontmatter.read(path)
    return _hash(_MARKER.sub("", body).strip())


def cloud_ok(vault: Path, path: Path, meta: dict | None = None, allowed: list[str] | None = None,
             waiting: set[str] | None = None) -> bool:
    """May this note be sent to a cloud model? The one check every cloud call uses."""
    from .config import load_config

    meta = meta if meta is not None else frontmatter.read(path)[0]
    if frontmatter.is_private(meta):
        return False
    allowed = allowed if allowed is not None else load_config(vault)["privacy"]["claude_allowed_kinds"]
    if str(meta.get("kind", "thought")) not in allowed:
        return False
    waiting = waiting if waiting is not None else flagged(vault)
    return path.stem not in waiting and "#" + _text_hash(path) not in waiting


def scan(vault: Path, llm, limit: int = 20) -> int:
    """Review new or changed notes with the local model. Returns how many were flagged."""
    from .applenotes import SENSITIVE

    ledger = load(vault)
    by_hash = {e.get("hash"): e for e in ledger.values() if e.get("hash")}
    done = flagged_now = 0
    for p in _notes(vault):
        if done >= limit:
            break
        meta, body = frontmatter.read(p)
        if frontmatter.is_private(meta):
            continue
        text = _MARKER.sub("", body).strip()
        h = _hash(text)
        e = ledger.get(p.stem)
        if e and e.get("hash") == h:
            continue
        if e is None and h in by_hash:  # same text under a new name (filed, renamed): keep the verdict
            ledger[p.stem] = dict(by_hash[h])
            continue
        if not text:
            ledger[p.stem] = {"hash": h, "sensitive": False, "status": "clear"}
            continue
        if SENSITIVE.search(text):
            out = {"sensitive": True, "category": "credentials", "reason": "secret pattern (rule)"}
        elif llm is None:
            continue  # no local model now: try next run (never falls back to the cloud)
        else:
            try:
                out = llm.chat_json(SYSTEM, text[:2000], SCHEMA)
                done += 1
            except Exception as ex:
                log.warning("privacy scan failed for a note: %s", ex)
                continue
        sensitive = bool(out.get("sensitive")) and out.get("category") != "none"
        status = "proposed" if sensitive else "clear"
        if e and e.get("status") == "declined" and sensitive:
            status = "proposed"  # text changed since it was kept public: ask again
        ledger[p.stem] = {"hash": h, "sensitive": sensitive, "category": out.get("category", ""),
                          "reason": str(out.get("reason", ""))[:80], "status": status}
        flagged_now += sensitive
    save(vault, ledger)
    return flagged_now


HEADER = ("Notes a local model found sensitive. **Tick** a line to make the note `private: strict` "
          "(never sent to Claude, never shown on generated pages). To keep it as it is, add "
          "`→ public` at the end of the line, then tick. Until you decide, these notes are already "
          "kept away from Claude.")


def render(vault: Path) -> None:
    ledger = load(vault)
    by_stem = {p.stem: p for p in _notes(vault)}
    lines = [f"## 🔒 To review ({sum(e.get('status') == 'proposed' for e in ledger.values())})", "",
             HEADER, ""]
    for stem, e in sorted(ledger.items()):
        if e.get("status") != "proposed" or stem not in by_stem:
            continue
        lines.append(f"- [ ] {frontmatter.link(by_stem[stem])} · {e.get('category', '')} · _{e.get('reason', '')}_")
    p = vault / REVIEW
    if not p.exists():
        write_new(p, "# Privacy review\n\n" + auto_block("privacy", "") + "\n")
    update_auto_block(p, "privacy", "\n".join(lines))


def harvest(vault: Path) -> tuple[int, int]:
    """Apply ticked lines. Returns (#made private, #kept public)."""
    p = vault / REVIEW
    if not p.exists():
        return 0, 0
    ledger = load(vault)
    by_stem = {q.stem: q for q in _notes(vault)}
    private = public = 0
    for line in p.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^\s*- \[[xX]\] \[\[([^\]|#]+)", line)
        if not m or m.group(1) not in ledger or ledger[m.group(1)].get("status") != "proposed":
            continue
        stem = m.group(1)
        if re.search(r"→\s*public\b", line, re.IGNORECASE):
            ledger[stem]["status"] = "declined"
            public += 1
        elif stem in by_stem:
            frontmatter.set_keys(by_stem[stem], private="strict")
            ledger[stem]["status"] = "accepted"
            private += 1
    save(vault, ledger)
    return private, public
