"""Resumable, read-only, multi-threaded GPU image indexer."""
from __future__ import annotations

import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Optional

import numpy as np
from PIL import Image, ImageOps, ExifTags

from config import (
    DEFAULT_IMAGE_ROOT,
    IMAGE_EXTENSIONS,
    INDEX_BATCH_SIZE,
    LOADER_WORKERS,
    MODEL_ID,
    SAVE_EVERY_N,
)
from engine import EmbeddingEngine
from storage import ImageStore

# Allow Pillow to read large panoramas without raising DecompressionBombError
Image.MAX_IMAGE_PIXELS = 250_000_000

YEAR_RE = re.compile(r"\b(19[89]\d|20[0-3]\d)\b")
SCREENSHOT_NAME_RE = re.compile(r"(screenshot|skärmbild|skärmdump|screen[_\-\s]?shot)", re.IGNORECASE)
EXIF_MAKE = 271
EXIF_MODEL = 272
EXIF_DATETIME_ORIGINAL = 36867
EXIF_DATETIME = 306


@dataclass
class IndexProgress:
    running: bool = False
    phase: str = "idle"  # idle | scanning | loading_model | indexing | done | stopped | error
    root: str = str(DEFAULT_IMAGE_ROOT)
    total_on_disk: int = 0
    already_indexed: int = 0
    to_process: int = 0
    processed_this_run: int = 0
    skipped_this_run: int = 0
    failed_this_run: int = 0
    removed_stale: int = 0
    skip_text_screenshots: bool = True
    images_per_sec: float = 0.0
    eta_seconds: Optional[float] = None
    current_file: str = ""
    error: Optional[str] = None
    started_at: Optional[float] = None


def _extract_year(rel_path: Path, exif_date: Optional[str], mtime: float) -> Optional[str]:
    # 1. Top-level folder name like "2024"
    if rel_path.parts:
        top = rel_path.parts[0]
        if len(top) == 4 and top.isdigit() and 1970 <= int(top) <= 2099:
            return top
    # 2. EXIF DateTimeOriginal ("YYYY:MM:DD HH:MM:SS")
    if exif_date and len(exif_date) >= 4 and exif_date[:4].isdigit():
        return exif_date[:4]
    # 3. Any 4-digit year in relative path
    m = YEAR_RE.search(str(rel_path))
    if m:
        return m.group(1)
    # 4. File mtime fallback
    try:
        return time.strftime("%Y", time.localtime(mtime))
    except Exception:
        return None


def _load_one_image(
    item: tuple[Path, Path, float, int]
) -> tuple[Optional[Image.Image], Optional[dict], Optional[tuple[str, float, str]]]:
    """Decode & orient one image on a worker thread (strictly read-only)."""
    full_path, root, mtime, size = item
    path_str = str(full_path)
    try:
        rel = full_path.relative_to(root)
    except ValueError:
        rel = Path(full_path.name)

    try:
        with Image.open(full_path) as img:
            # Read lightweight metadata before prescaling
            orig_w, orig_h = img.size
            exif_date: Optional[str] = None
            has_camera_exif = False
            try:
                exif = img.getexif()
                if exif:
                    raw_dt = exif.get(EXIF_DATETIME_ORIGINAL) or exif.get(EXIF_DATETIME)
                    if isinstance(raw_dt, str) and len(raw_dt) >= 10:
                        exif_date = raw_dt[:10].replace(":", "-")
                    if exif.get(EXIF_MAKE) or exif.get(EXIF_MODEL):
                        has_camera_exif = True
            except Exception:
                pass

            # Fast libjpeg DCT downscale (4x-8x faster on 12MP+ JPEGs)
            if getattr(img, "format", None) == "JPEG":
                try:
                    img.draft("RGB", (512, 512))
                except Exception:
                    pass

            img = ImageOps.exif_transpose(img)
            if img.mode != "RGB":
                img = img.convert("RGB")
            # Resize close to SigLIP2 target so tensor collation is super fast
            if max(img.size) > 384:
                img.thumbnail((384, 384), Image.Resampling.BILINEAR)
            img.load()
            rgb_copy = img.copy()

        year = _extract_year(rel, exif_date, mtime)
        rel_dir = str(rel.parent) if str(rel.parent) != "." else ""
        rec = {
            "path": path_str,
            "filename": full_path.name,
            "rel_dir": rel_dir,
            "year": year,
            "mtime": mtime,
            "size": size,
            "width": int(orig_w),
            "height": int(orig_h),
            "date_taken": exif_date,
            "has_camera_exif": has_camera_exif,
            "screenshot_name_hint": bool(SCREENSHOT_NAME_RE.search(path_str)),
        }
        return rgb_copy, rec, None
    except Exception as exc:
        return None, None, (path_str, mtime, f"{type(exc).__name__}: {exc}")


