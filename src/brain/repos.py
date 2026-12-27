"""Link existing GitHub repos to project hubs (needed by /build to update a repo, not recreate it).

`brain repos` lists the user's repos with `gh`, proposes the closest subject for each (local
embeddings over the repo name + description only) and writes a checklist:
System/GitHub repos.md. The user ticks or fixes lines in Obsidian; the next run applies them by
adding the repo to the hub's `repos:` frontmatter list (body untouched).
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from . import frontmatter
from .hubs import Hub, hub_vectors, load_hubs
from .llm import cosine
from .subjects import find_hub
from .vault import update_auto_block

REVIEW = Path("System") / "GitHub repos.md"
SYSTEM_REPOS = {"second-brain", "second-brain-vault"}  # this system's own repos
MIN_SCORE = 0.45  # below this the proposal is left as "?" for the user to fill in
LINE_RE = re.compile(r"^- \[(?P<tick>[ xX])\] `(?P<repo>[\w.-]+/[\w.-]+)` → (?P<target>.+?)\s*(?:·.*)?$")
LINK_RE = re.compile(r"\[\[([^\]|#]+)")


@dataclass
class Repo:
    full_name: str  # owner/name
    description: str
    private: bool
    pushed: str
    language: str

    @property
    def name(self) -> str:
        return self.full_name.split("/", 1)[1]

    def text(self) -> str:
        words = re.sub(r"[-_.]+", " ", self.name)
        words = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", words)
        return f"{words}. {self.description}".strip()


def list_repos(limit: int = 300) -> list[Repo]:
    fields = "nameWithOwner,description,isPrivate,isFork,pushedAt,primaryLanguage"
    out = subprocess.run(["gh", "repo", "list", "--limit", str(limit), "--json", fields],
                         check=True, capture_output=True, text=True, timeout=60).stdout
    login = subprocess.run(["gh", "api", "user", "--jq", ".login"], check=True,
                           capture_output=True, text=True, timeout=30).stdout.strip()
    repos = []
    for r in json.loads(out):
        name = r["nameWithOwner"].split("/", 1)[1]
        if r["isFork"] or name in SYSTEM_REPOS or name.lower() == login.lower():
            continue  # forks, this system, and the GitHub profile repo
        repos.append(Repo(r["nameWithOwner"], r.get("description") or "", r["isPrivate"],
                          (r.get("pushedAt") or "")[:10], (r.get("primaryLanguage") or {}).get("name", "")))
    return repos


def linked(vault: Path) -> dict[str, str]:
    """repo full name -> hub name, from hubs' `repos:` frontmatter."""
    out = {}
    for h in load_hubs(vault, include_archived=True):
        meta, _ = frontmatter.read(h.path)
        for r in meta.get("repos") or []:
            out[str(r)] = h.name
    return out


def _literal(repo: Repo, hubs: list[Hub]) -> Hub | None:
    """A hub whose name or alias appears in the repo name (e.g. plantly-app → 'Plantly App')."""
    norm = re.sub(r"[^a-z0-9]", "", repo.name.lower())
    best = None
    for h in hubs:
        for label in [h.name, *h.aliases]:
            key = re.sub(r"[^a-z0-9]", "", label.lower())
            if len(key) >= 4 and key in norm and (best is None or len(key) > best[0]):
                best = (len(key), h)
    return best[1] if best else None


def propose(repos: list[Repo], hubs: list[Hub], llm, model_id: str, vault: Path) -> dict[str, tuple[str, float]]:
    """repo -> (hub name or '?', score). Literal name hits win; else embedding similarity."""
    candidates = [h for h in hubs if h.type in ("project", "business", "course", "topic", "area")]
    vecs = hub_vectors(vault, candidates, llm, model_id) if llm else {}
    qv = llm.embed([r.text() for r in repos], kind="query") if llm and repos else []
    out = {}
    for i, r in enumerate(repos):
        hit = _literal(r, candidates)
        if hit:
            out[r.full_name] = (hit.name, 1.0)
            continue
        if not qv:
            out[r.full_name] = ("?", 0.0)
            continue
        name, score = max(((h.name, cosine(qv[i], vecs[h.name])) for h in candidates),
                          key=lambda x: x[1], default=("?", 0.0))
        out[r.full_name] = (name if score >= MIN_SCORE else "?", score)
    return out


def render(repos: list[Repo], proposals: dict, done: dict[str, str]) -> str:
    lines = ["Tick each correct line. If the subject is wrong or `?`, replace it with the right",
             "subject name, e.g. `→ [[Plantly]]`, then tick. Applied at the next run (≤ 15 min).",
             "Leave a line unticked to skip that repo.", ""]
    for r in sorted(repos, key=lambda r: r.pushed, reverse=True):
        meta = f"· {'private' if r.private else 'public'} · {r.language or '-'} · {r.pushed}"
        if r.full_name in done:
            lines.append(f"- ✓ `{r.full_name}` → [[{done[r.full_name]}]] {meta}")
            continue
        hub, score = proposals.get(r.full_name, ("?", 0.0))
        target = f"[[{hub}]]" if hub != "?" else "?"
        guess = "" if hub == "?" else f" · match {score:.0%}"
        lines.append(f"- [ ] `{r.full_name}` → {target} {meta}{guess}")
    return "\n".join(lines)


def write_review(vault: Path, body: str) -> Path:
    p = vault / REVIEW
    if not p.exists():
        p.write_text("# GitHub repos → projects\n\n<!-- auto:start repos -->\n<!-- auto:end repos -->\n",
                     encoding="utf-8")
    update_auto_block(p, "repos", body)
    return p


def _hub(vault: Path, name: str) -> Path | None:
    """Exact file name first, then case-insensitive name or alias (the user types names by hand)."""
    p = find_hub(vault, name)
    if p:
        return p
    low = name.lower()
    for h in load_hubs(vault, include_archived=True):
        if low == h.name.lower() or low in (a.lower() for a in h.aliases):
            return h.path
    return None


def harvest(vault: Path) -> list[tuple[str, str]]:
    """Apply ticked lines: add the repo to the hub's `repos:`; the line becomes '✓'."""
    p = vault / REVIEW
    if not p.exists():
        return []
    text = p.read_text(encoding="utf-8")
    applied, out = [], []
    for line in text.splitlines():
        m = LINE_RE.match(line)
        if m and m["tick"] in "xX":
            target = LINK_RE.search(m["target"])
            hub = _hub(vault, target.group(1).strip()) if target else None
            if hub is None:
                out.append(line.replace("- [x]", "- [ ]").replace("- [X]", "- [ ]")
                           + " · ⚠️ subject not found")
                continue
            meta, _ = frontmatter.read(hub)
            repos = [str(r) for r in (meta.get("repos") or [])]
            if m["repo"] not in repos:
                frontmatter.set_keys(hub, repos=repos + [m["repo"]])
            applied.append((m["repo"], hub.stem))
            line = line.replace(line[:5], "- ✓", 1).replace(m["target"], f"[[{hub.stem}]]", 1)
            line = re.sub(r" · match \d+%| · ⚠️ subject not found", "", line)
        out.append(line)
    if applied:
        p.write_text("\n".join(out) + ("\n" if text.endswith("\n") else ""), encoding="utf-8")
    return applied
