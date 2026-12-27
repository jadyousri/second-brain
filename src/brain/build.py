"""`/build`: turn a project subject into code, in its existing repo if there is one.

Deterministic helpers used by the /build skill (Claude does the judgement work: the SPEC and
the code). Rules:
- an existing repo is never recreated: it is found (hub `repos:`, a local clone, or a GitHub
  repo with a matching name), updated with `git pull`, and changed on a NEW branch;
- changes reach `main` only through a pull request the user merges themselves;
- a new repo is created only when the user asks, private unless they say public;
- the context given to Claude excludes `private: strict` notes and kinds not allowed in config.
"""

from __future__ import annotations

import json
import re
import subprocess
from datetime import date
from pathlib import Path

from . import frontmatter
from .config import load_config
from .hublog import collect
from .subjects import find_hub

from .config import projects_dir as _projects_dir

PROJECTS_DIR = _projects_dir()
CONTEXT_CHARS = 20000


def _run(*args: str, cwd: Path | None = None, timeout: int = 120) -> str:
    return subprocess.run(list(args), cwd=cwd, check=True, capture_output=True, text=True,
                          timeout=timeout).stdout.strip()


def slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:40] or "build"


def _hub(vault: Path, project: str) -> Path:
    hub = find_hub(vault, project)
    if hub is None:
        from .repos import _hub as fuzzy
        hub = fuzzy(vault, project)
    if hub is None:
        raise SystemExit(f"No subject named {project!r}. Try `brain search {project}`.")
    return hub


# ── which repo? ───────────────────────────────────────────────────────────
def local_clones(root: Path | None = None, depth: int = 3) -> dict[str, list[Path]]:
    """owner/name -> local folders (a repo can be cloned twice), up to `depth` levels below root."""
    root = root or PROJECTS_DIR
    found: dict[str, list[Path]] = {}

    def visit(d: Path, level: int):
        if (d / ".git").exists():
            try:
                url = _run("git", "-C", str(d), "remote", "get-url", "origin", timeout=10)
            except subprocess.CalledProcessError:
                return
            m = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?$", url)
            if m:
                found.setdefault(m.group(1), []).append(d)
            return
        if level < depth:
            for c in sorted(p for p in d.iterdir() if p.is_dir() and not p.name.startswith(".")):
                visit(c, level + 1)

    if root.exists():
        visit(root, 0)
    return found


def resolve(vault: Path, project: str) -> dict:
    """Where the code lives: linked repos, their local clones, and name-based candidates."""
    hub = _hub(vault, project)
    meta, _ = frontmatter.read(hub)
    repos = [str(r) for r in (meta.get("repos") or [])]
    clones = local_clones()
    out = {"hub": hub.stem, "linked_repos": [{"repo": r, "local": [str(p) for p in clones.get(r, [])]}
                                             for r in repos]}
    if not repos:
        key = slug(hub.stem).replace("-", "")
        out["candidates"] = [{"repo": r, "local": [str(p) for p in ps]} for r, ps in clones.items()
                             if key and key in slug(r.split("/")[-1]).replace("-", "")]
        folder = PROJECTS_DIR / hub.stem
        out["existing_folder"] = str(folder) if folder.exists() else None
    return out


# ── context for the SPEC ──────────────────────────────────────────────────
def context(vault: Path, project: str) -> str:
    """The hub + its linked notes as Markdown, privacy-filtered, newest first."""
    hub = _hub(vault, project)
    from .privacy import cloud_ok, flagged
    from .vault import strip_derived

    allowed = load_config(vault)["privacy"]["claude_allowed_kinds"]
    waiting = flagged(vault)
    # the page's generated list is left out: notes are added below, one by one, if allowed
    parts = [f"# Subject: {hub.stem}\n\n{strip_derived(hub.read_text(encoding='utf-8'))}"]
    skipped = 0
    for d, p in sorted(collect(vault, include_private=True).get(hub.stem, []), key=lambda x: x[0], reverse=True):
        meta, body = frontmatter.read(p)
        if not cloud_ok(vault, p, meta, allowed, waiting):
            skipped += 1
            continue
        parts.append(f"## Note [[{p.stem}]] ({d.isoformat()})\n\n{body.strip()}")
    text = "\n\n---\n\n".join(parts)
    if len(text) > CONTEXT_CHARS:
        text = text[:CONTEXT_CHARS] + "\n\n[… truncated: older notes omitted]"
    if skipped:
        text += f"\n\n[{skipped} private or non-shareable note(s) left out]"
    return text


