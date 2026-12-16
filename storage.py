"""SQLite metadata store and float16 vector store for fast semantic search."""
from __future__ import annotations

import os
import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

import numpy as np

from config import DB_PATH, EMBEDDINGS_PATH, EMBEDDING_DIM


@dataclass(slots=True)
class ImageRecord:
    id: int
    path: str
    filename: str
    rel_dir: str
    year: Optional[str]
    mtime: float
    size: int
    width: int
    height: int
    date_taken: Optional[str]
    vec_idx: int


class ImageStore:
    """Thread-safe metadata + vector index.

    Metadata lives in SQLite; normalized L2 float16 embeddings are appended to
    a compact flat binary file (`embeddings.f16`) and loaded into RAM as a
    contiguous float16 matrix for sub-15ms similarity search over 50k+ images.
    """

    def __init__(
        self,
        db_path: Path = DB_PATH,
        emb_path: Path = EMBEDDINGS_PATH,
        dim: int = EMBEDDING_DIM,
    ) -> None:
        self.db_path = Path(db_path)
        self.emb_path = Path(emb_path)
        self.dim = dim
        self._lock = threading.RLock()

        self._init_db()

        # In-memory search structures (refreshed atomically)
        self._embeddings: np.ndarray = np.empty((0, self.dim), dtype=np.float16)
        self._row_ids: np.ndarray = np.empty((0,), dtype=np.int64)
        self._years: np.ndarray = np.empty((0,), dtype=object)
        self._id_to_pos: dict[int, int] = {}
        self.reload_vectors()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS images (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    path TEXT UNIQUE NOT NULL,
                    filename TEXT NOT NULL,
                    rel_dir TEXT NOT NULL,
                    year TEXT,
                    mtime REAL NOT NULL,
                    size INTEGER NOT NULL,
                    width INTEGER NOT NULL DEFAULT 0,
                    height INTEGER NOT NULL DEFAULT 0,
                    date_taken TEXT,
                    vec_idx INTEGER NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_images_year ON images(year);
                CREATE INDEX IF NOT EXISTS idx_images_vec_idx ON images(vec_idx);

                CREATE TABLE IF NOT EXISTS failed_files (
                    path TEXT PRIMARY KEY,
                    mtime REAL NOT NULL,
                    error TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS skipped_files (
                    path TEXT PRIMARY KEY,
                    mtime REAL NOT NULL,
                    size INTEGER NOT NULL,
                    reason TEXT NOT NULL
                );
                """
            )

    def get_meta(self, key: str, default: Optional[str] = None) -> Optional[str]:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
            return row["value"] if row else default

    def set_meta(self, key: str, value: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO meta(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    def get_existing_files(self) -> dict[str, tuple[int, float, int]]:
        """Return {path: (id, mtime, size)} for all indexed images."""
        with self._connect() as conn:
            rows = conn.execute("SELECT id, path, mtime, size FROM images").fetchall()
            return {r["path"]: (r["id"], r["mtime"], r["size"]) for r in rows}

    def get_failed_files(self) -> dict[str, float]:
        with self._connect() as conn:
            rows = conn.execute("SELECT path, mtime FROM failed_files").fetchall()
            return {r["path"]: r["mtime"] for r in rows}

    def get_skipped_files(self) -> dict[str, tuple[float, int, str]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT path, mtime, size, reason FROM skipped_files"
            ).fetchall()
            return {r["path"]: (r["mtime"], r["size"], r["reason"]) for r in rows}

    def get_skipped_count(self) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM skipped_files").fetchone()
            return int(row["cnt"]) if row else 0

    def record_skipped(self, items: Iterable[tuple[str, float, int, str]]) -> None:
        batch = list(items)
        if not batch:
            return
        with self._connect() as conn:
            conn.executemany(
                "INSERT INTO skipped_files(path, mtime, size, reason) VALUES(?, ?, ?, ?) "
                "ON CONFLICT(path) DO UPDATE SET mtime = excluded.mtime, "
                "size = excluded.size, reason = excluded.reason",
                batch,
            )

    def clear_skipped(self) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM skipped_files")

    def record_failed(self, items: Iterable[tuple[str, float, str]]) -> None:
        batch = list(items)
        if not batch:
            return
        with self._connect() as conn:
            conn.executemany(
                "INSERT INTO failed_files(path, mtime, error) VALUES(?, ?, ?) "
                "ON CONFLICT(path) DO UPDATE SET mtime = excluded.mtime, error = excluded.error",
                batch,
            )

    def _next_vec_idx(self) -> int:
        if not self.emb_path.exists():
            return 0
        byte_size = self.emb_path.stat().st_size
        row_bytes = self.dim * 2
        return byte_size // row_bytes

    def add_batch(
        self,
        records: list[dict],
        embeddings: np.ndarray,
    ) -> int:
        """Append a batch of normalized float16 embeddings and upsert SQLite rows."""
        if not records:
            return 0
        arr = np.ascontiguousarray(embeddings, dtype=np.float16)
        if arr.ndim != 2 or arr.shape[0] != len(records) or arr.shape[1] != self.dim:
            raise ValueError(
                f"Expected embeddings shape ({len(records)}, {self.dim}), got {arr.shape}"
            )

        with self._lock:
            start_idx = self._next_vec_idx()
            with open(self.emb_path, "ab") as f:
                f.write(arr.tobytes())
                f.flush()

            sql_rows = []
            for offset, rec in enumerate(records):
                sql_rows.append(
                    (
                        rec["path"],
                        rec["filename"],
                        rec["rel_dir"],
                        rec["year"],
                        rec["mtime"],
                        rec["size"],
                        rec["width"],
                        rec["height"],
                        rec["date_taken"],
                        start_idx + offset,
                    )
                )

            with self._connect() as conn:
                conn.executemany(
                    """
                    INSERT INTO images(
                        path, filename, rel_dir, year, mtime, size,
                        width, height, date_taken, vec_idx
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(path) DO UPDATE SET
                        filename = excluded.filename,
                        rel_dir = excluded.rel_dir,
                        year = excluded.year,
                        mtime = excluded.mtime,
                        size = excluded.size,
                        width = excluded.width,
                        height = excluded.height,
                        date_taken = excluded.date_taken,
                        vec_idx = excluded.vec_idx
                    """,
                    sql_rows,
                )
        return len(records)

    def remove_paths(self, paths: Iterable[str]) -> int:
        path_list = list(paths)
        if not path_list:
            return 0
        with self._lock:
            with self._connect() as conn:
                removed = 0
                for i in range(0, len(path_list), 500):
                    chunk = path_list[i : i + 500]
                    placeholders = ",".join("?" for _ in chunk)
                    cur = conn.execute(
                        f"DELETE FROM images WHERE path IN ({placeholders})", chunk
                    )
                    removed += cur.rowcount
            return removed

    def reload_vectors(self) -> int:
        """Load active embeddings into contiguous RAM arrays for instant search."""
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(
                    "SELECT id, year, vec_idx FROM images ORDER BY id ASC"
                ).fetchall()

            if not rows or not self.emb_path.exists():
                self._embeddings = np.empty((0, self.dim), dtype=np.float16)
                self._row_ids = np.empty((0,), dtype=np.int64)
                self._years = np.empty((0,), dtype=object)
                self._id_to_pos = {}
                return 0

            raw = np.memmap(self.emb_path, dtype=np.float16, mode="r")
            total_slots = raw.size // self.dim
            matrix = raw[: total_slots * self.dim].reshape(total_slots, self.dim)

            valid_rows = [r for r in rows if 0 <= r["vec_idx"] < total_slots]
            if not valid_rows:
                self._embeddings = np.empty((0, self.dim), dtype=np.float16)
                self._row_ids = np.empty((0,), dtype=np.int64)
                self._years = np.empty((0,), dtype=object)
                self._id_to_pos = {}
                return 0

            vec_indices = np.fromiter((r["vec_idx"] for r in valid_rows), dtype=np.int64)
            # Copy active rows into contiguous float16 array for fast BLAS dot products
            emb = np.array(matrix[vec_indices], dtype=np.float16, copy=True)
            row_ids = np.fromiter((r["id"] for r in valid_rows), dtype=np.int64)
            years = np.array([r["year"] or "" for r in valid_rows], dtype=object)
            id_to_pos = {int(rid): idx for idx, rid in enumerate(row_ids)}

            self._embeddings = emb
            self._row_ids = row_ids
            self._years = years
            self._id_to_pos = id_to_pos
            return len(row_ids)

    @property
    def count(self) -> int:
        with self._lock:
            return int(self._row_ids.shape[0])

    def get_years(self) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT COALESCE(year, 'Okänt') AS y, COUNT(*) AS cnt
                FROM images
                GROUP BY y
                ORDER BY y DESC
                """
            ).fetchall()
            return [{"year": r["y"], "count": r["cnt"]} for r in rows]

    def get_by_id(self, image_id: int) -> Optional[ImageRecord]:
        with self._connect() as conn:
            r = conn.execute("SELECT * FROM images WHERE id = ?", (image_id,)).fetchone()
            if not r:
                return None
            return ImageRecord(
                id=r["id"],
                path=r["path"],
                filename=r["filename"],
                rel_dir=r["rel_dir"],
                year=r["year"],
                mtime=r["mtime"],
                size=r["size"],
                width=r["width"],
                height=r["height"],
                date_taken=r["date_taken"],
                vec_idx=r["vec_idx"],
            )

    def get_by_ids(self, image_ids: list[int]) -> dict[int, ImageRecord]:
        if not image_ids:
            return {}
        result: dict[int, ImageRecord] = {}
        with self._connect() as conn:
            for i in range(0, len(image_ids), 500):
                chunk = image_ids[i : i + 500]
                placeholders = ",".join("?" for _ in chunk)
                rows = conn.execute(
                    f"SELECT * FROM images WHERE id IN ({placeholders})", chunk
                ).fetchall()
                for r in rows:
                    result[r["id"]] = ImageRecord(
                        id=r["id"],
                        path=r["path"],
                        filename=r["filename"],
                        rel_dir=r["rel_dir"],
                        year=r["year"],
                        mtime=r["mtime"],
                        size=r["size"],
                        width=r["width"],
                        height=r["height"],
                        date_taken=r["date_taken"],
                        vec_idx=r["vec_idx"],
                    )
        return result

    def search_vectors(
        self,
        query_vec: np.ndarray,
        logit_scale: float,
        logit_bias: float,
        *,
        exclude_vec: Optional[np.ndarray] = None,
        year: Optional[str] = None,
        min_score: float = 0.0,
        limit: int = 120,
        offset: int = 0,
        sort: str = "relevance",
    ) -> tuple[list[tuple[int, float, float]], int]:
        """Compute cosine similarities and calibrated SigLIP probabilities.

        Returns: (list of (image_id, prob_0_1, cosine_sim), total_matching_count)
        """
        with self._lock:
            if self._embeddings.shape[0] == 0:
                return [], 0
            emb = self._embeddings
            row_ids = self._row_ids
            years = self._years

        # Filter by year before dot product if requested
        if year and year != "all":
            if year == "Okänt":
                mask = years == ""
            else:
                mask = years == year
            if not np.any(mask):
                return [], 0
            emb = emb[mask]
            row_ids = row_ids[mask]

        q = np.asarray(query_vec, dtype=np.float32)
        # Chunked float32 matmul keeps peak RAM low and uses fast SIMD BLAS
        n = emb.shape[0]
        sims = np.empty(n, dtype=np.float32)
        chunk = 8192
        for start in range(0, n, chunk):
            end = min(start + chunk, n)
            sims[start:end] = emb[start:end].astype(np.float32) @ q

        if exclude_vec is not None:
            ex = np.asarray(exclude_vec, dtype=np.float32)
            ex_sims = np.empty(n, dtype=np.float32)
            for start in range(0, n, chunk):
                end = min(start + chunk, n)
                ex_sims[start:end] = emb[start:end].astype(np.float32) @ ex
            # Penalize images matching the excluded concept
            logits = (sims - 0.65 * np.maximum(ex_sims, 0.0)) * logit_scale + logit_bias
        else:
            logits = sims * logit_scale + logit_bias

        # Numerically stable sigmoid -> calibrated probability in [0, 1]
        probs = 1.0 / (1.0 + np.exp(-np.clip(logits, -30.0, 30.0)))

        if min_score > 0.0:
            keep = probs >= min_score
            if not np.any(keep):
                return [], 0
            probs = probs[keep]
            sims = sims[keep]
            row_ids = row_ids[keep]

        total = int(row_ids.shape[0])
        if total == 0:
            return [], 0

        if sort == "newest":
            # Sort by id descending within filtered set (metadata date sort happens in caller if needed)
            order = np.argsort(-probs, kind="mergesort")
        else:
            k = min(offset + limit, total)
            if k < total:
                part = np.argpartition(-probs, k - 1)[:k]
                order = part[np.argsort(-probs[part])]
            else:
                order = np.argsort(-probs)

        page = order[offset : offset + limit]
        results = [
            (int(row_ids[i]), float(probs[i]), float(sims[i]))
            for i in page
        ]
        return results, total

    def get_embedding_by_id(self, image_id: int) -> Optional[np.ndarray]:
        with self._lock:
            pos = self._id_to_pos.get(image_id)
            if pos is None:
                return None
            return self._embeddings[pos].astype(np.float32).copy()

    def search_similar(
        self,
        image_id: int,
        *,
        year: Optional[str] = None,
        limit: int = 80,
    ) -> list[tuple[int, float]]:
        vec = self.get_embedding_by_id(image_id)
        if vec is None:
            return []
        with self._lock:
            emb = self._embeddings
            row_ids = self._row_ids
            years = self._years

        if year and year != "all":
            mask = (years == "") if year == "Okänt" else (years == year)
            if not np.any(mask):
                return []
            emb = emb[mask]
            row_ids = row_ids[mask]

        n = emb.shape[0]
        sims = np.empty(n, dtype=np.float32)
        chunk = 8192
        for start in range(0, n, chunk):
            end = min(start + chunk, n)
            sims[start:end] = emb[start:end].astype(np.float32) @ vec

        k = min(limit + 1, n)
        part = np.argpartition(-sims, k - 1)[:k]
        order = part[np.argsort(-sims[part])]
        out = []
        for idx in order:
            rid = int(row_ids[idx])
            if rid == image_id:
                continue
            out.append((rid, float(sims[idx])))
            if len(out) >= limit:
                break
        return out
