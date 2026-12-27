"""Daily notes: created automatically; automation only fills the auto blocks."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from .vault import get_auto_block, auto_block, update_auto_block, write_new

CAPTURE_DIRS = ["Inbox", "Notes", "Sources"]
EMPTY_TOFILE = "## To file\n_Nothing to file._"
_FRONTMATTER = re.compile(r"\A---\n.*?\n---\n", re.DOTALL)


def daily_path(vault: Path, day: date) -> Path:
    return vault / "Daily" / f"{day.isoformat()}.md"


def _template(day: date) -> str:
    return (
        "---\n"
        f"date: {day.isoformat()}\n"
        "type: daily\n"
        "---\n\n"
        f"# {day:%A %d %B %Y}\n\n"
        "## Notes\n_Start a line with `?` to ask your second brain; the answer appears below._\n\n\n"
        + auto_block("agenda", "")
        + "\n\n"
        + auto_block("answers", "")
        + "\n\n"
        + auto_block("tasks", "")
        + "\n\n"
        + auto_block("tofile", EMPTY_TOFILE)
        + "\n\n"
        + auto_block("archived", "")
        + "\n\n"
        + auto_block("captured", "")
        + "\n"
    )


_BLOCK = re.compile(r"(<!-- auto:start (\S+) -->).*?(<!-- auto:end \2 -->)", re.DOTALL)


_BLOCK_CONTENT = re.compile(r"<!-- auto:start (\S+) -->(\n)(.*?)<!-- auto:end \1 -->", re.DOTALL)
_EMPTY_BLOCKS = {"", EMPTY_TOFILE, "## Captured\n_Nothing yet._", "## Agenda\n_Calendar not connected yet._"}


def _human_part(text: str) -> str:
    return _BLOCK.sub(r"\1\3", text)


def _template_v1(day: date) -> str:
    """Daily template before 2026-12-18 (kept so old untouched notes are still recognised)."""
    return (
        "---\n"
        f"date: {day.isoformat()}\n"
        "type: daily\n"
        "---\n\n"
        f"# {day:%A %d %B %Y}\n\n"
        "## Notes\n\n\n"
        + auto_block("agenda", "")
        + "\n\n"
        + auto_block("captured", "")
        + "\n\n"
        + auto_block("tofile", "")
        + "\n"
    )


def ensure_daily(vault: Path, day: date) -> Path:
    path = daily_path(vault, day)
    if not path.exists():
        write_new(path, _template(day))
    return path


def _preview(path: Path, width: int = 70) -> str:
    text = _FRONTMATTER.sub("", path.read_text(encoding="utf-8")).strip()
    line = text.splitlines()[0] if text else ""
    return line[:width] + ("…" if len(line) > width else "")


_NAME_DATE = re.compile(r"(\d{4}-\d{2}-\d{2})-")
_CREATED = re.compile(r"^created:\s*(\d{4}-\d{2}-\d{2})", re.MULTILINE)


def capture_date(path: Path) -> date:
    """When a note was captured: date in the filename, else the `created:`
    frontmatter field, else when the file appeared on this Mac (notes made by
    hand in Obsidian, e.g. on the phone, follow no naming rule)."""
    m = _NAME_DATE.match(path.name)
    if m:
        return date.fromisoformat(m.group(1))
    head = path.read_text(encoding="utf-8")[:1000]
    fm = _FRONTMATTER.match(head)
    if fm:
        c = _CREATED.search(fm.group(0))
        if c:
            return date.fromisoformat(c.group(1))
    st = path.stat()
    return date.fromtimestamp(getattr(st, "st_birthtime", st.st_mtime))


def _all_captures(vault: Path) -> list[tuple[date, Path]]:
    out: list[tuple[date, Path]] = []
    for d in CAPTURE_DIRS:
        root = vault / d
        if root.exists():
            out += [(capture_date(p), p) for p in root.rglob("*.md")]
    return out


def captures_on(vault: Path, day: date) -> list[Path]:
    found = [p for d, p in _all_captures(vault) if d == day]
    return sorted(found, key=lambda p: (p.stat().st_birthtime, p.name))


def days_with_captures(vault: Path, start: date, end: date) -> list[date]:
    """Days in [start, end) that have at least one capture (for catch-up)."""
    return sorted({d for d, _ in _all_captures(vault) if start <= d < end})


def tidy_empty_dailies(vault: Path, today: date) -> list[date]:
    """Remove past daily notes that are byte-identical to the untouched template.

    Everything outside the automatic blocks must match a template exactly: one typed
    character means the note is kept. (Automatic blocks are ours, so they are ignored.)
    """
    removed: list[date] = []
    for p in (vault / "Daily").glob("*.md"):
        try:
            day = date.fromisoformat(p.stem)
        except ValueError:
            continue
        text = p.read_text(encoding="utf-8")
        human = _human_part(text)
        empty = all(m.group(3).strip() in _EMPTY_BLOCKS for m in _BLOCK_CONTENT.finditer(text))
        if day < today and empty and human in (_human_part(_template(day)), _human_part(_template_v1(day))):
            p.unlink()
            removed.append(day)
    return sorted(removed)


def refresh_captured(vault: Path, day: date) -> bool:
    items = captures_on(vault, day)
    if items:
        from .frontmatter import link
        content = f"## ✏️ Captured ({len(items)})\n" + "\n".join(f"- {link(p)}" for p in items)
    else:
        content = ""
    return update_auto_block(daily_path(vault, day), "captured", content)


def clear_placeholders(vault: Path, day: date) -> None:
    """Old templates showed 'Calendar not connected yet' etc.: empty those automatic blocks."""
    p = daily_path(vault, day)
    if not p.exists():
        return
    text = p.read_text(encoding="utf-8")
    for name, old in (("agenda", "## Agenda\n_Calendar not connected yet._"),
                      ("captured", "## Captured\n_Nothing yet._")):
        if (get_auto_block(text, name) or "").strip() == old:
            update_auto_block(p, name, "")


SECTION_ORDER = ["answers", "tasks", "tofile", "archived"]


def _core_tofile(block: str | None) -> str:
    """The To-file part of a tofile block (it may also hold sections of older notes)."""
    if not block:
        return EMPTY_TOFILE
    out, inside = [], False
    for line in block.splitlines():
        if line.startswith("## "):
            inside = "To file" in line
        if inside:
            out.append(line)
    return "\n".join(out).strip() or EMPTY_TOFILE


_SECTION_HEAD = {"answers": "## 💬", "tasks": "## ✅", "archived": "## 🗑"}


def _spilled(block: str | None, name: str) -> str:
    """A section stored inside the tofile block (older notes), found by its heading."""
    out, inside = [], False
    for line in (block or "").splitlines():
        if line.startswith("## "):
            inside = line.startswith(_SECTION_HEAD[name])
        if inside:
            out.append(line)
    return "\n".join(out).strip()


def write_sections(path: Path, sections: dict[str, str]) -> None:
    """Write daily-note sections into their own automatic blocks. Notes made with an older
    template lack some blocks: those sections go into the tofile block (also automatic), in
    reading order, so nothing is ever written outside the markers;
    a section not given is kept as it is."""
    if not path.exists():
        return
    text = path.read_text(encoding="utf-8")
    current = get_auto_block(text, "tofile")
    spill = []
    for name in SECTION_ORDER:
        if name == "tofile":
            spill.append(sections.get("tofile") or _core_tofile(current))
            continue
        if get_auto_block(text, name) is not None:
            if name in sections:
                update_auto_block(path, name, sections[name])
        else:
            spill.append(sections[name] if name in sections else _spilled(current, name))
    update_auto_block(path, "tofile", "\n\n".join(s for s in spill if s.strip()))
