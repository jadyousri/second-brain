"""YAML frontmatter: read it, and set keys without ever touching the note body."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

_FM = re.compile(r"\A---\n(.*?)\n?---\n?", re.DOTALL)


class _Loader(yaml.SafeLoader):
    """SafeLoader that keeps dates as plain strings (so re-saving keeps their format)."""


_Loader.yaml_implicit_resolvers = {
    k: [(tag, rx) for tag, rx in v if tag != "tag:yaml.org,2002:timestamp"]
    for k, v in yaml.SafeLoader.yaml_implicit_resolvers.items()
}


def split(text: str) -> tuple[dict, str]:
    """Return (metadata, body). Unparseable frontmatter is treated as body."""
    m = _FM.match(text)
    if not m:
        return {}, text
    try:
        meta = yaml.load(m.group(1), Loader=_Loader) or {}
    except yaml.YAMLError:
        return {}, text
    if not isinstance(meta, dict):
        return {}, text
    return meta, text[m.end():]


def join(meta: dict, body: str) -> str:
    if not meta:
        return body
    dumped = yaml.safe_dump(meta, allow_unicode=True, sort_keys=False, width=1000)
    if body and not body.startswith("\n"):
        body = "\n" + body
    return f"---\n{dumped}---\n{body}"


def read(path: Path) -> tuple[dict, str]:
    return split(path.read_text(encoding="utf-8"))


def set_keys(path: Path, **values) -> None:
    """Add or update frontmatter keys. The body is kept byte for byte."""
    meta, body = read(path)
    meta.update(values)
    path.write_text(join(meta, body), encoding="utf-8")


_AUTO_LINE = re.compile(r"^\s*<!-- auto:(start|end)\b.*-->\s*$")


def title_of(path: Path, width: int = 60) -> str:
    """Readable title for links: frontmatter `title`, else first heading/line of the body."""
    meta, body = read(path)
    t = str(meta.get("title") or "")
    if not t:
        for line in body.splitlines():
            if line.strip() and not _AUTO_LINE.match(line):
                t = line.strip()
                break
    t = re.sub(r"^(#+|[-*]\s+(\[.\]\s+)?|>\s*)", "", t).strip()
    t = re.sub(r"[\[\]|#^]", "", t).strip() or path.stem
    return t[:width].rstrip() + ("…" if len(t) > width else "")


def link(path: Path) -> str:
    """[[file|Readable title]]: same link, readable text."""
    return f"[[{path.stem}|{title_of(path)}]]"


def is_private(meta: dict) -> bool:
    """`private: strict`: never sent to a cloud model, never named on a generated page."""
    return str(meta.get("private", "")).strip().lower() == "strict"
