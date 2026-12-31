"""Command-line entry point for zotero-koreader-sync."""

from __future__ import annotations

import argparse
import pathlib
import sys

from .lua_parser import scan_koreader_books
from .notes_sync import sync_notes
from .zotero_reader import load_zotero_items


def build_parser() -> argparse.ArgumentParser:
    home = pathlib.Path.home()
    p = argparse.ArgumentParser(
        prog="zotero-koreader-sync",
        description="Sync Zotero metadata/annotations + KOReader .sdr progress/highlights into Obsidian Markdown notes.",
    )
    p.add_argument(
        "--zotero-db",
        type=pathlib.Path,
        default=home / "Zotero" / "zotero.sqlite",
        help="Path to zotero.sqlite (read via temp copy, never modified)",
    )
    p.add_argument(
        "--books-dir",
        type=pathlib.Path,
        default=home / "Books",
        help="Directory containing books and KOReader *.sdr sidecars",
    )
    p.add_argument(
        "--notes-dir",
        type=pathlib.Path,
        default=home / "Notes" / "main" / "Livros",
        help="Directory containing Markdown book notes",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview changes without modifying any Markdown files",
    )
    p.add_argument(
        "--all",
        action="store_true",
        dest="include_all",
        help="Include untouched Zotero items (⭐ New) even without notes, .sdr, or annotations",
    )
    p.add_argument(
        "--verbose",
        action="store_true",
        help="Print every created, updated, and skipped note path",
    )
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    zotero_db = args.zotero_db.expanduser()
    books_dir = args.books_dir.expanduser()
    notes_dir = args.notes_dir.expanduser()

    items = load_zotero_items(zotero_db)
    ko_books = scan_koreader_books(books_dir)
    report = sync_notes(
        zotero_items=items,
        koreader_books=ko_books,
        notes_dir=notes_dir,
        dry_run=args.dry_run,
        include_all=args.include_all,
    )

    mode = "[DRY-RUN] " if args.dry_run else ""
    print(
        f"{mode}Zotero items: {len(items)} | KOReader .sdr: {len(ko_books)} | "
        f"created: {len(report.created)} | updated: {len(report.updated)} | "
        f"unchanged: {len(report.unchanged)} | unmatched notes untouched: {len(report.skipped_unmatched_notes)}"
    )
    print(
        f"{mode}Zotero annotations: {report.zotero_annotations_synced} | "
        f"KOReader highlights (fresh): {report.koreader_highlights_synced} | "
        f"KOReader sections preserved: {report.koreader_sections_preserved}"
    )

    if args.verbose:
        for label, group in (
            ("CREATE", report.created),
            ("UPDATE", report.updated),
            ("UNTOUCHED", report.skipped_unmatched_notes),
        ):
            for path in group:
                print(f"  {label:9s} {path.name}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
