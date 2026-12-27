"""Vault layout and the only safe ways automation may write to it.

Rules (see CLAUDE.md): automation creates new files, or edits text between
`<!-- auto:start NAME -->` and `<!-- auto:end NAME -->` markers. Nothing else.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

FOLDERS = [
    "Inbox",
    "Notes",
    "Sources/Web",
    "Sources/Mail",
    "Sources/Messages",
    "Sources/Voice",
    "Sources/GitHub",
    "Subjects/Projects",
    "Subjects/Business",
    "Subjects/Areas",
    "Subjects/Topics",
    "Subjects/Courses",
    "Daily",
    "Reviews",
    "Archive",
    "System",
    ".brain/logs",
]


def vault_path() -> Path:
    return Path(os.environ.get("BRAIN_VAULT", Path.home() / "SecondBrain")).expanduser()


def auto_block(name: str, content: str) -> str:
    return f"<!-- auto:start {name} -->\n{content.rstrip()}\n<!-- auto:end {name} -->"


def _block_re(name: str) -> re.Pattern[str]:
    n = re.escape(name)
    return re.compile(rf"<!-- auto:start {n} -->\n.*?<!-- auto:end {n} -->", re.DOTALL)


def get_auto_block(text: str, name: str) -> str | None:
    """Content between the markers of block NAME (None if absent or duplicated)."""
    found = _block_re(name).findall(text)
    if len(found) != 1:
        return None
    inner = found[0].split("\n", 1)[1]
    return inner.rsplit(f"<!-- auto:end {name} -->", 1)[0].rstrip("\n")


def replace_auto_block(text: str, name: str, content: str) -> str | None:
    """Return text with block NAME replaced, or None if its markers are missing.

    Missing markers mean the human removed them: we then leave the file alone.
    """
    pattern = _block_re(name)
    if len(pattern.findall(text)) != 1:
        return None
    return pattern.sub(lambda _: auto_block(name, content), text, count=1)


def write_new(path: Path, text: str) -> Path:
    """Create a file without ever overwriting: add -2, -3... on collision."""
    path.parent.mkdir(parents=True, exist_ok=True)
    candidate, i = path, 1
    while True:
        try:
            with candidate.open("x", encoding="utf-8") as f:
                f.write(text)
            return candidate
        except FileExistsError:
            i += 1
            candidate = path.with_name(f"{path.stem}-{i}{path.suffix}")


def update_auto_block(path: Path, name: str, content: str) -> bool:
    """Replace one auto block in an existing file. False if markers are gone."""
    text = path.read_text(encoding="utf-8")
    new = replace_auto_block(text, name, content)
    if new is None:
        return False
    if new != text:
        path.write_text(new, encoding="utf-8")
    return True


# Blocks the engine generates from OTHER notes (lists of titles, excerpts, answers). They may name
# private notes, so they are never indexed nor handed to a cloud model; `apple-note` is not one of
# them (it holds the note's own text).
DERIVED_BLOCKS = ("log", "captured", "tofile", "tasks", "archived", "answers", "agenda", "status")
_DERIVED = re.compile(r"<!-- auto:start (" + "|".join(DERIVED_BLOCKS) + r") -->.*?<!-- auto:end \1 -->", re.DOTALL)


def strip_derived(text: str, placeholder: str = "") -> str:
    """The text without generated lists (see DERIVED_BLOCKS)."""
    return _DERIVED.sub(lambda m: placeholder.format(name=m.group(1)), text)
