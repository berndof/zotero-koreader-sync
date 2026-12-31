"""Read-only Zotero SQLite loader (always reads via temporary copy + ?mode=ro)."""

from __future__ import annotations

import pathlib
import re
import shutil
import sqlite3
import tempfile
from dataclasses import dataclass, field

SUPPORTED_ITEM_TYPES = {
    "book",
    "journalArticle",
    "bookSection",
    "document",
    "manuscript",
    "thesis",
    "report",
    "webpage",
    "blogPost",
}

DOC_EXTENSIONS = {".pdf", ".epub", ".djvu", ".mobi", ".azw3", ".cbz", ".cbr"}


@dataclass
class ZoteroAnnotation:
    item_id: int
    ann_type: int  # 1=highlight, 2=note, 3=image, 4=ink, 5=underline
    text: str
    comment: str
    color: str
    page_label: str
    sort_index: str
    date_added: str
    attachment_key: str


@dataclass
class ZoteroAttachment:
    item_id: int
    key: str
    link_mode: int
    filename: str
    content_type: str


@dataclass
class ZoteroItem:
    item_id: int
    key: str
    item_type: str
    title: str
    authors: str
    year: str
    tags: list[str] = field(default_factory=list)
    collections: list[str] = field(default_factory=list)
    attachments: list[ZoteroAttachment] = field(default_factory=list)
    annotations: list[ZoteroAnnotation] = field(default_factory=list)

    @property
    def primary_filename(self) -> str:
        # Prefer linked attachment (linkMode=2) if present, else stored PDF/EPUB
        linked = [a for a in self.attachments if a.link_mode == 2 and a.filename]
        if linked:
            return linked[0].filename
        stored = [a for a in self.attachments if a.filename]
        return stored[0].filename if stored else ""


def _norm_ws(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip()).lower()


def _strip_attachment_prefix(path: str | None) -> str:
    if not path:
        return ""
    for prefix in ("storage:", "attachments:"):
        if path.startswith(prefix):
            return path[len(prefix) :].strip()
    return pathlib.PurePosixPath(path.replace("\\", "/")).name


def _format_authors(rows: list[tuple[str, str, int]]) -> str:
    names: list[str] = []
    for last, first, field_mode in rows:
        last = (last or "").strip()
        if last:
            names.append(last)
        elif first:
            names.append(first.strip())
    if not names:
        return ""
    if len(names) == 1:
        return names[0]
    if len(names) == 2:
        return f"{names[0]} and {names[1]}"
    return f"{names[0]} et al."


def _extract_year(raw_date: str) -> str:
    m = re.search(r"\b(\d{4})\b", raw_date or "")
    return m.group(1) if m else ""


def load_zotero_items(db_path: pathlib.Path) -> list[ZoteroItem]:
    """Copy `zotero.sqlite` (+ WAL/SHM) to a temp dir and load items read-only."""
    if not db_path.is_file():
        raise FileNotFoundError(f"Zotero database not found: {db_path}")

    with tempfile.TemporaryDirectory(prefix="zotero-ro-") as td:
        dst = pathlib.Path(td) / "zotero.sqlite"
        shutil.copy2(db_path, dst)
        for ext in ("-wal", "-shm"):
            side = pathlib.Path(f"{db_path}{ext}")
            if side.exists():
                shutil.copy2(side, pathlib.Path(f"{dst}{ext}"))

        con = sqlite3.connect(f"file:{dst}?mode=ro", uri=True)
        try:
            return _query_items(con)
        finally:
            con.close()


