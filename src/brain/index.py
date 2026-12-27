"""Hybrid search index over the vault: SQLite FTS5 (keywords) + embeddings (meaning).

The index (.brain/index.sqlite) is derived data: delete it and it is rebuilt
from the Markdown. Results of both searches are merged with Reciprocal Rank
Fusion (RRF), a simple, robust way to combine rankings without tuning weights.

Vectors are compared in Python: fine for a few thousand passages. Past ~10k,
swap in the sqlite-vec extension behind `_vector_search`.
"""

from __future__ import annotations

import hashlib
import logging
import math
import re
import sqlite3
import struct
from dataclasses import dataclass
from pathlib import Path

from . import frontmatter

log = logging.getLogger("brain")

SKIP_DIRS = {".brain", ".obsidian", ".git", ".trash", "System"}
CHUNK_CHARS = 1200
RRF_K = 60
_AUTO = re.compile(r"<!-- auto:(start|end) [\w-]+ -->\n?")


@dataclass
class Hit:
    path: str  # relative to the vault
    note: str  # file name without .md (what [[links]] use)
    heading: str
    snippet: str
    score: float


def db_path(vault: Path) -> Path:
    return vault / ".brain" / "index.sqlite"


def connect(vault: Path) -> sqlite3.Connection:
    db = sqlite3.connect(db_path(vault))
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, hash TEXT, private INTEGER);
        CREATE TABLE IF NOT EXISTS chunks(id INTEGER PRIMARY KEY, path TEXT, heading TEXT,
                                          text TEXT, vec BLOB);
        CREATE INDEX IF NOT EXISTS chunks_path ON chunks(path);
        CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(
            text, note, heading, chunk_id UNINDEXED, tokenize='unicode61 remove_diacritics 2');
        """
    )
    return db


def _pack(v: list[float]) -> bytes:
    return struct.pack(f"{len(v)}f", *v)


def _unpack(b: bytes) -> list[float]:
    return list(struct.unpack(f"{len(b) // 4}f", b))


def vault_files(vault: Path) -> list[Path]:
    out = []
    for p in vault.rglob("*.md"):
        rel = p.relative_to(vault)
        if rel.parts and rel.parts[0] in SKIP_DIRS:
            continue
        out.append(p)
    return sorted(out)


def chunk(body: str) -> list[tuple[str, str]]:
    """Split a note into (heading, text) passages of ~CHUNK_CHARS."""
    from .vault import strip_derived
    body = _AUTO.sub("", strip_derived(body))  # generated lists may name private notes: never indexed
    sections: list[tuple[str, list[str]]] = [("", [])]
    for line in body.splitlines():
        if re.match(r"^#{1,4} ", line):
            sections.append((line.lstrip("#").strip(), []))
        else:
            sections[-1][1].append(line)
    out: list[tuple[str, str]] = []
    for heading, lines in sections:
        paras = [p.strip() for p in "\n".join(lines).split("\n\n") if p.strip()]
        buf = ""
        for para in paras:
            if buf and len(buf) + len(para) > CHUNK_CHARS:
                out.append((heading, buf))
                buf = ""
            buf = f"{buf}\n\n{para}" if buf else para
            while len(buf) > CHUNK_CHARS * 1.5:  # one huge paragraph
                out.append((heading, buf[:CHUNK_CHARS]))
                buf = buf[CHUNK_CHARS:]
        if buf:
            out.append((heading, buf))
    return [(h, t) for h, t in out if len(t.strip()) >= 3]


def update(vault: Path, llm=None) -> dict:
    """Incremental: re-index changed files, drop deleted ones, embed what's missing."""
    db = connect(vault)
    stats = {"indexed": 0, "removed": 0, "embedded": 0}
    seen = set()
    for p in vault_files(vault):
        rel = str(p.relative_to(vault))
        seen.add(rel)
        raw = p.read_text(encoding="utf-8", errors="replace")
        h = hashlib.sha256(raw.encode()).hexdigest()
        row = db.execute("SELECT hash FROM files WHERE path=?", (rel,)).fetchone()
        if row and row[0] == h:
            continue
        meta, body = frontmatter.split(raw)
        _delete(db, rel)
        private = 1 if frontmatter.is_private(meta) else 0
        db.execute("INSERT OR REPLACE INTO files VALUES(?,?,?)", (rel, h, private))
        title = p.stem
        for heading, text in chunk(body) or [("", title)]:
            cur = db.execute("INSERT INTO chunks(path, heading, text) VALUES(?,?,?)", (rel, heading, text))
            db.execute("INSERT INTO fts(text, note, heading, chunk_id) VALUES(?,?,?,?)",
                       (text, title, heading, cur.lastrowid))
        stats["indexed"] += 1
    for (rel,) in db.execute("SELECT path FROM files").fetchall():
        if rel not in seen:
            _delete(db, rel)
            db.execute("DELETE FROM files WHERE path=?", (rel,))
            stats["removed"] += 1
    db.commit()
    if llm is not None:
        stats["embedded"] = _embed_missing(db, llm)
    db.close()
    return stats


