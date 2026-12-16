"""FastAPI local web server for Bildsök (strictly read-only on photo folder)."""
from __future__ import annotations

import csv
import io
import mimetypes
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from config import APP_DIR, DEFAULT_IMAGE_ROOT, HOST, MODEL_ID, PORT
from engine import EmbeddingEngine
from indexer import BackgroundIndexer
from storage import ImageStore
from thumbs import get_or_create_thumbnail

STATIC_DIR = APP_DIR / "static"

app = FastAPI(title="HittaJulen", version="1.0.0")
store = ImageStore()
engine = EmbeddingEngine()
indexer = BackgroundIndexer(store, engine)


class IndexStartRequest(BaseModel):
    root: Optional[str] = None
    limit: Optional[int] = None
    skip_text_screenshots: bool = True


class SetRootRequest(BaseModel):
    root: str


def _format_size(num_bytes: int) -> str:
    if num_bytes < 1024:
        return f"{num_bytes} B"
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.1f} KB"
    return f"{num_bytes / (1024 * 1024):.1f} MB"


def _record_to_dict(rec, score: Optional[float] = None, similarity: Optional[float] = None) -> dict:
    return {
        "id": rec.id,
        "path": rec.path,
        "filename": rec.filename,
        "rel_dir": rec.rel_dir,
        "year": rec.year or "Okänt",
        "date_taken": rec.date_taken,
        "mtime": rec.mtime,
        "size": rec.size,
        "size_label": _format_size(rec.size),
        "width": rec.width,
        "height": rec.height,
        "score": round(score, 5) if score is not None else None,
        "similarity": round(similarity, 4) if similarity is not None else None,
        "thumb_url": f"/api/thumb/{rec.id}",
        "image_url": f"/api/image/{rec.id}",
    }


def _current_root() -> Path:
    saved = store.get_meta("root")
    return Path(saved) if saved else DEFAULT_IMAGE_ROOT


@app.get("/api/status")
def api_status():
    progress = indexer.get_progress()
    total_disk_meta = store.get_meta("total_on_disk")
    root_meta = str(_current_root())
    return {
        "indexed_count": store.count,
        "skipped_count": store.get_skipped_count(),
        "total_on_disk": progress["total_on_disk"] or (int(total_disk_meta) if total_disk_meta else 0),
        "root": root_meta,
        "model_id": MODEL_ID,
        "model_loaded": engine.is_loaded,
        "model_loading": engine.is_loading,
        "model_error": engine.load_error,
        "device": engine.device_name,
        "years": store.get_years(),
        "indexer": progress,
    }


@app.post("/api/root")
def api_set_root(req: SetRootRequest):
    p = Path(req.root.strip()).expanduser()
    if not p.exists() or not p.is_dir():
        raise HTTPException(status_code=400, detail=f"Katalogen hittades inte: {p}")
    store.set_meta("root", str(p))
    return {"ok": True, "root": str(p)}


@app.post("/api/pick-folder")
def api_pick_folder():
    """Open a native OS folder picker dialog and return the chosen folder."""
    initial = str(_current_root())
    script = (
        "import tkinter as tk; from tkinter import filedialog; "
        "r = tk.Tk(); r.withdraw(); r.attributes('-topmost', True); "
        f"p = filedialog.askdirectory(title='Välj bildmapp för HittaJulen', initialdir={initial!r}); "
        "print(p or ''); r.destroy()"
    )
    try:
        proc = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            timeout=120,
        )
        chosen = proc.stdout.strip()
        if not chosen:
            return {"cancelled": True, "root": initial}
        p = Path(chosen)
        if not p.exists() or not p.is_dir():
            raise HTTPException(status_code=400, detail=f"Ogiltig mapp: {chosen}")
        store.set_meta("root", str(p))
        return {"cancelled": False, "root": str(p)}
    except subprocess.TimeoutExpired:
        return {"cancelled": True, "root": initial}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Kunde inte öppna mappväljaren: {exc}")


@app.post("/api/index/start")
def api_index_start(req: Optional[IndexStartRequest] = None):
    root = Path(req.root) if (req and req.root) else _current_root()
    limit = req.limit if req else None
    skip_ss = req.skip_text_screenshots if req else True
    started = indexer.start(root=root, limit=limit, skip_text_screenshots=skip_ss)
    return {"started": started, "indexer": indexer.get_progress()}


