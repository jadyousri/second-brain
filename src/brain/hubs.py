"""Load subject hubs as the router sees them, with cached embeddings."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import frontmatter
from .llm import LLM


@dataclass
class Hub:
    name: str
    path: Path
    type: str
    status: str
    description: str
    aliases: list[str] = field(default_factory=list)
    keywords: list[str] = field(default_factory=list)
    about: str = ""
    parent: str = ""  # e.g. "School" for a course
    group: str = ""  # subdivision inside the parent, e.g. "Previous studies"
    group_only: bool = False  # a container (School, Personal): notes go to its sub-subjects

    def profile(self) -> str:
        """The text that represents this subject for embeddings and the judge."""
        parts = [f"{self.name}. {self.description}"]
        if self.parent:
            parts.append(f"Part of {self.parent}" + (f" ({self.group})." if self.group else "."))
        if self.aliases:
            parts.append("Aliases: " + ", ".join(self.aliases) + ".")
        if self.keywords:
            parts.append("Keywords: " + ", ".join(self.keywords) + ".")
        if self.about:
            parts.append(self.about[:600])
        return " ".join(parts)


def _as_list(v) -> list[str]:
    if isinstance(v, list):
        return [str(x) for x in v if x is not None]
    return [str(v)] if v else []


def _about(body: str) -> str:
    m = re.search(r"^## About\n(.*?)(?=<!-- auto:start|\Z)", body, re.DOTALL | re.MULTILINE)
    return m.group(1).strip() if m else ""


def _link_name(v) -> str:
    return re.sub(r"^\[\[|\]\]$", "", str(v or "")).split("|")[0].strip()


def load_hubs(vault: Path, include_archived: bool = False, routable_only: bool = False) -> list[Hub]:
    """routable_only: leave out containers (group_only), which never receive notes directly."""
    roots = [vault / "Subjects"] + ([vault / "Archive" / "Subjects"] if include_archived else [])
    hubs: list[Hub] = []
    for root in roots:
        if not root.exists():
            continue
        for p in sorted(root.rglob("*.md")):
            meta, body = frontmatter.read(p)
            status = str(meta.get("status", "active"))
            if status == "archived" and not include_archived:
                continue
            hubs.append(
                Hub(
                    name=p.stem,
                    path=p,
                    type=str(meta.get("type", "")),
                    status=status,
                    description=str(meta.get("description", "") or ""),
                    aliases=_as_list(meta.get("aliases")),
                    keywords=_as_list(meta.get("keywords")),
                    about=_about(body),
                    parent=_link_name(meta.get("parent")),
                    group=str(meta.get("group") or ""),
                    group_only=str(meta.get("group_only", "")).lower() == "true",
                )
            )
            if routable_only and hubs[-1].group_only:
                hubs.pop()
    return hubs


def hub_vectors(vault: Path, hubs: list[Hub], llm: LLM, model_id: str) -> dict[str, list[float]]:
    """Embeddings per hub, cached by profile text so edits trigger re-embedding."""
    cache_path = vault / ".brain" / "hub_vectors.json"
    cache = json.loads(cache_path.read_text()) if cache_path.exists() else {}
    keys = {h.name: hashlib.sha256(f"{model_id}\n{h.profile()}".encode()).hexdigest() for h in hubs}
    missing = [h for h in hubs if keys[h.name] not in cache]
    if missing:
        for h, v in zip(missing, llm.embed([h.profile() for h in missing], kind="doc")):
            cache[keys[h.name]] = v
        live = set(keys.values())
        cache = {k: v for k, v in cache.items() if k in live}
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(cache))
    return {h.name: cache[keys[h.name]] for h in hubs}