def _delete(db: sqlite3.Connection, rel: str) -> None:
    ids = [r[0] for r in db.execute("SELECT id FROM chunks WHERE path=?", (rel,))]
    db.executemany("DELETE FROM fts WHERE chunk_id=?", [(i,) for i in ids])
    db.execute("DELETE FROM chunks WHERE path=?", (rel,))


def _embed_missing(db: sqlite3.Connection, llm, batch: int = 32) -> int:
    rows = db.execute("SELECT id, path, heading, text FROM chunks WHERE vec IS NULL").fetchall()
    for i in range(0, len(rows), batch):
        part = rows[i:i + batch]
        texts = [f"{Path(p).stem}. {h}. {t}"[:2000] for _, p, h, t in part]
        for (cid, *_), v in zip(part, llm.embed(texts, kind="doc")):
            db.execute("UPDATE chunks SET vec=? WHERE id=?", (_pack(v), cid))
        db.commit()
    return len(rows)


def _fts_query(q: str) -> str:
    terms = re.findall(r"\w+", q.lower())
    return " OR ".join(f'"{t}"' for t in terms if len(t) > 1)


def _cos(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def search(vault: Path, query: str, k: int = 8, llm=None, include_private: bool = False,
           pool: int = 30) -> list[Hit]:
    if not db_path(vault).exists():
        return []
    db = connect(vault)
    allowed = "" if include_private else "AND c.path NOT IN (SELECT path FROM files WHERE private=1)"
    ranks: dict[int, float] = {}
    fq = _fts_query(query)
    if fq:
        rows = db.execute(
            f"SELECT f.chunk_id FROM fts f JOIN chunks c ON c.id=f.chunk_id "
            f"WHERE fts MATCH ? {allowed} ORDER BY bm25(fts, 1.0, 3.0, 2.0) LIMIT ?", (fq, pool)).fetchall()
        for r, (cid,) in enumerate(rows):
            ranks[cid] = ranks.get(cid, 0) + 1 / (RRF_K + r + 1)
    if llm is not None:
        qv = llm.embed([query], kind="query")[0]
        rows = db.execute(f"SELECT c.id, c.vec FROM chunks c WHERE c.vec IS NOT NULL {allowed}").fetchall()
        scored = sorted(((_cos(qv, _unpack(v)), cid) for cid, v in rows), reverse=True)[:pool]
        for r, (_, cid) in enumerate(scored):
            ranks[cid] = ranks.get(cid, 0) + 1 / (RRF_K + r + 1)
    best: dict[str, tuple[float, int]] = {}
    for cid, s in ranks.items():
        (path,) = db.execute("SELECT path FROM chunks WHERE id=?", (cid,)).fetchone()
        if path not in best or s > best[path][0]:
            best[path] = (s, cid)
    hits = []
    for path, (s, cid) in sorted(best.items(), key=lambda kv: -kv[1][0])[:k]:
        heading, text = db.execute("SELECT heading, text FROM chunks WHERE id=?", (cid,)).fetchone()
        hits.append(Hit(path, Path(path).stem, heading, text[:600], round(s, 4)))
    db.close()
    return hits


def resolve(vault: Path, name: str) -> Path | None:
    """A note by [[name]] or relative path, only inside the vault and outside SKIP_DIRS."""
    name = name.strip().strip("[]")
    cand = (vault / name).resolve()
    if cand.suffix != ".md":
        cand = cand.with_name(cand.name + ".md")
    root = vault.resolve()
    if root in cand.parents and cand.exists():
        rel = cand.relative_to(root)
        return cand if rel.parts[0] not in SKIP_DIRS else None
    matches = [p for p in vault_files(vault) if p.stem == Path(name).stem]
    return matches[0] if matches else None
