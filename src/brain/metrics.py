"""Measurements shown in System/Status.md: how long each run takes and how good routing is.

- Timings: every run records the duration of its phases in .brain/metrics.jsonl (one line per
  run). Status shows the last run, its slowest phase, and median / p95 over 7 days.
- Routing accuracy, from .brain/feedback.jsonl (written when a note is filed):
  * reviewed: notes the owner filed by ticking. Accuracy = share kept exactly as proposed.
  * auto-filed: notes filed without review. A note whose `subjects:` the owner changed later
    counts as a routing mistake, measured by comparing the note today with what was filed.
  Older entries without `via` (recorded before 2026-12-27) are NOT scored: many were filed
  automatically, so counting them as "kept" would inflate accuracy. They are only counted.
"""

from __future__ import annotations

import json
import re
import statistics
import time
from datetime import datetime, timedelta
from pathlib import Path

from . import frontmatter


class Timer:
    """`mark(name)` closes the phase that started at the previous mark."""

    def __init__(self) -> None:
        self.start = self.last = time.monotonic()
        self.phases: dict[str, float] = {}

    def mark(self, name: str) -> None:
        now = time.monotonic()
        self.phases[name] = round(self.phases.get(name, 0) + now - self.last, 2)
        self.last = now

    @property
    def total(self) -> float:
        return round(time.monotonic() - self.start, 2)


def _path(vault: Path) -> Path:
    return vault / ".brain" / "metrics.jsonl"


def record(vault: Path, now: datetime, timer: Timer) -> None:
    with _path(vault).open("a", encoding="utf-8") as f:
        f.write(json.dumps({"at": now.isoformat(timespec="seconds"), "total": timer.total,
                            "phases": timer.phases}) + "\n")


def _read_jsonl(p: Path) -> list[dict]:
    out = []
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue  # a partly written line: ignore
    return out


def _since(rows: list[dict], now: datetime, days: int) -> list[dict]:
    cut = now - timedelta(days=days)
    out = []
    for r in rows:
        try:
            at = datetime.fromisoformat(r["at"])
        except (KeyError, ValueError):
            continue
        if at.tzinfo is None and now.tzinfo is not None:
            at = at.replace(tzinfo=now.tzinfo)
        if at >= cut:
            out.append(r)
    return out


def _p95(xs: list[float]) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(0.95 * (len(xs) - 1))))]


def performance(vault: Path, now: datetime, timer: Timer | None = None) -> str:
    rows = _since(_read_jsonl(_path(vault)), now, 7)
    parts = []
    if timer is not None:
        slow = max(timer.phases.items(), key=lambda kv: kv[1], default=("", 0))
        parts.append(f"last run {timer.total:.0f} s" + (f" (slowest: {slow[0]} {slow[1]:.0f} s)" if slow[1] >= 1 else ""))
    totals = [r["total"] for r in rows if "total" in r]
    if len(totals) >= 3:
        parts.append(f"7 days: median {statistics.median(totals):.0f} s, p95 {_p95(totals):.0f} s ({len(totals)} runs)")
    return " · ".join(parts) or "no data yet"


def _subjects(meta: dict) -> list[str]:
    out = []
    for s in meta.get("subjects") or []:
        m = re.search(r"\[\[([^\]|#]+)", str(s))
        out.append(m.group(1).strip() if m else str(s).strip())
    return sorted(out)


def routing(vault: Path, now: datetime, days: int = 30) -> str:
    rows = [r for r in _since(_read_jsonl(vault / ".brain" / "feedback.jsonl"), now, days) if r.get("proposed")]
    reviewed = [r for r in rows if r.get("via") == "tick"]
    legacy = sum("via" not in r for r in rows)
    auto = [r for r in rows if r.get("via") == "auto"]
    parts = []
    if reviewed:
        kept = sum(not r.get("corrected") for r in reviewed)
        parts.append(f"reviewed: {100 * kept / len(reviewed):.0f}% kept as proposed ({kept}/{len(reviewed)})")
    if auto:
        changed = 0
        for r in auto:
            p = vault / "Notes" / f"{r.get('item', '')}.md"
            if p.exists() and _subjects(frontmatter.read(p)[0]) != sorted(r.get("final") or []):
                changed += 1
        parts.append(f"auto-filed: {changed}/{len(auto)} changed later by you")
    if not parts:
        parts.append("no reviewed filing yet")
    if legacy:
        parts.append(f"{legacy} older filing(s) not scored")
    return " · ".join(parts) + f" · last {days} days"