@app.post("/api/index/purge-screenshots")
def api_purge_screenshots():
    removed = indexer.purge_existing_text_screenshots()
    return {"removed": removed, "indexed_count": store.count, "skipped_count": store.get_skipped_count()}


@app.post("/api/index/stop")
def api_index_stop():
    indexer.stop()
    return {"stopping": True, "indexer": indexer.get_progress()}


@app.get("/api/search")
def api_search(
    q: str = Query(default="", description="Sökfråga på svenska eller engelska"),
    exclude: str = Query(default="", description="Uteslut begrepp"),
    year: str = Query(default="all", description="Filtrera på år"),
    min_score: float = Query(default=0.015, ge=0.0, le=1.0),
    limit: int = Query(default=120, ge=1, le=2000),
    offset: int = Query(default=0, ge=0),
    sort: str = Query(default="relevance", pattern="^(relevance|newest|oldest)$"),
):
    t0 = time.perf_counter()
    q_clean = q.strip()
    ex_clean = exclude.strip()

    if store.count == 0:
        return {
            "query": q_clean,
            "total": 0,
            "items": [],
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
        }

    # Browse mode when no query is entered
    if not q_clean:
        with store._connect() as conn:
            params: list = []
            where = ""
            if year and year != "all":
                if year == "Okänt":
                    where = "WHERE year IS NULL OR year = ''"
                else:
                    where = "WHERE year = ?"
                    params.append(year)
            total = conn.execute(f"SELECT COUNT(*) FROM images {where}", params).fetchone()[0]
            order_sql = "ORDER BY COALESCE(date_taken, '') ASC, mtime ASC" if sort == "oldest" else "ORDER BY COALESCE(date_taken, '') DESC, mtime DESC"
            rows = conn.execute(
                f"SELECT * FROM images {where} {order_sql} LIMIT ? OFFSET ?",
                [*params, limit, offset],
            ).fetchall()
        items = [
            {
                "id": r["id"],
                "path": r["path"],
                "filename": r["filename"],
                "rel_dir": r["rel_dir"],
                "year": r["year"] or "Okänt",
                "date_taken": r["date_taken"],
                "mtime": r["mtime"],
                "size": r["size"],
                "size_label": _format_size(r["size"]),
                "width": r["width"],
                "height": r["height"],
                "score": None,
                "similarity": None,
                "thumb_url": f"/api/thumb/{r['id']}",
                "image_url": f"/api/image/{r['id']}",
            }
            for r in rows
        ]
        return {
            "query": "",
            "total": total,
            "items": items,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
        }

    q_vec = engine.encode_text(q_clean)
    ex_vec = engine.encode_text(ex_clean) if ex_clean else None

    # If user wants date sorting on search results, retrieve top matching pool first
    if sort in ("newest", "oldest"):
        pool_limit = min(max(limit + offset, 1000), 5000)
        hits, total = store.search_vectors(
            q_vec,
            engine.logit_scale,
            engine.logit_bias,
            exclude_vec=ex_vec,
            year=year,
            min_score=min_score,
            limit=pool_limit,
            offset=0,
            sort="relevance",
        )
        records = store.get_by_ids([h[0] for h in hits])
        enriched = []
        for img_id, prob, sim in hits:
            rec = records.get(img_id)
            if rec:
                enriched.append(_record_to_dict(rec, prob, sim))
        enriched.sort(
            key=lambda x: (x["date_taken"] or "", x["mtime"]),
            reverse=(sort == "newest"),
        )
        items = enriched[offset : offset + limit]
    else:
        hits, total = store.search_vectors(
            q_vec,
            engine.logit_scale,
            engine.logit_bias,
            exclude_vec=ex_vec,
            year=year,
            min_score=min_score,
            limit=limit,
            offset=offset,
            sort="relevance",
        )
        records = store.get_by_ids([h[0] for h in hits])
        items = []
        for img_id, prob, sim in hits:
            rec = records.get(img_id)
            if rec:
                items.append(_record_to_dict(rec, prob, sim))

    return {
        "query": q_clean,
        "exclude": ex_clean,
        "total": total,
        "items": items,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
    }


