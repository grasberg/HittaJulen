"""Command-line indexer for Bildsök (also usable directly from the web UI)."""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from config import DEFAULT_IMAGE_ROOT
from engine import EmbeddingEngine
from indexer import BackgroundIndexer
from storage import ImageStore


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Indexera bilder i en katalog (skrivskyddat) för lokal AI-bildsökning."
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=DEFAULT_IMAGE_ROOT,
        help=f"Katalog med bilder (standard: {DEFAULT_IMAGE_ROOT})",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Valfritt maxantal nya bilder att indexera (t.ex. för snabbtest)",
    )
    parser.add_argument(
        "--include-text-screenshots",
        action="store_true",
        help="Inkludera även skärmdumpar med text (standard är att hoppa över dem)",
    )
    args = parser.parse_args()

    store = ImageStore()
    engine = EmbeddingEngine()
    indexer = BackgroundIndexer(store, engine)

    skip_ss = not args.include_text_screenshots
    print(f"Startar indexering av: {args.root} (hoppa över skärmdumpar med text: {'ja' if skip_ss else 'nej'})")
    indexer.start(root=args.root, limit=args.limit, skip_text_screenshots=skip_ss)

    try:
        while True:
            p = indexer.get_progress()
            phase = p["phase"]
            if phase == "indexing":
                done = p["processed_this_run"] + p["skipped_this_run"] + p["failed_this_run"]
                total = p["to_process"]
                pct = (done / total * 100) if total else 100.0
                eta = p["eta_seconds"]
                eta_str = f"{int(eta // 60)}m {int(eta % 60):02d}s" if eta is not None else "--"
                sys.stdout.write(
                    f"\r[{pct:5.1f}%] {done}/{total} | {p['images_per_sec']:5.1f} bilder/s | "
                    f"Kvar: {eta_str} | Skärmdumpar hoppade över: {p['skipped_this_run']} | Fel: {p['failed_this_run']}   "
                )
                sys.stdout.flush()
            elif phase in ("scanning", "loading_model"):
                sys.stdout.write(f"\rFas: {phase}...   ")
                sys.stdout.flush()

            if not p["running"]:
                print()
                if phase == "error":
                    print(f"FEL: {p['error']}", file=sys.stderr)
                    sys.exit(1)
                print(
                    f"Klart ({phase})! Totalt i index: {store.count} bilder "
                    f"(nya: {p['processed_this_run']}, skärmdumpar hoppade över: {p['skipped_this_run']}, fel: {p['failed_this_run']})."
                )
                break
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("\nAvbryter och sparar framsteg...")
        indexer.stop()
        indexer.wait()
        print(f"Sparat! Totalt i index: {store.count} bilder.")


if __name__ == "__main__":
    main()
