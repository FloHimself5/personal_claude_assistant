"""`uv run health-export [--from YYYY-MM-DD] [--to YYYY-MM-DD] [--format csv|json]`: the long-term health
archive into the library (category ``health``), e.g. ~/Jarvis Library/health/2026-12-10_health-….csv."""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path
from typing import Any

from .archive import HealthArchive
from .query import export_csv, export_json, parse_date

CATEGORY = "health"


def export_to_library(
    archive: HealthArchive, library: Any, start: date | None, end: date | None, fmt: str = "csv"
) -> tuple[Path, bool]:
    """Write the export into <library root>/health and index it; returns (path, created)."""
    end = end or date.today()
    start = start or date.fromisoformat(archive.first_date() or end.isoformat())
    text = export_csv(archive, start, end) if fmt == "csv" else export_json(archive, start, end)
    folder = library.root / CATEGORY
    folder.mkdir(parents=True, exist_ok=True)
    title = f"health {start} to {end}"
    dest = folder / f"{date.today().isoformat()}_health_{start}_{end}.{fmt}"
    dest.write_text(text, encoding="utf-8")
    entry, created = library.save_path(
        dest, title, CATEGORY, tags=["health", "export"], summary=f"Health data export {start}..{end} ({fmt})"
    )
    path = library.abspath(entry)
    if not created and path.resolve() != dest.resolve():
        dest.unlink(missing_ok=True)  # same content already indexed: don't leave a duplicate file
    return path, created


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Export the health archive into the library (category health)"
    )
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--from", dest="start", help="YYYY-MM-DD (default: first day in the archive)")
    parser.add_argument("--to", dest="end", help="YYYY-MM-DD (default: today)")
    parser.add_argument("--format", choices=("csv", "json"), default="csv")
    args = parser.parse_args(argv)

    from dotenv import load_dotenv

    from ..config import Settings, load_settings
    from ..instances.home import base_dir
    from ..library.store import LibraryStore
    from . import ARCHIVE_FILE

    cfg = base_dir() / args.config  # JARVIS_HOME, else the working directory (absolute paths win)
    if cfg.exists():
        settings = load_settings(cfg)
    else:
        load_dotenv(base_dir() / ".env")
        settings = Settings()
    db = settings.data_dir / ARCHIVE_FILE
    if not db.exists():
        print(f"No health archive yet ({ARCHIVE_FILE} in the data dir). Enable health and sync first.")
        sys.exit(2)
    try:
        start = parse_date(args.start, date.min) if args.start else None
        end = parse_date(args.end, date.today()) if args.end else None
    except ValueError:
        print("Dates must be YYYY-MM-DD.")
        sys.exit(2)
    archive = HealthArchive(db)
    library = LibraryStore(
        settings.data_dir / "state.db", settings.library.dir or settings.data_dir / "library"
    )
    try:
        path, created = export_to_library(archive, library, start, end, args.format)
    finally:
        archive.close()
    print(f"{'Saved' if created else 'Unchanged (same content already in the library)'}: {path}")


if __name__ == "__main__":
    main()
