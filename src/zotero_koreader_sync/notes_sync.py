"""Non-destructive sync renderer for ~/Notes/main/Livros/*.md."""

from __future__ import annotations

import os
import pathlib
import re
import unicodedata
from dataclasses import dataclass, field

from .lua_parser import KoreaderBook, KoreaderHighlight
from .zotero_reader import ZoteroAnnotation, ZoteroItem

BEGIN_MARKER = "<!-- BEGIN ZOTERO-KOREADER-SYNC -->"
END_MARKER = "<!-- END ZOTERO-KOREADER-SYNC -->"
SYNC_BLOCK_RE = re.compile(
    rf"{re.escape(BEGIN_MARKER)}.*?{re.escape(END_MARKER)}",
    flags=re.S,
)

ACTIVE_TAGS = {"📖 In Progress", "📙 To Read"}


def _normalize(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    stripped = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", " ", stripped.lower()).strip()


def _normalize_filename(filename: str) -> str:
    if not filename:
        return ""
    name = pathlib.PurePosixPath(filename.replace("\\", "/")).name
    stem = pathlib.PurePosixPath(name).stem
    stem = re.sub(r"_\d+$", "", stem)
    return _normalize(stem)


def _sanitize_note_filename(title: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|]+', " ", title or "").strip()
    cleaned = re.sub(r"\.(?:pdf|epub|djvu|mobi|azw3)$", "", cleaned, flags=re.I)
    cleaned = re.sub(r"\s+", " ", cleaned).rstrip(". ")
    if len(cleaned) > 120:
        cleaned = cleaned[:120].rstrip(". ")
    return f"{cleaned or 'Untitled'}.md"


def _quote_multiline(text: str) -> list[str]:
    lines = (text or "").splitlines() or [""]
    return [f"> “{lines[0]}”" if len(lines) == 1 else f"> “{lines[0]}" ] + [
        f"> {ln}" for ln in lines[1:-1]
    ] + ([f"> {lines[-1]}”"] if len(lines) > 1 else [])


@dataclass
class ExistingNote:
    path: pathlib.Path
    raw_content: str
    has_sync_block: bool
    title: str = ""
    filename: str = ""
    status: str = ""
    progress: str = ""
    last_read: str = ""
    koreader_section: str = ""


@dataclass
class SyncReport:
    created: list[pathlib.Path] = field(default_factory=list)
    updated: list[pathlib.Path] = field(default_factory=list)
    unchanged: list[pathlib.Path] = field(default_factory=list)
    skipped_unmatched_notes: list[pathlib.Path] = field(default_factory=list)
    zotero_annotations_synced: int = 0
    koreader_highlights_synced: int = 0
    koreader_sections_preserved: int = 0


def _parse_existing_note(path: pathlib.Path) -> ExistingNote:
    raw = path.read_text(encoding="utf-8", errors="replace")
    m = SYNC_BLOCK_RE.search(raw)
    if not m:
        return ExistingNote(path=path, raw_content=raw, has_sync_block=False)

    block = m.group(0)

    def _grab(label: str) -> str:
        pat = re.compile(rf"^- \*\*{re.escape(label)}:\*\*\s*(.+?)\s*$", flags=re.M)
        hit = pat.search(block)
        return hit.group(1).strip() if hit else ""

    filename_raw = _grab("Arquivo").strip("`")

    ko_section = ""
    # Preserve existing "### 🖍️ Grifos & Notas do KOReader" section up to next ### or END_MARKER
    ko_match = re.search(
        r"(### 🖍️ Grifos & Notas do KOReader.*?)(?=\n### |\n<!-- END ZOTERO-KOREADER-SYNC -->)",
        block,
        flags=re.S,
    )
    if ko_match:
        ko_section = ko_match.group(1).strip()

    return ExistingNote(
        path=path,
        raw_content=raw,
        has_sync_block=True,
        title=_grab("Título"),
        filename=filename_raw,
        status=_grab("Status"),
        progress=_grab("Progresso"),
        last_read=_grab("Última leitura no KOReader"),
        koreader_section=ko_section,
    )


def _status_from_koreader(ko: KoreaderBook) -> str:
    if ko.status == "complete" or (ko.percent_finished is not None and ko.percent_finished >= 0.995):
        return "✅ Lido"
    if ko.status == "abandoned":
        return "🚫 Abandonado"
    if (ko.percent_finished is not None and ko.percent_finished > 0) or (ko.last_page and ko.last_page > 0):
        return "📖 Em Leitura"
    return "📙 Para Ler"


def _status_from_zotero(item: ZoteroItem) -> str:
    tags = set(item.tags)
    if "📖 In Progress" in tags:
        return "📖 Em Leitura"
    if "📙 To Read" in tags:
        return "📙 Para Ler"
    if "⭐ New" in tags:
        return "⭐ Novo"
    return "📙 Para Ler"


def _progress_from_koreader(ko: KoreaderBook) -> str:
    pct = ko.percent_finished
    if pct is None or (pct <= 0.0 and not ko.last_page):
        return "Não iniciado (0.0%)"
    pct_str = f"{pct * 100:.1f}%"
    if ko.last_page is not None and ko.doc_pages:
        return f"Página {ko.last_page} de {ko.doc_pages} ({pct_str})"
    if ko.last_page is not None:
        return f"Página {ko.last_page} ({pct_str})"
    return pct_str


def _render_koreader_highlights(highlights: list[KoreaderHighlight]) -> str:
    if not highlights:
        return ""
    lines = [f"### 🖍️ Grifos & Notas do KOReader ({len(highlights)})", ""]
    current_chapter: str | None = None
    for hl in highlights:
        chap = hl.chapter or "Sem capítulo"
        if chap != current_chapter:
            current_chapter = chap
            lines.append(f"#### {chap}")
        meta_bits = [b for b in (f"p. {hl.pageno}" if hl.pageno else "", hl.datetime_str) if b]
        meta_suffix = f" *({', '.join(meta_bits)})*" if meta_bits else ""
        if hl.text:
            q_lines = _quote_multiline(hl.text)
            q_lines[-1] += meta_suffix
            lines.extend(q_lines)
        if hl.note:
            if hl.text:
                lines.append(f"  - **Nota:** {hl.note}")
            else:
                lines.append(f"- **Nota:** {hl.note}{meta_suffix}")
        lines.append("")
    return "\n".join(lines).rstrip()


def _render_zotero_annotations(anns: list[ZoteroAnnotation]) -> str:
    if not anns:
        return ""
    lines = [f"### 📝 Anotações do Zotero Reader ({len(anns)})", ""]
    for a in anns:
        meta_bits = [b for b in (f"p. {a.page_label}" if a.page_label else "", a.date_added) if b]
        meta_suffix = f" *({', '.join(meta_bits)})*" if meta_bits else ""
        if a.text:
            q_lines = _quote_multiline(a.text)
            q_lines[-1] += meta_suffix
            lines.extend(q_lines)
            if a.comment:
                lines.append(f"  - **Nota:** {a.comment}")
        elif a.comment:
            lines.append(f"- **Nota:** {a.comment}{meta_suffix}")
        else:
            label = "Imagem/Área" if a.ann_type == 3 else "Traço" if a.ann_type == 4 else "Anotação"
            lines.append(f"- [{label}]{meta_suffix}")
        lines.append("")
    return "\n".join(lines).rstrip()


def _build_sync_block(
    *,
    title: str,
    authors: str,
    filename: str,
    status: str,
    progress: str,
    last_read: str,
    koreader_section: str,
    zotero_section: str,
) -> str:
    lines = [
        BEGIN_MARKER,
        "## 📚 Sincronização Zotero + KOReader",
        f"- **Título:** {title}",
    ]
    if authors:
        lines.append(f"- **Autor:** {authors}")
    if filename:
        lines.append(f"- **Arquivo:** `{filename}`")
    if status:
        lines.append(f"- **Status:** {status}")
    if progress:
        lines.append(f"- **Progresso:** {progress}")
    if last_read:
        lines.append(f"- **Última leitura no KOReader:** {last_read}")
    if koreader_section:
        lines.extend(["", koreader_section])
    if zotero_section:
        lines.extend(["", zotero_section])
    lines.append(END_MARKER)
    return "\n".join(lines)


def _merge_note_content(existing: ExistingNote | None, title: str, sync_block: str) -> str:
    if existing is None:
        return f"# {title}\n\n## Notas Pessoais\n\n\n---\n\n{sync_block}\n"

    if existing.has_sync_block:
        updated = SYNC_BLOCK_RE.sub(lambda _m: sync_block, existing.raw_content, count=1)
        if not updated.endswith("\n"):
            updated += "\n"
        return updated

    # Existing note without sync block: append cleanly without touching user text
    base = existing.raw_content.rstrip()
    return f"{base}\n\n---\n\n{sync_block}\n"


def _atomic_write(path: pathlib.Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, path)


def sync_notes(
    *,
    zotero_items: list[ZoteroItem],
    koreader_books: list[KoreaderBook],
    notes_dir: pathlib.Path,
    dry_run: bool = False,
    include_all: bool = False,
) -> SyncReport:
    report = SyncReport()
    notes_dir.mkdir(parents=True, exist_ok=True)

    # Index existing notes
    existing_notes: list[ExistingNote] = [
        _parse_existing_note(p) for p in sorted(notes_dir.glob("*.md"))
    ]
    note_by_file_exact: dict[str, ExistingNote] = {}
    note_by_file_norm: dict[str, ExistingNote] = {}
    note_by_title_norm: dict[str, ExistingNote] = {}
    note_by_stem_norm: dict[str, ExistingNote] = {}

    for en in existing_notes:
        if en.filename:
            note_by_file_exact[en.filename.lower()] = en
            nf = _normalize_filename(en.filename)
            if nf:
                note_by_file_norm.setdefault(nf, en)
        if en.title:
            nt = _normalize(en.title)
            if nt:
                note_by_title_norm.setdefault(nt, en)
        ns = _normalize(en.path.stem)
        if ns:
            note_by_stem_norm.setdefault(ns, en)

    # Match KOReader .sdr books to Zotero items
    ko_by_zotero_id: dict[int, KoreaderBook] = {}
    unmatched_ko: list[KoreaderBook] = []

    z_by_file_exact: dict[str, ZoteroItem] = {}
    z_by_file_norm: dict[str, ZoteroItem] = {}
    z_by_title_norm: dict[str, ZoteroItem] = {}
    for item in zotero_items:
        for att in item.attachments:
            if att.filename:
                z_by_file_exact.setdefault(att.filename.lower(), item)
                nf = _normalize_filename(att.filename)
                if nf:
                    z_by_file_norm.setdefault(nf, item)
        nt = _normalize(item.title)
        if nt:
            z_by_title_norm.setdefault(nt, item)

    for ko in koreader_books:
        match = (
            z_by_file_exact.get(ko.book_filename.lower())
            or z_by_file_norm.get(_normalize_filename(ko.book_filename))
            or z_by_title_norm.get(_normalize(pathlib.PurePosixPath(ko.book_filename).stem))
        )
        if match is not None:
            ko_by_zotero_id[match.item_id] = ko
        else:
            unmatched_ko.append(ko)

    matched_note_paths: set[pathlib.Path] = set()
    used_output_paths: set[pathlib.Path] = set()

    def _find_existing_note_for_item(item: ZoteroItem, ko: KoreaderBook | None) -> ExistingNote | None:
        # 1. Exact filename match (attachments or KOReader)
        candidates = [a.filename for a in item.attachments if a.filename]
        if ko and ko.book_filename:
            candidates.append(ko.book_filename)
        for fn in candidates:
            hit = note_by_file_exact.get(fn.lower())
            if hit and hit.path not in matched_note_paths:
                return hit
        # 2. Normalized filename match (strips _1/_2 suffixes)
        for fn in candidates:
            nf = _normalize_filename(fn)
            hit = note_by_file_norm.get(nf) if nf else None
            if hit and hit.path not in matched_note_paths:
                return hit
        # 3. Normalized title match against existing block's Título:
        nt = _normalize(item.title)
        hit = note_by_title_norm.get(nt) if nt else None
        if hit and hit.path not in matched_note_paths:
            return hit
        # 4. Normalized note stem match (only if note already has sync block to avoid hijacking unrelated notes)
        hit = note_by_stem_norm.get(nt) if nt else None
        if hit and hit.has_sync_block and hit.path not in matched_note_paths:
            return hit
        return None

    def _write_or_record(target_path: pathlib.Path, existing: ExistingNote | None, new_content: str) -> None:
        if existing is None:
            report.created.append(target_path)
            if not dry_run:
                _atomic_write(target_path, new_content)
        elif new_content != existing.raw_content:
            report.updated.append(target_path)
            if not dry_run:
                _atomic_write(target_path, new_content)
        else:
            report.unchanged.append(target_path)

    # Process Zotero items
    for item in zotero_items:
        ko = ko_by_zotero_id.get(item.item_id)
        existing = _find_existing_note_for_item(item, ko)
        has_active_tag = bool(set(item.tags) & ACTIVE_TAGS)
        should_sync = include_all or (existing is not None) or (ko is not None) or bool(item.annotations) or has_active_tag
        if not should_sync:
            continue

        if existing is not None:
            matched_note_paths.add(existing.path)
            target_path = existing.path
            used_output_paths.add(target_path)
        else:
            base_name = _sanitize_note_filename(item.title)
            target_path = notes_dir / base_name
            if target_path in used_output_paths or target_path.exists():
                alt = _sanitize_note_filename(f"{item.title} - {item.key}")
                target_path = notes_dir / alt
            used_output_paths.add(target_path)

        filename = (ko.book_filename if ko else "") or (existing.filename if existing and existing.filename else "") or item.primary_filename
        title = item.title
        authors = item.authors

        if ko is not None:
            status = _status_from_koreader(ko)
            progress = _progress_from_koreader(ko)
            last_read = ko.modified_date
            ko_section = _render_koreader_highlights(ko.highlights)
            report.koreader_highlights_synced += len(ko.highlights)
        elif existing is not None and existing.has_sync_block:
            # Preserve existing KOReader progress/highlights verbatim until local .sdr arrives
            status = existing.status or _status_from_zotero(item)
            progress = existing.progress or "Não iniciado (0.0%)"
            last_read = existing.last_read
            ko_section = existing.koreader_section
            if ko_section or last_read:
                report.koreader_sections_preserved += 1
        else:
            status = _status_from_zotero(item)
            progress = "Não iniciado (0.0%)"
            last_read = ""
            ko_section = ""

        z_section = _render_zotero_annotations(item.annotations)
        report.zotero_annotations_synced += len(item.annotations)

        sync_block = _build_sync_block(
            title=title,
            authors=authors,
            filename=filename,
            status=status,
            progress=progress,
            last_read=last_read,
            koreader_section=ko_section,
            zotero_section=z_section,
        )
        new_content = _merge_note_content(existing, title, sync_block)
        _write_or_record(target_path, existing, new_content)

    # Process standalone KOReader books not yet in Zotero
    for ko in unmatched_ko:
        existing = (
            note_by_file_exact.get(ko.book_filename.lower())
            or note_by_file_norm.get(_normalize_filename(ko.book_filename))
            or note_by_title_norm.get(_normalize(pathlib.PurePosixPath(ko.book_filename).stem))
        )
        if existing is not None and existing.path in matched_note_paths:
            existing = None

        title = (existing.title if existing and existing.title else "") or pathlib.PurePosixPath(ko.book_filename).stem
        if existing is not None:
            matched_note_paths.add(existing.path)
            target_path = existing.path
            used_output_paths.add(target_path)
        else:
            target_path = notes_dir / _sanitize_note_filename(title)
            used_output_paths.add(target_path)

        ko_section = _render_koreader_highlights(ko.highlights)
        report.koreader_highlights_synced += len(ko.highlights)
        sync_block = _build_sync_block(
            title=title,
            authors="",
            filename=ko.book_filename,
            status=_status_from_koreader(ko),
            progress=_progress_from_koreader(ko),
            last_read=ko.modified_date,
            koreader_section=ko_section,
            zotero_section="",
        )
        new_content = _merge_note_content(existing, title, sync_block)
        _write_or_record(target_path, existing, new_content)

    for en in existing_notes:
        if en.path not in matched_note_paths:
            report.skipped_unmatched_notes.append(en.path)

    return report
