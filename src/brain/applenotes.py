"""Apple Notes connector (local, read-only on Apple's side).

- Ongoing: notes in one dedicated Apple Notes folder are copied to Inbox/.
  The copy's text lives in an `apple-note` auto block, so later edits in Apple
  Notes update it while anything you add around it in Obsidian is kept.
- One-time import: the local LLM triages old notes into a review checklist
  (System/Apple Notes import.md); ticked ones are imported a few per day.

Apple Notes itself is never modified, except creating the dedicated folder.
Notes are read through JXA (JavaScript for Automation), Apple's official API.
"""

from __future__ import annotations

import hashlib
import html
import json
import logging
import re
import subprocess
from dataclasses import dataclass
from datetime import date, datetime
from html.parser import HTMLParser
from pathlib import Path

from . import frontmatter
from .capture import slugify
from .vault import auto_block, get_auto_block, update_auto_block, write_new

log = logging.getLogger("brain")

REVIEW_NOTE = Path("System") / "Apple Notes import.md"
READY_LINE = "- [x] **Ready: import the ticked notes below** (20 per day)"

# ── reading Apple Notes ───────────────────────────────────────────────────
_JXA = r"""
function run(argv) {
  const wanted = argv[0] || "";
  const Notes = Application("Notes");
  const out = [];
  Notes.accounts().forEach(function (a) {
    a.folders().forEach(function (f) {
      const fname = f.name();
      if (fname === "Recently Deleted") return;
      if (wanted && fname !== wanted) return;
      const ns = f.notes;
      const ids = ns.id(), names = ns.name(), cd = ns.creationDate(),
            md = ns.modificationDate(), locked = ns.passwordProtected();
      for (let i = 0; i < ids.length; i++) {
        let body = "";
        if (!locked[i]) { try { body = Notes.notes.byId(ids[i]).body(); } catch (e) {} }
        out.push({id: ids[i], name: names[i], folder: fname, account: a.name(),
                  created: cd[i].toISOString(), modified: md[i].toISOString(),
                  locked: locked[i], body: body});
      }
    });
  });
  return JSON.stringify(out);
}
"""

_ENSURE_FOLDER = r"""
function run(argv) {
  const Notes = Application("Notes");
  const acc = Notes.accounts.byName("iCloud");
  if (acc.folders.whose({name: argv[0]}).length === 0) {
    Notes.make({new: "folder", withProperties: {name: argv[0]}, at: acc});
    return "created";
  }
  return "exists";
}
"""


class NotesAccessError(RuntimeError):
    pass