@app.get("/api/similar/{image_id}")
def api_similar(
    image_id: int,
    year: str = Query(default="all"),
    limit: int = Query(default=80, ge=1, le=500),
):
    t0 = time.perf_counter()
    source = store.get_by_id(image_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Bilden hittades inte i indexet")
    hits = store.search_similar(image_id, year=year, limit=limit)
    records = store.get_by_ids([h[0] for h in hits])
    items = []
    for rid, sim in hits:
        rec = records.get(rid)
        if rec:
            # Map cosine sim [0,1] cleanly to display score
            items.append(_record_to_dict(rec, score=max(sim, 0.0), similarity=sim))
    return {
        "source": _record_to_dict(source),
        "total": len(items),
        "items": items,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
    }


@app.get("/api/export")
def api_export(
    q: str = Query(default=""),
    exclude: str = Query(default=""),
    year: str = Query(default="all"),
    min_score: float = Query(default=0.015, ge=0.0, le=1.0),
    limit: int = Query(default=500, ge=1, le=10000),
    fmt: str = Query(default="txt", pattern="^(txt|csv)$"),
):
    q_clean = q.strip()
    if not q_clean:
        raise HTTPException(status_code=400, detail="Ange en sökfråga för att exportera.")

    q_vec = engine.encode_text(q_clean)
    ex_vec = engine.encode_text(exclude.strip()) if exclude.strip() else None
    hits, _ = store.search_vectors(
        q_vec,
        engine.logit_scale,
        engine.logit_bias,
        exclude_vec=ex_vec,
        year=year,
        min_score=min_score,
        limit=limit,
        offset=0,
    )
    records = store.get_by_ids([h[0] for h in hits])
    safe_name = "".join(c if c.isalnum() or c in "-_" else "_" for c in q_clean.lower())[:40] or "sokning"

    if fmt == "csv":
        buf = io.StringIO()
        # UTF-8 BOM so Windows Excel opens å/ä/ö cleanly
        buf.write("\ufeff")
        writer = csv.writer(buf, delimiter=";")
        writer.writerow(["Sökväg", "Filnamn", "Mapp", "År", "Datum", "Matchning (%)", "Likhet"])
        for img_id, prob, sim in hits:
            rec = records.get(img_id)
            if rec:
                writer.writerow([
                    rec.path,
                    rec.filename,
                    rec.rel_dir,
                    rec.year or "",
                    rec.date_taken or "",
                    f"{prob * 100:.2f}",
                    f"{sim:.4f}",
                ])
        return Response(
            content=buf.getvalue().encode("utf-8"),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="hittajulen_{safe_name}.csv"'},
        )

    lines = [records[img_id].path for img_id, _, _ in hits if img_id in records]
    return PlainTextResponse(
        content="\r\n".join(lines),
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="hittajulen_{safe_name}.txt"'},
    )


@app.get("/api/thumb/{image_id}")
def api_thumb(image_id: int):
    rec = store.get_by_id(image_id)
    if rec is None:
        raise HTTPException(status_code=404, detail="Not found")
    thumb = get_or_create_thumbnail(rec.path, rec.mtime)
    if thumb is None:
        raise HTTPException(status_code=404, detail="Could not generate thumbnail")
    return FileResponse(
        thumb,
        media_type="image/webp",
        headers={"Cache-Control": "public, max-age=604800"},
    )


@app.get("/api/image/{image_id}")
def api_image(image_id: int):
    rec = store.get_by_id(image_id)
    if rec is None:
        raise HTTPException(status_code=404, detail="Not found")
    p = Path(rec.path)
    if not p.exists():
        raise HTTPException(status_code=404, detail="File no longer exists on disk")
    media_type, _ = mimetypes.guess_type(str(p))
    return FileResponse(
        p,
        media_type=media_type or "application/octet-stream",
        headers={"Cache-Control": "private, max-age=3600"},
    )


@app.post("/api/reveal/{image_id}")
def api_reveal(image_id: int):
    """Highlight the image file in the OS file manager (strictly read-only)."""
    rec = store.get_by_id(image_id)
    if rec is None:
        raise HTTPException(status_code=404, detail="Not found")
    p = Path(rec.path)
    if not p.exists():
        raise HTTPException(status_code=404, detail="Filen finns inte längre på disken")
    if sys.platform == "win32":
        subprocess.Popen(["explorer.exe", f"/select,{p}"])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(p)])
    else:
        subprocess.Popen(["xdg-open", str(p.parent)])
    return {"ok": True, "path": str(p)}


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
def index_page():
    return FileResponse(STATIC_DIR / "index.html")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("server:app", host=HOST, port=PORT, log_level="info")
