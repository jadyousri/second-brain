"""Capture: drop a thought in Inbox/ instantly. No thinking happens here."""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from pathlib import Path

from .vault import write_new


def slugify(text: str, max_words: int = 6) -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    words = re.findall(r"[a-z0-9]+", ascii_text.lower())[:max_words]
    return "-".join(words) or "note"


def capture(
    vault: Path,
    text: str,
    source: str = "mac",
    kind: str = "thought",
    now: datetime | None = None,
) -> Path:
    text = text.strip()
    if not text:
        raise ValueError("nothing to capture: empty text")
    now = now or datetime.now().astimezone()
    name = f"{now:%Y-%m-%d-%H%M%S}-{slugify(text)}.md"
    body = (
        "---\n"
        f"created: {now.isoformat(timespec='seconds')}\n"
        f"source: {source}\n"
        f"kind: {kind}\n"
        "status: inbox\n"
        "---\n\n"
        f"{text}\n"
    )
    return write_new(vault / "Inbox" / name, body)
