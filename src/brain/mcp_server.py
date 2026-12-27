"""Local MCP server over the vault, for Claude Code (/ask, /file) and other MCP clients.

Read-only. Notes marked `private: strict` are invisible here: whatever this
server returns goes to a cloud model.
"""

from __future__ import annotations

import re

from . import filing, frontmatter, index
from .config import load_config
from .hubs import load_hubs
from .llm import Ollama
from .vault import vault_path

MAX_NOTE_CHARS = 20_000


def _llm(vault):
    m = load_config(vault)["models"]
    o = Ollama(m["chat"], m["embed"], m["host"])
    return o if o.available() else None


def tool_search(query: str, k: int = 8) -> list[dict]:
    vault = vault_path()
    hits = index.search(vault, query, k=max(1, min(k, 20)), llm=_llm(vault), include_private=False)
    return [{"note": h.note, "path": h.path, "heading": h.heading, "snippet": h.snippet,
             "score": h.score} for h in hits]


def tool_read(note: str) -> str:
    vault = vault_path()
    p = index.resolve(vault, note)
    if p is None:
        return f"Not found: {note!r}. Use search_notes to find the exact note name."
    raw = p.read_text(encoding="utf-8", errors="replace")
    meta, _ = frontmatter.split(raw)
    if frontmatter.is_private(meta):
        return "This note is private (private: strict) and can't be shared with a cloud model."
    from .vault import strip_derived
    text = strip_derived(raw, "<!-- {name}: generated list omitted; use search_notes -->")
    rel = p.relative_to(vault)
    return f"[[{p.stem}]] ({rel})\n\n{text[:MAX_NOTE_CHARS]}"


def tool_subjects() -> list[dict]:
    vault = vault_path()
    out = []
    for h in load_hubs(vault, include_archived=True):
        linked = len(re.findall(r"^- \d{4}-\d{2}-\d{2} \[\[", h.path.read_text(encoding="utf-8"), re.M))
        out.append({"name": h.name, "type": h.type, "status": h.status,
                    "description": h.description, "linked_notes": linked})
    return out


def tool_waiting() -> list[dict]:
    vault = vault_path()
    q = filing.load_queue(vault)

    def private(stem: str) -> bool:
        p = vault / "Inbox" / f"{stem}.md"
        return p.exists() and frontmatter.is_private(frontmatter.read(p)[0])

    return [{"n": i, "note": stem, "proposal": e["proposal"]["subjects"],
             "new_subject": (e["proposal"].get("new_subject") or {}).get("name"),
             "by": e.get("by", "local")} for i, stem, e in filing.numbered(q) if not private(stem)]


def build():
    from mcp.server.mcpserver import MCPServer

    server = MCPServer(
        "second-brain",
        instructions=("The user's personal second brain (Obsidian vault, FR+EN). Search before answering "
                      "questions about the user's notes; cite notes as [[note name]]. Read-only."),
    )
    server.tool(name="search_notes", description=(
        "Hybrid keyword + semantic search over the user's notes. Returns the best passages with "
        "their note name. Query in French or English."))(tool_search)
    server.tool(name="read_note", description=(
        "Full text of one note, by [[name]] (as returned by search_notes) or vault-relative path."))(tool_read)
    server.tool(name="list_subjects", description=(
        "All subject hubs (projects, businesses, areas, courses, topics) with description and "
        "how many notes are linked."))(tool_subjects)
    server.tool(name="waiting_to_file", description=(
        "Items waiting in the 'To file' checklist, with their proposed subjects."))(tool_waiting)
    return server


def main() -> None:
    build().run("stdio")
