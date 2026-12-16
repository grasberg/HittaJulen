"""On-demand thumbnail generator with local disk cache (never touches originals)."""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Optional

from PIL import Image, ImageOps

from config import THUMBS_DIR

THUMB_MAX_PX = 400
THUMB_QUALITY = 82


def _thumb_path(source_path: str, mtime: float) -> Path:
    key = f"{source_path}|{int(mtime)}".encode("utf-8", errors="ignore")
    digest = hashlib.blake2b(key, digest_size=12).hexdigest()
    sub = THUMBS_DIR / digest[:2]
    sub.mkdir(parents=True, exist_ok=True)
    return sub / f"{digest}.webp"


def get_or_create_thumbnail(source_path: str, mtime: float) -> Optional[Path]:
    """Return path to a cached WebP thumbnail, creating it if missing."""
    dst = _thumb_path(source_path, mtime)
    if dst.exists():
        return dst

    src = Path(source_path)
    if not src.exists():
        return None

    try:
        with Image.open(src) as img:
            # Fast JPEG DCT prescaling before full decode
            if getattr(img, "format", None) == "JPEG":
                try:
                    img.draft("RGB", (THUMB_MAX_PX * 2, THUMB_MAX_PX * 2))
                except Exception:
                    pass
            img = ImageOps.exif_transpose(img)
            if img.mode not in ("RGB", "RGBA"):
                img = img.convert("RGB")
            img.thumbnail((THUMB_MAX_PX, THUMB_MAX_PX), Image.Resampling.LANCZOS)
            tmp = dst.with_suffix(".tmp.webp")
            img.save(tmp, format="WEBP", quality=THUMB_QUALITY, method=4)
            tmp.replace(dst)
        return dst
    except Exception:
        return None
