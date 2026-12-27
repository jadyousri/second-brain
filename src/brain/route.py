"""Routing: which subject(s) is a thought about?

Stage 1 (recall, cheap): embedding similarity thought ↔ hub profile, plus any
       hub whose name/alias appears literally in the text.
Stage 2 (precision): the local LLM sees the shortlist (with descriptions) and
       the names of all other subjects, and answers in strict JSON.
Stage 3 (trust): we keep only names that really exist; the confidence decides
       between auto-filing and asking (see filing.py).
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field

from .hubs import Hub
from .llm import LLM, cosine
from .subjects import TYPES

SHORTLIST = 5
MAX_SUBJECTS = 2
# A proposed new subject this close to an existing hub is replaced by that hub.
# Calibrated 2026-12-17: true merges scored 0.47-0.55, genuinely new subjects <= 0.33.
SIMILAR_NEW = 0.42

SYSTEM = """You file personal notes into a second brain. The owner writes in French and English.
Decide which subject(s) a note is about.

Steps:
1. reason: in one short sentence (in the note's language), say what the note is really about.
2. fits_existing: true only if an existing subject is clearly about that same thing.
   A vague link is NOT a fit: planning a trip is not "Budget & Banking" just because trips cost money.
   "Second Brain" is ONLY for notes about building or using this note-taking system itself,
   never for notes just because they are stored in it.
3. If fits_existing: subjects = usually exactly 1 subject. Add a 2nd ONLY if the note is
   equally about both. Never more than 2. Specific beats generic: a project/business/course
   beats a broad area or topic, so don't add the broad one on top of the specific one.
   Prefer a BROAD existing subject plus a category over a narrow new subject: films, books, quotes,
   games, languages -> "Culture"; food, style, wellness, personal development, errands -> "Lifestyle";
   things to buy or sell -> "Shopping & Wishlist"; marketing, sales, strategy -> "Entrepreneurship".
   If not: subjects = [] and propose new_subject_name: 1-3 words, BROAD and reusable for future notes
   ("Travel", not "Trip to Japan"; "Cooking", not "Tajine recipe"), plus type and a one-line description.
   Before proposing a new subject, check the existing ones again: if one already covers it
   (e.g. a job offer belongs to an existing career subject), use it instead.
4. If the note is too short, cryptic or meaningless to tell (a single word, a code, a test),
   return fits_existing false, subjects [] and new_subject_name "": the owner will decide.
   Never invent vague subjects like "Random Notes", "Misc" or "Divers".
5. confidence: how sure you are of the WHOLE decision (0.95 obvious, 0.7 probable, 0.4 unsure).
6. category: the sub-theme inside the subject, 1-3 words, reusing an existing one when it fits
   ("Movies" in Culture, "Marketing" in Entrepreneurship, "Cooking" in Lifestyle); "" if none.

Examples:
- "Bug sur le login de Plantly" -> fits_existing true, subjects ["Plantly"]
- "Film à voir: Dune 2" -> fits_existing true, subjects ["Culture"], category "Movies"
- "Apprendre le piano, 15 min par jour" -> fits_existing true, subjects ["Lifestyle"], category "Music"
- "Weekend à Lisbonne en mai avec les amis" -> fits_existing false, new subject "Travel" (area)
- "4219b" -> fits_existing false, subjects [], new_subject_name "" """

SCHEMA = {
    "type": "object",
    "properties": {
        "reason": {"type": "string"},
        "fits_existing": {"type": "boolean"},
        "subjects": {"type": "array", "items": {"type": "string"}},
        "new_subject_name": {"type": "string"},
        "new_subject_type": {"type": "string", "enum": [""] + sorted(TYPES)},
        "new_subject_description": {"type": "string"},
        "confidence": {"type": "number"},
        "category": {"type": "string"},
    },
    "required": ["reason", "fits_existing", "subjects", "new_subject_name", "new_subject_type",
                 "new_subject_description", "confidence", "category"],
}


def schema_for(hubs: list[Hub]) -> dict:
    """Constrain `subjects` to the exact existing names: no invented or mangled names."""
    schema = json.loads(json.dumps(SCHEMA))
    schema["properties"]["subjects"]["items"] = {"type": "string", "enum": [h.name for h in hubs]}
    return schema


@dataclass
class Proposal:
    subjects: list[str]
    confidence: float
    reason: str
    new_subject: dict | None = None  # {"name", "type", "description"}
    shortlist: list[str] = field(default_factory=list)
    category: str = ""  # sub-theme inside the subject (e.g. "Movies" in Culture)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Proposal":
        return cls(**d)


def _literal_hits(text: str, hubs: list[Hub]) -> list[Hub]:
    low = text.lower()
    hits = []
    for h in hubs:
        for term in [h.name, *h.aliases]:
            t = term.lower().strip()
            if len(t) >= 3 and re.search(rf"(?<!\w){re.escape(t)}(?!\w)", low):
                hits.append(h)
                break
    return hits


def shortlist(text: str, hubs: list[Hub], vectors: dict[str, list[float]], llm: LLM,
              k: int = SHORTLIST) -> list[Hub]:
    q = llm.embed([text], kind="query")[0]
    ranked = sorted(hubs, key=lambda h: -cosine(q, vectors[h.name]))
    out: list[Hub] = []
    for h in _literal_hits(text, hubs) + ranked:  # literal mentions first
        if h not in out:
            out.append(h)
    return out[: max(k, len(_literal_hits(text, hubs)))]


def _prompt(text: str, short: list[Hub], others: list[Hub]) -> str:
    lines = ["Shortlisted subjects:"]
    lines += [f'- "{h.name}" [{h.type}]: {h.description}' for h in short]
    if others:
        lines.append("Other existing subjects: " + "; ".join(f'"{h.name}"' for h in others))
    lines += ["", "Note:", '"""', text[:2000], '"""']
    return "\n".join(lines)


def _closest_hub(text: str, hubs: list[Hub], vectors: dict, llm: LLM) -> str | None:
    q = llm.embed([text], kind="query")[0]
    score, name = max((cosine(q, vectors[h.name]), h.name) for h in hubs)
    return name if score >= SIMILAR_NEW else None


def route(text: str, hubs: list[Hub], vectors: dict[str, list[float]], llm: LLM) -> Proposal:
    short = shortlist(text, hubs, vectors, llm)
    others = [h for h in hubs if h not in short]
    raw = llm.chat_json(SYSTEM, _prompt(text, short, others), schema_for(hubs))

    by_lower = {h.name.lower(): h.name for h in hubs}
    for h in hubs:  # accept aliases from the model too
        for a in h.aliases:
            by_lower.setdefault(a.lower(), h.name)
    subjects: list[str] = []
    picked = (raw.get("subjects") or []) if raw.get("fits_existing", True) else []
    for s in picked:
        name = by_lower.get(str(s).strip().strip("[]").lower())
        if name and name not in subjects:
            subjects.append(name)

    new = None
    new_name = str(raw.get("new_subject_name") or "").strip()
    if not subjects and new_name:
        if new_name.lower() in by_lower:  # model "invented" an existing one
            subjects = [by_lower[new_name.lower()]]
        else:
            new = {
                "name": new_name,
                "type": raw.get("new_subject_type") or "topic",
                "description": str(raw.get("new_subject_description") or ""),
            }
            close = _closest_hub(f"{new_name}: {new['description']}", hubs, vectors, llm)
            if close:
                subjects, new = [close], None
                raw["reason"] = f"{raw.get('reason', '')} (≈ existing subject, instead of new '{new_name}')"

    try:
        conf = max(0.0, min(1.0, float(raw.get("confidence", 0))))
    except (TypeError, ValueError):
        conf = 0.0
    if not subjects and not new:
        conf = 0.0
    return Proposal(subjects=subjects[:MAX_SUBJECTS], confidence=conf, reason=str(raw.get("reason", "")).strip(),
                    new_subject=new, shortlist=[h.name for h in short],
                    category=str(raw.get("category") or "").strip()[:40])