def _jxa(script: str, *args: str, timeout: float = 600) -> str:
    r = subprocess.run(["osascript", "-l", "JavaScript", "-e", script, *args],
                       capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        msg = r.stderr.strip()
        if "-1743" in msg or "not allowed" in msg.lower():
            msg = ("macOS blocked access to Notes: System Settings → Privacy & Security → "
                   "Automation → allow Notes for the app running `brain`")
        raise NotesAccessError(msg)
    return r.stdout


def notes_running() -> bool:
    r = subprocess.run(["pgrep", "-x", "Notes"], capture_output=True)
    return r.returncode == 0


@dataclass
class AppleNote:
    id: str
    name: str
    folder: str
    created: datetime
    modified: datetime
    locked: bool
    text: str

    @property
    def key(self) -> str:
        return hashlib.sha1(self.id.encode()).hexdigest()[:10]

    @property
    def hash(self) -> str:
        return hashlib.sha256(self.text.encode()).hexdigest()


def _parse_dt(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone()


def read_notes(folder: str = "") -> list[AppleNote]:
    raw = json.loads(_jxa(_JXA, folder) or "[]")
    return [
        AppleNote(n["id"], n["name"], n["folder"], _parse_dt(n["created"]),
                  _parse_dt(n["modified"]), bool(n["locked"]), html_to_text(n["body"]))
        for n in raw
    ]


def ensure_folder(name: str) -> str:
    return _jxa(_ENSURE_FOLDER, name).strip()


# ── HTML → plain Markdown-ish text ────────────────────────────────────────
class _ToText(HTMLParser):
    BLOCK = {"div", "p", "h1", "h2", "h3", "h4", "tr", "ul", "ol", "blockquote"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("style", "script"):
            self.skip += 1
        elif tag == "br":
            self.out.append("\n")
        elif tag == "li":
            self.out.append("\n- ")
        elif tag in ("h1", "h2", "h3"):
            self.out.append("\n" + "#" * int(tag[1]) + " ")
        elif tag in ("img", "object"):
            self.out.append("[image]")
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in ("style", "script"):
            self.skip = max(0, self.skip - 1)
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def html_to_text(body: str) -> str:
    p = _ToText()
    p.feed(body or "")
    text = html.unescape("".join(p.out)).replace("\xa0", " ")
    text = "\n".join(line.rstrip() for line in text.splitlines())
    return re.sub(r"\n{3,}", "\n\n", text).strip()


# ── ledger: which Apple note became which vault file ──────────────────────
def _ledger_path(vault: Path) -> Path:
    return vault / ".brain" / "applenotes.json"


def load_ledger(vault: Path) -> dict:
    p = _ledger_path(vault)
    return json.loads(p.read_text()) if p.exists() else {}


def save_ledger(vault: Path, ledger: dict) -> None:
    _ledger_path(vault).write_text(json.dumps(ledger, indent=2, ensure_ascii=False))


def _find_copy(vault: Path, apple_id: str) -> Path | None:
    for d in ("Inbox", "Notes", "Archive"):
        root = vault / d
        if not root.exists():
            continue
        for p in root.rglob("*.md"):
            with p.open(encoding="utf-8") as f:
                head = f.read(800)
            if apple_id in head and frontmatter.split(head + "\n")[0].get("apple_id") == apple_id:
                return p
    return None


def write_copy(vault: Path, n: AppleNote, source: str) -> Path:
    meta = {
        "created": n.created.isoformat(timespec="seconds"),
        "source": source,
        "kind": "thought",
        "status": "inbox",
        "apple_id": n.id,
        "apple_folder": n.folder,
    }
    body = f"\n# {n.name}\n\n" + auto_block("apple-note", n.text) + "\n"
    name = f"{n.created:%Y-%m-%d-%H%M%S}-{slugify(n.name)}.md"
    return write_new(vault / "Inbox" / name, frontmatter.join(meta, body))


def sync_folder(vault: Path, notes: list[AppleNote], ledger: dict) -> tuple[int, int]:
    """Copy new notes of the dedicated folder; refresh copies of edited ones."""
    new = updated = 0
    for n in notes:
        if n.locked or not n.text.strip():
            continue
        entry = ledger.get(n.id)
        if entry is None:
            p = write_copy(vault, n, "apple-notes")
            ledger[n.id] = {"hash": n.hash, "file": p.name, "via": "folder"}
            new += 1
        elif entry["hash"] != n.hash:
            p = _find_copy(vault, n.id)
            if p and update_auto_block(p, "apple-note", n.text):
                entry["hash"] = n.hash
                updated += 1
            elif p:
                log.warning("apple-note block missing in %s; not updated", p.name)
    return new, updated


# ── one-time import of old notes: triage + review checklist ───────────────
SENSITIVE = re.compile(
    r"(mot de passe|password|passwd|\bmdp\b|\bpwd\b|code pin|\bpin\b|\biban\b|\bbic\b|\bcvv\b|"
    r"\bpuk\b|identifiant|login\s*:|\b(?:\d{4}[ -]?){3}\d{4}\b|seed phrase|2fa|otp)",
    re.IGNORECASE,
)

TRIAGE_SYSTEM = """You help import old phone notes into a personal second brain.
Decide if one note is worth keeping long-term. Answer only that question.
Keep: ideas, projects, plans, learning/course notes, reflections, goals, useful references.
Skip: shopping/to-do lists clearly done or outdated, one-off reminders, empty or meaningless notes.
reason: one short sentence in the note's language."""

TRIAGE_SCHEMA = {
    "type": "object",
    "properties": {
        "reason": {"type": "string"},
        "category": {"type": "string", "enum": [
            "idea", "project", "learning", "plan", "reflection", "reference",
            "list", "reminder", "empty", "other"]},
        "keep": {"type": "boolean"},
    },
    "required": ["reason", "category", "keep"],
}


def triage(notes: list[AppleNote], llm, progress=None, work_terms: list[str] = ()) -> dict:
    """Returns {key: {name, created, decision, category, reason}} (no note text stored)."""
    results = {}
    for i, n in enumerate(notes):
        base = {"name": n.name, "created": n.created.date().isoformat(), "id": n.id}
        if n.locked:
            results[n.key] = {**base, "decision": "never", "category": "locked",
                              "reason": "locked note (not readable)"}
        elif len(n.text.strip()) < 15:
            results[n.key] = {**base, "decision": "skip", "category": "empty", "reason": "(almost) empty"}
        elif SENSITIVE.search(n.text) or SENSITIVE.search(n.name):
            results[n.key] = {**base, "decision": "never", "category": "sensitive",
                              "reason": "looks like credentials/codes (rule)"}
        elif (term := _work_hit(n, work_terms)):
            results[n.key] = {**base, "decision": "never", "category": "work",
                              "reason": f"mentions employer term (rule): {term}"}
        else:
            r = llm.chat_json(TRIAGE_SYSTEM, f"Title: {n.name}\n\n{n.text[:2500]}", TRIAGE_SCHEMA)
            cat = r.get("category", "other")
            decision = "keep" if r.get("keep") else "skip"
            results[n.key] = {**base, "decision": decision, "category": cat,
                              "reason": str(r.get("reason", "")).strip()}
        if progress:
            progress(i + 1, len(notes))
    return results


def _work_hit(n: AppleNote, terms) -> str | None:
    hay = f"{n.name}\n{n.text}".lower()
    for t in terms:
        if re.search(rf"(?<!\w){re.escape(t.lower())}(?!\w)", hay):
            return t
    return None


def render_review(results: dict) -> str:
    def line(k, r, box):
        return f"- [{box}] {r['name'].strip() or '(untitled)'} · {r['created']} · {r['category']}: _{r['reason']}_ · `{k}`"

    order = sorted(results.items(), key=lambda kv: kv[1]["created"], reverse=True)
    keep = [line(k, r, "x") for k, r in order if r["decision"] == "keep"]
    skip = [line(k, r, " ") for k, r in order if r["decision"] == "skip"]
    never = [f"- {r['name'].strip() or '(untitled)'} · {r['created']} · {r['category']}"
             for _, r in order if r["decision"] == "never"]
    parts = [
        "# Apple Notes import",
        "",
        "Ticked notes are imported into `Inbox/` (20 per day) and then routed like any capture.",
        "Untick what you don't want, tick what you do. The local model made the first pass.",
        "When you're done, tick this box. Nothing is imported before:",
        "",
        READY_LINE.replace("[x]", "[ ]"),
        "",
        f"## Suggested: keep ({len(keep)})", *keep, "",
        f"## Suggested: skip ({len(skip)})", *skip, "",
        f"## Never imported: sensitive, work or locked ({len(never)})",
        "_No checkbox on purpose. If one is wrongly here, copy it into the vault by hand._",
        *never, "",
    ]
    return "\n".join(parts)


_TICK = re.compile(r"^- \[[xX]\] .*`([0-9a-f]{10})`\s*$")


def ticked_keys(vault: Path) -> list[str]:
    p = vault / REVIEW_NOTE
    if not p.exists():
        return []
    text = p.read_text(encoding="utf-8")
    if READY_LINE not in text and READY_LINE.replace("[x]", "[X]") not in text:
        return []
    return [m.group(1) for l in p.read_text(encoding="utf-8").splitlines() if (m := _TICK.match(l))]


def import_batch(vault: Path, notes_by_key: dict[str, AppleNote], ledger: dict,
                 limit: int, today: date) -> int:
    """Import up to `limit` ticked notes not imported yet."""
    done = 0
    for k in ticked_keys(vault):
        if done >= limit:
            break
        n = notes_by_key.get(k)
        if n is None or n.id in ledger:
            continue
        p = write_copy(vault, n, "apple-notes-import")
        ledger[n.id] = {"hash": n.hash, "file": p.name, "via": "import", "at": today.isoformat()}
        done += 1
    return done


def pending_import(vault: Path, ledger: dict, notes_by_key: dict[str, AppleNote]) -> int:
    return sum(1 for k in ticked_keys(vault) if k in notes_by_key and notes_by_key[k].id not in ledger)