def _query_items(con: sqlite3.Connection) -> list[ZoteroItem]:
    cur = con.cursor()

    # Map fieldID -> fieldName
    field_map = dict(cur.execute("SELECT fieldID, fieldName FROM fields").fetchall())
    wanted_fields = {"title", "date"}
    wanted_field_ids = {fid for fid, name in field_map.items() if name in wanted_fields}

    # Fetch non-deleted items
    raw_items = cur.execute(
        """
        SELECT i.itemID, i.key, it.typeName
        FROM items i
        JOIN itemTypes it ON i.itemTypeID = it.itemTypeID
        LEFT JOIN deletedItems d ON i.itemID = d.itemID
        WHERE d.itemID IS NULL
        ORDER BY i.itemID
        """
    ).fetchall()

    item_types = {iid: tname for iid, _, tname in raw_items}
    item_keys = {iid: key for iid, key, _ in raw_items}

    # Fetch field values for title & date
    fields_by_item: dict[int, dict[str, str]] = {}
    if wanted_field_ids:
        placeholders = ",".join("?" * len(wanted_field_ids))
        for iid, fid, val in cur.execute(
            f"""
            SELECT id.itemID, id.fieldID, idv.value
            FROM itemData id
            JOIN itemDataValues idv ON id.valueID = idv.valueID
            WHERE id.fieldID IN ({placeholders})
            """,
            tuple(wanted_field_ids),
        ):
            fields_by_item.setdefault(iid, {})[field_map[fid]] = str(val or "")

    # Fetch creators (authors/editors)
    authors_by_item: dict[int, list[tuple[str, str, int]]] = {}
    for iid, last, first, field_mode in cur.execute(
        """
        SELECT ic.itemID, c.lastName, c.firstName, c.fieldMode
        FROM itemCreators ic
        JOIN creators c ON ic.creatorID = c.creatorID
        ORDER BY ic.itemID, ic.orderIndex
        """
    ):
        authors_by_item.setdefault(iid, []).append((last, first, field_mode))

    # Fetch tags
    tags_by_item: dict[int, list[str]] = {}
    for iid, tname in cur.execute(
        """
        SELECT it.itemID, t.name
        FROM itemTags it
        JOIN tags t ON it.tagID = t.tagID
        ORDER BY t.name
        """
    ):
        tags_by_item.setdefault(iid, []).append(tname)

    # Fetch collections
    cols_by_item: dict[int, list[str]] = {}
    for iid, cname in cur.execute(
        """
        SELECT ci.itemID, c.collectionName
        FROM collectionItems ci
        JOIN collections c ON ci.collectionID = c.collectionID
        ORDER BY c.collectionName
        """
    ):
        cols_by_item.setdefault(iid, []).append(cname)

    # Fetch attachments & parent mapping
    att_to_parent: dict[int, int | None] = {}
    attachments_by_owner: dict[int, list[ZoteroAttachment]] = {}
    standalone_atts: list[tuple[int, ZoteroAttachment]] = []

    for att_id, parent_id, link_mode, content_type, path in cur.execute(
        """
        SELECT ia.itemID, ia.parentItemID, ia.linkMode, ia.contentType, ia.path
        FROM itemAttachments ia
        LEFT JOIN deletedItems d ON ia.itemID = d.itemID
        WHERE d.itemID IS NULL AND ia.linkMode IN (0, 2)
        ORDER BY ia.itemID
        """
    ):
        if att_id not in item_keys:
            continue
        filename = _strip_attachment_prefix(path)
        ext = pathlib.PurePosixPath(filename).suffix.lower()
        att = ZoteroAttachment(
            item_id=att_id,
            key=item_keys[att_id],
            link_mode=int(link_mode),
            filename=filename,
            content_type=str(content_type or ""),
        )
        if parent_id is not None and parent_id in item_types:
            att_to_parent[att_id] = parent_id
            attachments_by_owner.setdefault(parent_id, []).append(att)
        elif ext in DOC_EXTENSIONS:
            att_to_parent[att_id] = None
            standalone_atts.append((att_id, att))

    # Fetch annotations across all non-deleted attachments
    annotations_by_owner: dict[int, list[ZoteroAnnotation]] = {}
    for ann_id, parent_att_id, ann_type, text, comment, color, page_label, sort_index, date_added in cur.execute(
        """
        SELECT ia.itemID, ia.parentItemID, ia.type, ia.text, ia.comment,
               ia.color, ia.pageLabel, ia.sortIndex, i.dateAdded
        FROM itemAnnotations ia
        JOIN items i ON ia.itemID = i.itemID
        LEFT JOIN deletedItems d ON ia.itemID = d.itemID
        WHERE d.itemID IS NULL
        ORDER BY ia.sortIndex, i.dateAdded, ia.itemID
        """
    ):
        if parent_att_id not in att_to_parent:
            continue
        owner_id = att_to_parent[parent_att_id] or parent_att_id
        txt = (text or "").strip()
        cmt = (comment or "").strip()
        if not txt and not cmt and int(ann_type) not in (3, 4):
            continue
        annotations_by_owner.setdefault(owner_id, []).append(
            ZoteroAnnotation(
                item_id=int(ann_id),
                ann_type=int(ann_type),
                text=txt,
                comment=cmt,
                color=str(color or ""),
                page_label=str(page_label or "").strip(),
                sort_index=str(sort_index or ""),
                date_added=str(date_added or "").strip()[:10],
                attachment_key=item_keys.get(parent_att_id, ""),
            )
        )

    def _dedupe_annotations(anns: list[ZoteroAnnotation]) -> list[ZoteroAnnotation]:
        seen: set[tuple[str, str]] = set()
        out: list[ZoteroAnnotation] = []
        for a in anns:
            key = (_norm_ws(a.text), _norm_ws(a.comment))
            if key == ("", ""):
                # Image/ink annotation without text: keep unique by item_id
                out.append(a)
                continue
            if key not in seen:
                seen.add(key)
                out.append(a)
        return out

    items: list[ZoteroItem] = []

    for iid, key, tname in raw_items:
        if tname not in SUPPORTED_ITEM_TYPES:
            continue
        fvals = fields_by_item.get(iid, {})
        atts = attachments_by_owner.get(iid, [])
        title = (fvals.get("title") or "").strip()
        if not title and atts:
            title = pathlib.PurePosixPath(atts[0].filename).stem
        if not title:
            continue
        anns = _dedupe_annotations(annotations_by_owner.get(iid, []))
        items.append(
            ZoteroItem(
                item_id=iid,
                key=key,
                item_type=tname,
                title=title,
                authors=_format_authors(authors_by_item.get(iid, [])),
                year=_extract_year(fvals.get("date", "")),
                tags=tags_by_item.get(iid, []),
                collections=cols_by_item.get(iid, []),
                attachments=atts,
                annotations=anns,
            )
        )

    for att_id, att in standalone_atts:
        fvals = fields_by_item.get(att_id, {})
        title = (fvals.get("title") or "").strip() or pathlib.PurePosixPath(att.filename).stem
        anns = _dedupe_annotations(annotations_by_owner.get(att_id, []))
        items.append(
            ZoteroItem(
                item_id=att_id,
                key=att.key,
                item_type="attachment",
                title=title,
                authors=_format_authors(authors_by_item.get(att_id, [])),
                year=_extract_year(fvals.get("date", "")),
                tags=tags_by_item.get(att_id, []),
                collections=cols_by_item.get(att_id, []),
                attachments=[att],
                annotations=anns,
            )
        )

    return items
