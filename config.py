"""Configuration for HittaJulen – local AI image content search."""
from pathlib import Path
import os

APP_DIR = Path(__file__).resolve().parent
DATA_DIR = APP_DIR / "data"
THUMBS_DIR = DATA_DIR / "thumbs"
DB_PATH = DATA_DIR / "index.sqlite"
EMBEDDINGS_PATH = DATA_DIR / "embeddings.f16"

# Default source folder (strictly read-only – HittaJulen never modifies your photos)
DEFAULT_IMAGE_ROOT = Path(
    os.environ.get("BILDSOK_ROOT")
    or os.environ.get("HITTAJULEN_ROOT")
    or (Path.home() / "Pictures")
)

# Multilingual vision-language model (native Swedish + English support)
MODEL_ID = os.environ.get("BILDSOK_MODEL", "google/siglip2-so400m-patch16-256")
EMBEDDING_DIM = 1152

# Supported still-image formats (lowercased suffixes)
IMAGE_EXTENSIONS = frozenset({
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".bmp",
    ".gif",
    ".tif",
    ".tiff",
    ".jfif",
})

# Indexing performance tuning (auto-scales smoothly on GPU or CPU)
INDEX_BATCH_SIZE = int(os.environ.get("BILDSOK_BATCH_SIZE", "64"))
LOADER_WORKERS = int(os.environ.get("BILDSOK_WORKERS", "8"))
SAVE_EVERY_N = 512

# Server settings (localhost only for privacy)
HOST = "127.0.0.1"
PORT = int(os.environ.get("BILDSOK_PORT", "8765"))

DATA_DIR.mkdir(parents=True, exist_ok=True)
THUMBS_DIR.mkdir(parents=True, exist_ok=True)
