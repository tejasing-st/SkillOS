"""Skill Registry: SQLite storage for skills, versions, keyword index and vectors.

Tables
  skills      one row per (name, version); `is_latest` marks the version discovery uses
  skills_fts  FTS5 (porter stemming) over name/description/capabilities/tags/summary -> BM25
  reps        several text representations per skill (description, capabilities, each
              capability, instructions summary, I/O contract) and their embeddings
  vec_reps    sqlite-vec virtual table mirroring reps.embedding for KNN (cosine)
  meta        embedder name + dimension the index was built with
"""

from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Iterable

import numpy as np

from .models import Skill, SkillMetadata

if TYPE_CHECKING:
    from .embeddings import Embedder

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS skills (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    version TEXT NOT NULL,
    description TEXT NOT NULL,
    metadata_json TEXT NOT NULL,
    instructions TEXT NOT NULL,
    path TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    is_latest INTEGER NOT NULL DEFAULT 1,
    added_at REAL NOT NULL,
    UNIQUE(name, version)
);
CREATE VIRTUAL TABLE IF NOT EXISTS skills_fts USING fts5(
    skill_id UNINDEXED, name, description, capabilities, tags, summary,
    tokenize = 'porter unicode61'
);
CREATE TABLE IF NOT EXISTS reps (
    id INTEGER PRIMARY KEY,
    skill_id INTEGER NOT NULL REFERENCES skills(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    text TEXT NOT NULL,
    embedding BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS reps_skill ON reps(skill_id);
"""


VEC_MAX_K = 4096  # sqlite-vec's KNN limit; larger libraries use the numpy scan


class IndexMismatchError(Exception):
    pass


def version_key(v: str) -> tuple:
    parts = []
    for p in v.replace("-", ".").split("."):
        parts.append((0, int(p), "") if p.isdigit() else (1, 0, p))
    return tuple(parts)


def representations(skill: Skill) -> list[tuple[str, str]]:
    """Multiple small, focused texts per skill embed better than one big chunk."""
    m = skill.metadata
    caps = [c.replace("_", " ") for c in m.capabilities]
    reps = [("description", f"{m.name.replace('-', ' ')}: {m.description}")]
    if caps:
        reps.append(("capabilities", "Capabilities: " + ", ".join(caps)))
        reps.extend(("capability", c) for c in caps)
    summary = skill.summary()
    if summary:
        reps.append(("summary", summary))
    io = "Takes " + ", ".join(i.name.replace("_", " ") for i in m.inputs) if m.inputs else "Takes no input"
    io += "; produces " + ", ".join(o.name.replace("_", " ") for o in m.outputs)
    reps.append(("io", io))
    return reps


@dataclass
class AddResult:
    name: str
    version: str
    status: str  # added | updated | unchanged | new-version


class Registry:
    def __init__(self, db_path: Path | str):
        self.db_path = str(db_path)
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.vec_enabled = self._load_vec()
        self.conn.executescript(SCHEMA)

    # ---- setup -----------------------------------------------------------------
    def _load_vec(self) -> bool:
        try:
            import sqlite_vec

            self.conn.enable_load_extension(True)
            sqlite_vec.load(self.conn)
            self.conn.enable_load_extension(False)
            return True
        except Exception:
            return False  # numpy fallback; `skillos doctor` reports this

    def get_meta(self, key: str) -> str | None:
        row = self.conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None

    def set_meta(self, key: str, value: str) -> None:
        self.conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (key, value))

    def _ensure_embedder(self, embedder: "Embedder") -> None:
        name, dim = self.get_meta("embedder"), self.get_meta("dim")
        if name is None:
            self.set_meta("embedder", embedder.name)
            self.set_meta("dim", str(embedder.dim))
        elif name != embedder.name or int(dim or 0) != embedder.dim:
            raise IndexMismatchError(
                f"index was built with {name} but the current embedder is {embedder.name}; run `skillos reindex`"
            )
        if self.vec_enabled:
            self.conn.execute(
                f"CREATE VIRTUAL TABLE IF NOT EXISTS vec_reps USING vec0(embedding float[{embedder.dim}] distance_metric=cosine)"
            )
            self._sync_vec()

    def _sync_vec(self) -> None:
        """Backfill vec_reps from the stored blobs if they drifted apart.

        Happens when a library was built where sqlite-vec could not load (numpy fallback)
        and is later opened where it can: without this, semantic search would return nothing.
        """
        n_reps = self.conn.execute("SELECT COUNT(*) FROM reps").fetchone()[0]
        n_vec = self.conn.execute("SELECT COUNT(*) FROM vec_reps").fetchone()[0]
        if n_reps == n_vec:
            return
        with self.conn:
            self.conn.execute("DELETE FROM vec_reps")
            self.conn.executemany(
                "INSERT INTO vec_reps(rowid, embedding) VALUES (?, ?)",
                self.conn.execute("SELECT id, embedding FROM reps").fetchall(),
            )

    # ---- writes ----------------------------------------------------------------
    def add(self, skill: Skill, embedder: "Embedder") -> AddResult:
        self._ensure_embedder(embedder)
        m = skill.metadata
        existing = self.conn.execute(
            "SELECT id, content_hash FROM skills WHERE name = ? AND version = ?", (m.name, m.version)
        ).fetchone()
        had_other_versions = (
            self.conn.execute("SELECT 1 FROM skills WHERE name = ? AND version != ?", (m.name, m.version)).fetchone()
            is not None
        )
        if existing and existing["content_hash"] == skill.content_hash:
            return AddResult(m.name, m.version, "unchanged")

        with self.conn:
            if existing:
                skill_id = existing["id"]
                self._delete_index(skill_id)
                self.conn.execute(
                    "UPDATE skills SET description=?, metadata_json=?, instructions=?, path=?, content_hash=?, added_at=? WHERE id=?",
                    (m.description, m.model_dump_json(), skill.instructions, skill.path, skill.content_hash, time.time(), skill_id),
                )
                status = "updated"
            else:
                cur = self.conn.execute(
                    "INSERT INTO skills(name, version, description, metadata_json, instructions, path, content_hash, added_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (m.name, m.version, m.description, m.model_dump_json(), skill.instructions, skill.path, skill.content_hash, time.time()),
                )
                skill_id = cur.lastrowid
                status = "new-version" if had_other_versions else "added"
            self._index(skill_id, skill, embedder)
            self._refresh_latest(m.name)
        return AddResult(m.name, m.version, status)

    def _index(self, skill_id: int, skill: Skill, embedder: "Embedder") -> None:
        m = skill.metadata
        self.conn.execute(
            "INSERT INTO skills_fts(skill_id, name, description, capabilities, tags, summary) VALUES (?, ?, ?, ?, ?, ?)",
            (
                skill_id,
                m.name.replace("-", " "),
                m.description,
                " ".join(c.replace("_", " ") for c in m.capabilities),
                " ".join(m.tags),
                skill.summary(),
            ),
        )
        reps = representations(skill)
        vecs = embedder.encode([t for _, t in reps])
        for (kind, text), vec in zip(reps, vecs):
            blob = np.asarray(vec, dtype=np.float32).tobytes()
            cur = self.conn.execute(
                "INSERT INTO reps(skill_id, kind, text, embedding) VALUES (?, ?, ?, ?)", (skill_id, kind, text, blob)
            )
            if self.vec_enabled:
                self.conn.execute("INSERT INTO vec_reps(rowid, embedding) VALUES (?, ?)", (cur.lastrowid, blob))

    def _delete_index(self, skill_id: int) -> None:
        if self.vec_enabled and self._has_table("vec_reps"):
            self.conn.execute("DELETE FROM vec_reps WHERE rowid IN (SELECT id FROM reps WHERE skill_id = ?)", (skill_id,))
        self.conn.execute("DELETE FROM reps WHERE skill_id = ?", (skill_id,))
        self.conn.execute("DELETE FROM skills_fts WHERE skill_id = ?", (skill_id,))

    def _refresh_latest(self, name: str) -> None:
        rows = self.conn.execute("SELECT id, version FROM skills WHERE name = ?", (name,)).fetchall()
        if not rows:
            return
        latest = max(rows, key=lambda r: version_key(r["version"]))["id"]
        self.conn.execute("UPDATE skills SET is_latest = (id = ?) WHERE name = ?", (latest, name))

    def remove(self, name: str, version: str | None = None) -> int:
        q, args = "SELECT id FROM skills WHERE name = ?", [name]
        if version:
            q += " AND version = ?"
            args.append(version)
        ids = [r["id"] for r in self.conn.execute(q, args).fetchall()]
        with self.conn:
            for sid in ids:
                self._delete_index(sid)
                self.conn.execute("DELETE FROM skills WHERE id = ?", (sid,))
            self._refresh_latest(name)
        return len(ids)

    def reindex(self, embedder: "Embedder") -> int:
        """Rebuild keyword + vector indexes for every stored skill (e.g. after changing embedder)."""
        rows = self.conn.execute("SELECT * FROM skills").fetchall()
        with self.conn:
            if self._has_table("vec_reps"):
                self.conn.execute("DROP TABLE vec_reps")
            self.conn.execute("DELETE FROM reps")
            self.conn.execute("DELETE FROM skills_fts")
            self.conn.execute("DELETE FROM meta WHERE key IN ('embedder', 'dim')")
            self._ensure_embedder(embedder)
            for r in rows:
                self._index(r["id"], self._row_to_skill(r), embedder)
        return len(rows)

    # ---- reads -----------------------------------------------------------------
    def _has_table(self, name: str) -> bool:
        return self.conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (name,)).fetchone() is not None

    @staticmethod
    def _row_to_skill(row: sqlite3.Row) -> Skill:
        return Skill(
            metadata=SkillMetadata.model_validate_json(row["metadata_json"]),
            instructions=row["instructions"],
            path=row["path"],
            content_hash=row["content_hash"],
        )

    def get(self, ref: str) -> Skill | None:
        """`name` (latest version) or `name@version`."""
        name, _, version = ref.partition("@")
        if version:
            row = self.conn.execute("SELECT * FROM skills WHERE name = ? AND version = ?", (name, version)).fetchone()
        else:
            row = self.conn.execute("SELECT * FROM skills WHERE name = ? AND is_latest = 1", (name,)).fetchone()
        return self._row_to_skill(row) if row else None

    def list(self, all_versions: bool = False) -> list[Skill]:
        q = "SELECT * FROM skills" + ("" if all_versions else " WHERE is_latest = 1") + " ORDER BY name, version"
        return [self._row_to_skill(r) for r in self.conn.execute(q).fetchall()]

    def versions(self, name: str) -> list[str]:
        rows = self.conn.execute("SELECT version FROM skills WHERE name = ?", (name,)).fetchall()
        return sorted((r["version"] for r in rows), key=version_key)

    def count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM skills WHERE is_latest = 1").fetchone()[0]

    def keyword_scores(self, query_terms: Iterable[str]) -> dict[str, tuple[float, float]]:
        """BM25 via FTS5 (porter stemming).

        Returns {skill_name: (bm25, coverage)} for latest versions, where bm25 is the raw
        relevance (higher is better) and coverage is the fraction of query terms the skill matches.
        """
        terms = list(dict.fromkeys(t.replace('"', "") for t in query_terms if t))
        if not terms:
            return {}
        sql = (
            "SELECT s.name AS name, bm25(skills_fts, 0.0, 3.0, 2.0, 2.0, 1.0, 1.0) AS rank"
            " FROM skills_fts JOIN skills s ON s.id = skills_fts.skill_id"
            " WHERE skills_fts MATCH ? AND s.is_latest = 1"
        )
        rows = self.conn.execute(sql, (" OR ".join(f'"{t}"' for t in terms),)).fetchall()
        hits: dict[str, int] = {}
        for t in terms:
            for r in self.conn.execute(sql, (f'"{t}"',)).fetchall():
                hits[r["name"]] = hits.get(r["name"], 0) + 1
        return {r["name"]: (-float(r["rank"]), hits.get(r["name"], 0) / len(terms)) for r in rows}

    def rep_similarities(self, query_vec: np.ndarray, embedder: "Embedder") -> list[tuple[str, str, str, float]]:
        """Cosine similarity of the query against every representation of every latest skill.

        Returns (skill_name, kind, text, similarity). Uses sqlite-vec KNN when available,
        otherwise a numpy scan over the stored blobs (fine for thousands of skills).
        """
        self._ensure_embedder(embedder)
        q = np.asarray(query_vec, dtype=np.float32)
        rows = self.conn.execute(
            "SELECT r.id, r.kind, r.text, r.embedding, s.name FROM reps r JOIN skills s ON s.id = r.skill_id WHERE s.is_latest = 1"
        ).fetchall()
        if not rows:
            return []
        total = self.conn.execute("SELECT COUNT(*) FROM reps").fetchone()[0]
        if self.vec_enabled and total <= VEC_MAX_K:
            knn = self.conn.execute(
                "SELECT rowid, distance FROM vec_reps WHERE embedding MATCH ? AND k = ?", (q.tobytes(), total)
            ).fetchall()
            dist = {r[0]: float(r[1]) for r in knn}
            return [(r["name"], r["kind"], r["text"], 1.0 - dist[r["id"]]) for r in rows if r["id"] in dist]
        mat = np.stack([np.frombuffer(r["embedding"], dtype=np.float32) for r in rows])
        sims = mat @ q
        return [(r["name"], r["kind"], r["text"], float(s)) for r, s in zip(rows, sims)]

    def close(self) -> None:
        self.conn.close()