class BackgroundIndexer:
    """Runs incremental indexing in a background thread with live progress."""

    def __init__(self, store: ImageStore, engine: EmbeddingEngine) -> None:
        self.store = store
        self.engine = engine
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._progress = IndexProgress()

    def get_progress(self) -> dict:
        with self._lock:
            return asdict(self._progress)

    def start(
        self,
        root: Path = DEFAULT_IMAGE_ROOT,
        limit: Optional[int] = None,
        skip_text_screenshots: bool = True,
    ) -> bool:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return False
            self._stop_event.clear()
            self._progress = IndexProgress(
                running=True,
                phase="scanning",
                root=str(root),
                skip_text_screenshots=skip_text_screenshots,
                started_at=time.time(),
            )
            self._thread = threading.Thread(
                target=self._run,
                args=(Path(root), limit, skip_text_screenshots),
                name="bildsok-indexer",
                daemon=True,
            )
            self._thread.start()
            return True

    def stop(self) -> None:
        self._stop_event.set()

    def wait(self) -> None:
        t = self._thread
        if t is not None:
            t.join()

    def _scan_files(self, root: Path) -> list[tuple[Path, float, int]]:
        found: list[tuple[Path, float, int]] = []
        stack = [root]
        while stack and not self._stop_event.is_set():
            current = stack.pop()
            try:
                with os.scandir(current) as it:
                    for entry in it:
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                stack.append(Path(entry.path))
                            elif entry.is_file(follow_symlinks=False):
                                ext = os.path.splitext(entry.name)[1].lower()
                                if ext in IMAGE_EXTENSIONS:
                                    st = entry.stat(follow_symlinks=False)
                                    found.append((Path(entry.path), st.st_mtime, st.st_size))
                        except OSError:
                            continue
            except OSError:
                continue
        found.sort(key=lambda x: str(x[0]), reverse=True)
        return found

    def _run(
        self,
        root: Path,
        limit: Optional[int],
        skip_text_screenshots: bool = True,
    ) -> None:
        try:
            if not root.exists():
                with self._lock:
                    self._progress.phase = "error"
                    self._progress.error = f"Katalogen hittades inte: {root}"
                    self._progress.running = False
                return

            all_files = self._scan_files(root)
            if self._stop_event.is_set():
                self._finish_stopped()
                return

            existing = self.store.get_existing_files()
            failed = self.store.get_failed_files()
            skipped = self.store.get_skipped_files() if skip_text_screenshots else {}

            disk_paths = {str(p) for p, _, _ in all_files}
            stale_paths = [p for p in existing if p not in disk_paths]
            removed = self.store.remove_paths(stale_paths) if stale_paths else 0

            todo: list[tuple[Path, Path, float, int]] = []
            already = 0
            for p, mtime, size in all_files:
                ps = str(p)
                prev = existing.get(ps)
                if prev is not None and abs(prev[1] - mtime) < 1.0 and prev[2] == size:
                    already += 1
                    continue
                prev_fail = failed.get(ps)
                if prev_fail is not None and abs(prev_fail - mtime) < 1.0:
                    continue
                prev_skip = skipped.get(ps)
                if (
                    skip_text_screenshots
                    and prev_skip is not None
                    and abs(prev_skip[0] - mtime) < 1.0
                    and prev_skip[1] == size
                ):
                    continue
                todo.append((p, root, mtime, size))

            if limit is not None and limit > 0:
                todo = todo[:limit]

            with self._lock:
                self._progress.total_on_disk = len(all_files)
                self._progress.already_indexed = already
                self._progress.to_process = len(todo)
                self._progress.removed_stale = removed
                self._progress.phase = "loading_model" if todo else "done"

            self.store.set_meta("root", str(root))
            self.store.set_meta("model_id", MODEL_ID)
            self.store.set_meta("total_on_disk", str(len(all_files)))

            if removed > 0 and not todo:
                self.store.reload_vectors()

            if not todo:
                with self._lock:
                    self._progress.running = False
                    self._progress.phase = "done"
                return

            self.engine.ensure_loaded()
            if self._stop_event.is_set():
                self._finish_stopped()
                return

            with self._lock:
                self._progress.phase = "indexing"

            t_start = time.time()
            processed = 0
            skipped_count = 0
            failed_count = 0
            pending_recs: list[dict] = []
            pending_embs: list[np.ndarray] = []
            pending_skipped: list[tuple[str, float, int, str]] = []
            pending_failed: list[tuple[str, float, str]] = []
            since_reload = 0

            batches = [
                todo[i : i + INDEX_BATCH_SIZE]
                for i in range(0, len(todo), INDEX_BATCH_SIZE)
            ]

            with ThreadPoolExecutor(max_workers=LOADER_WORKERS) as pool:
                next_futures = [pool.submit(_load_one_image, item) for item in batches[0]]

                for batch_idx in range(len(batches)):
                    if self._stop_event.is_set():
                        break

                    current_futures = next_futures
                    # Prefetch next batch on CPU threads while GPU encodes the current batch
                    if batch_idx + 1 < len(batches) and not self._stop_event.is_set():
                        next_futures = [
                            pool.submit(_load_one_image, item)
                            for item in batches[batch_idx + 1]
                        ]
                    else:
                        next_futures = []

                    decoded = [f.result() for f in current_futures]

                    imgs: list[Image.Image] = []
                    recs: list[dict] = []
                    for img, rec, err in decoded:
                        if err is not None:
                            pending_failed.append(err)
                            failed_count += 1
                        elif img is not None and rec is not None:
                            imgs.append(img)
                            recs.append(rec)

                    if imgs:
                        embs = self.engine.encode_images(imgs)
                        if skip_text_screenshots:
                            is_ss = self.engine.detect_text_screenshots(
                                embs,
                                [bool(r["has_camera_exif"]) for r in recs],
                                [bool(r["screenshot_name_hint"]) for r in recs],
                            )
                            keep_indices: list[int] = []
                            for idx_i, flagged in enumerate(is_ss):
                                if flagged:
                                    r = recs[idx_i]
                                    pending_skipped.append(
                                        (r["path"], r["mtime"], r["size"], "screenshot_text")
                                    )
                                    skipped_count += 1
                                else:
                                    keep_indices.append(idx_i)
                            if keep_indices:
                                kept_recs = [recs[i] for i in keep_indices]
                                kept_embs = embs[keep_indices]
                                pending_recs.extend(kept_recs)
                                pending_embs.append(kept_embs)
                                processed += len(kept_recs)
                                since_reload += len(kept_recs)
                        else:
                            pending_recs.extend(recs)
                            pending_embs.append(embs)
                            processed += len(imgs)
                            since_reload += len(imgs)

                    # Flush periodically to SQLite + embeddings.f16 and refresh search RAM
                    if (
                        len(pending_recs) >= SAVE_EVERY_N
                        or len(pending_skipped) >= SAVE_EVERY_N
                        or batch_idx + 1 >= len(batches)
                    ):
                        self._flush(pending_recs, pending_embs, pending_skipped, pending_failed)
                        pending_recs.clear()
                        pending_embs.clear()
                        pending_skipped.clear()
                        pending_failed.clear()
                        if since_reload >= 1024:
                            self.store.reload_vectors()
                            since_reload = 0

                    elapsed = max(time.time() - t_start, 0.001)
                    done_count = processed + skipped_count + failed_count
                    rate = done_count / elapsed
                    remaining = max(len(todo) - done_count, 0)
                    eta = remaining / rate if rate > 0 else None

                    with self._lock:
                        self._progress.processed_this_run = processed
                        self._progress.skipped_this_run = skipped_count
                        self._progress.failed_this_run = failed_count
                        self._progress.images_per_sec = round(rate, 1)
                        self._progress.eta_seconds = round(eta, 1) if eta is not None else None
                        if recs:
                            self._progress.current_file = recs[-1]["rel_dir"] or recs[-1]["filename"]

            # Final flush if stopped mid-batch
            if pending_recs or pending_skipped or pending_failed:
                self._flush(pending_recs, pending_embs, pending_skipped, pending_failed)
            self.store.reload_vectors()

            with self._lock:
                self._progress.running = False
                self._progress.phase = "stopped" if self._stop_event.is_set() else "done"
                self._progress.eta_seconds = 0.0 if not self._stop_event.is_set() else None

        except Exception as exc:
            with self._lock:
                self._progress.running = False
                self._progress.phase = "error"
                self._progress.error = str(exc)

    def _flush(
        self,
        recs: list[dict],
        embs_list: list[np.ndarray],
        skipped_items: list[tuple[str, float, int, str]],
        failed_items: list[tuple[str, float, str]],
    ) -> None:
        if recs and embs_list:
            stacked = np.concatenate(embs_list, axis=0)
            self.store.add_batch(recs, stacked)
        if skipped_items:
            self.store.record_skipped(skipped_items)
        if failed_items:
            self.store.record_failed(failed_items)

    def purge_existing_text_screenshots(self) -> int:
        """Remove already-indexed text screenshots and mark them as skipped."""
        self.engine.ensure_loaded()
        with self.store._lock:
            if self.store._embeddings.shape[0] == 0:
                return 0
            emb = self.store._embeddings.copy()
            row_ids = [int(x) for x in self.store._row_ids]

        recs_map = self.store.get_by_ids(row_ids)
        ordered_recs = [recs_map[rid] for rid in row_ids if rid in recs_map]
        if len(ordered_recs) != len(row_ids):
            return 0

        def _has_cam_exif(path_str: str) -> bool:
            try:
                with Image.open(path_str) as im:
                    ex = im.getexif()
                    return bool(ex and (ex.get(EXIF_MAKE) or ex.get(EXIF_MODEL)))
            except Exception:
                return False

        with ThreadPoolExecutor(max_workers=LOADER_WORKERS) as pool:
            cam_flags = list(pool.map(_has_cam_exif, [r.path for r in ordered_recs]))

        name_hints = [bool(SCREENSHOT_NAME_RE.search(r.path)) for r in ordered_recs]
        is_ss = self.engine.detect_text_screenshots(emb, cam_flags, name_hints)

        to_remove: list[str] = []
        to_skip: list[tuple[str, float, int, str]] = []
        for rec, flagged in zip(ordered_recs, is_ss):
            if flagged:
                to_remove.append(rec.path)
                to_skip.append((rec.path, rec.mtime, rec.size, "screenshot_text"))

        if to_remove:
            self.store.remove_paths(to_remove)
            self.store.record_skipped(to_skip)
            self.store.reload_vectors()
        return len(to_remove)

    def _finish_stopped(self) -> None:
        with self._lock:
            self._progress.running = False
            self._progress.phase = "stopped"