# ── preparing the workspace ───────────────────────────────────────────────
def prepare(repo: str | None, task: str, local: str | None = None, new: str | None = None) -> dict:
    """Existing repo: clone or update, then create a new branch. New project: create a local
    folder with git (no GitHub repo yet)."""
    branch = f"brain/{date.today():%Y%m%d}-{slug(task)}"
    if new:
        folder = PROJECTS_DIR / new
        if folder.exists() and any(folder.iterdir()):
            raise SystemExit(f"{folder} already exists and is not empty: use it as the repo instead.")
        folder.mkdir(parents=True, exist_ok=True)
        _run("git", "init", "-q", "-b", "main", cwd=folder)
        return {"folder": str(folder), "branch": "main", "repo": None, "new": True}
    assert repo, "repo or new is required"
    clones = local_clones().get(repo, [])
    if local:
        folder = Path(local)
    elif len(clones) > 1:
        raise SystemExit(f"{repo} is cloned in several folders: {', '.join(map(str, clones))}. "
                         "Ask the user which one, then pass --local.")
    else:
        folder = clones[0] if clones else None
    if folder is None:
        folder = PROJECTS_DIR / repo.split("/")[-1]
        if folder.exists():
            raise SystemExit(f"{folder} exists but is not a clone of {repo}: tell me which folder to use.")
        _run("gh", "repo", "clone", repo, str(folder), timeout=600)
    if _run("git", "status", "--porcelain", cwd=folder):
        raise SystemExit(f"{folder} has uncommitted changes: commit or stash them first (I won't touch them).")
    _run("git", "fetch", "-q", "origin", cwd=folder, timeout=300)
    try:
        _run("git", "remote", "set-head", "origin", "--auto", cwd=folder, timeout=60)
        default = _run("git", "rev-parse", "--abbrev-ref", "origin/HEAD", cwd=folder).split("/", 1)[1]
    except (subprocess.CalledProcessError, IndexError):
        default = "main"
    _run("git", "checkout", "-q", default, cwd=folder)
    _run("git", "pull", "-q", "--ff-only", "origin", default, cwd=folder, timeout=300)
    _run("git", "checkout", "-q", "-b", branch, cwd=folder)
    return {"folder": str(folder), "branch": branch, "base": default, "repo": repo, "new": False}


# ── linking back to the hub ───────────────────────────────────────────────
def _builds_path(vault: Path) -> Path:
    return vault / ".brain" / "builds.json"


def load_builds(vault: Path) -> dict:
    p = _builds_path(vault)
    return json.loads(p.read_text()) if p.exists() else {}


def link(vault: Path, project: str, repo: str | None, title: str, pr: str | None = None,
         folder: str | None = None) -> None:
    """Record the build on the hub: repo in `repos:`, the build in the page's Code section."""
    hub = _hub(vault, project)
    if repo:
        meta, _ = frontmatter.read(hub)
        repos = [str(r) for r in (meta.get("repos") or [])]
        if repo not in repos:
            frontmatter.set_keys(hub, repos=repos + [repo])
    builds = load_builds(vault)
    builds.setdefault(hub.stem, []).insert(0, {"on": date.today().isoformat(), "title": title,
                                               "pr": pr, "repo": repo, "folder": folder})
    _builds_path(vault).write_text(json.dumps(builds, indent=2, ensure_ascii=False))
    from .hublog import refresh
    refresh(vault)
