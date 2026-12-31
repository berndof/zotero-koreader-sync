"""Unit tests for zotero-koreader-sync."""

from __future__ import annotations

import pathlib
import sqlite3
import tempfile
import unittest

from zotero_koreader_sync.lua_parser import parse_lua_table, scan_koreader_books
from zotero_koreader_sync.notes_sync import sync_notes
from zotero_koreader_sync.zotero_reader import (
    ZoteroAnnotation,
    ZoteroAttachment,
    ZoteroItem,
    load_zotero_items,
)


class LuaParserTests(unittest.TestCase):
    def test_modern_annotations_and_utf8(self) -> None:
        lua = """
        -- KOReader sidecar
        return {
            ["doc_pages"] = 278,
            ["last_page"] = 26,
            ["percent_finished"] = 0.0935,
            ["summary"] = {
                ["status"] = "reading",
                ["modified"] = "2026-11-05 12:00:00",
            },
            ["annotations"] = {
                [1] = {
                    ["chapter"] = "Rosto",
                    ["datetime"] = "2026-11-05 11:22:55",
                    ["pageno"] = 2,
                    ["text"] = "Um \\"grifo\\" em\\nTártaros",
                    ["note"] = "Reflexão \\u{2014} importante",
                },
            },
        }
        """
        data = parse_lua_table(lua)
        self.assertEqual(data["doc_pages"], 278)
        self.assertEqual(data["annotations"][1]["text"], 'Um "grifo" em\nTártaros')
        self.assertEqual(data["annotations"][1]["note"], "Reflexão — importante")

    def test_scan_legacy_highlight_format(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            books = pathlib.Path(td)
            sdr = books / "MyBook.sdr"
            sdr.mkdir()
            (sdr / "metadata.pdf.lua").write_text(
                """
                return {
                    ["doc_pages"] = 100,
                    ["percent_finished"] = 0.25,
                    ["highlight"] = {
                        [12] = {
                            [1] = {
                                ["chapter"] = "Cap 1",
                                ["text"] = "Old format highlight",
                                ["datetime"] = "2026-03-24 10:00:00",
                            },
                        },
                    },
                }
                """,
                encoding="utf-8",
            )
            found = scan_koreader_books(books)
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0].book_filename, "MyBook.pdf")
            self.assertEqual(found[0].last_page, 25)
            self.assertEqual(len(found[0].highlights), 1)
            self.assertEqual(found[0].highlights[0].pageno, 12)
            self.assertEqual(found[0].highlights[0].text, "Old format highlight")


class NotesSyncTests(unittest.TestCase):
    def test_preserve_personal_notes_and_koreader_when_sdr_missing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            notes = pathlib.Path(td)
            note_path = notes / "Aion - Estudos sobre o simbolismo do si-mesmo - Carl Jung.md"
            note_path.write_text(
                "\n".join(
                    [
                        "Anotação pessoal importante.",
                        "",
                        "![[Pasted image 20251231143852.png]]",
                        "",
                        "---",
                        "",
                        "<!-- BEGIN ZOTERO-KOREADER-SYNC -->",
                        "## 📚 Sincronização Zotero + KOReader",
                        "- **Título:** Aion - Estudos sobre o simbolismo do si-mesmo",
                        "- **Autor:** 2021",
                        "- **Arquivo:** `2021 - Aion - Estudos sobre o simbolismo do si-mesmo.pdf`",
                        "- **Status:** 📖 Em Leitura",
                        "- **Progresso:** Página 25 de 245 (10.2%)",
                        "- **Última leitura no KOReader:** 2026-03-24",
                        "",
                        "### 🖍️ Grifos & Notas do KOReader (1)",
                        "",
                        "#### Cap 1",
                        "> “Grifo antigo preservado” *(p. 4, 2026-03-24 10:00:35)*",
                        "<!-- END ZOTERO-KOREADER-SYNC -->",
                        "",
                    ]
                ),
                encoding="utf-8",
            )

            item = ZoteroItem(
                item_id=1,
                key="ABCD1234",
                item_type="book",
                title="Aion - Estudos sobre o simbolismo do si-mesmo",
                authors="Jung",
                year="2021",
                tags=["📖 In Progress"],
                attachments=[
                    ZoteroAttachment(
                        item_id=2,
                        key="ATT00001",
                        link_mode=0,
                        filename="2021 - Aion - Estudos sobre o simbolismo do si-mesmo.pdf",
                        content_type="application/pdf",
                    )
                ],
                annotations=[
                    ZoteroAnnotation(
                        item_id=3,
                        ann_type=1,
                        text="Novo grifo no Zotero Reader",
                        comment="Comentário aqui",
                        color="#ffd400",
                        page_label="14",
                        sort_index="00001",
                        date_added="2026-12-30",
                        attachment_key="ATT00001",
                    )
                ],
            )

            rep1 = sync_notes(zotero_items=[item], koreader_books=[], notes_dir=notes)
            self.assertEqual(len(rep1.created), 0)
            self.assertEqual(len(rep1.updated), 1)
            content = note_path.read_text(encoding="utf-8")
            self.assertIn("![[Pasted image 20251231143852.png]]", content)
            self.assertIn("Grifo antigo preservado", content)
            self.assertIn("Página 25 de 245 (10.2%)", content)
            self.assertIn("2026-03-24", content)
            self.assertIn("Novo grifo no Zotero Reader", content)
            self.assertIn("**Nota:** Comentário aqui", content)

            # Full idempotency
            rep2 = sync_notes(zotero_items=[item], koreader_books=[], notes_dir=notes)
            self.assertEqual(len(rep2.created), 0)
            self.assertEqual(len(rep2.updated), 0)
            self.assertEqual(len(rep2.unchanged), 1)

    def test_match_aurelia_without_duplicate(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            notes = pathlib.Path(td)
            aurelia = notes / "Aurelia.md"
            aurelia.write_text(
                "Personal line.\n\n---\n\n"
                "<!-- BEGIN ZOTERO-KOREADER-SYNC -->\n"
                "## 📚 Sincronização Zotero + KOReader\n"
                "- **Título:** Aurélia ; followed by Sylvie\n"
                "- **Autor:** Nerval\n"
                "- **Arquivo:** `Nerval - 1993 - Aurélia ; followed by Sylvie.pdf`\n"
                "- **Status:** 📙 Para Ler\n"
                "- **Progresso:** Não iniciado (0.0%)\n"
                "<!-- END ZOTERO-KOREADER-SYNC -->\n",
                encoding="utf-8",
            )
            item = ZoteroItem(
                item_id=10,
                key="NERVAL01",
                item_type="book",
                title="Aurélia ; followed by Sylvie",
                authors="Nerval",
                year="1993",
                attachments=[
                    ZoteroAttachment(
                        item_id=11,
                        key="ATTNERV1",
                        link_mode=2,
                        filename="Nerval - 1993 - Aurélia ; followed by Sylvie_1.pdf",
                        content_type="application/pdf",
                    )
                ],
            )
            rep = sync_notes(zotero_items=[item], koreader_books=[], notes_dir=notes)
            self.assertEqual(len(rep.created), 0)
            self.assertEqual(len(list(notes.glob("*.md"))), 1)

    def test_sqlite_dedupe_across_multiple_attachments(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = pathlib.Path(td) / "zotero.sqlite"
            con = sqlite3.connect(db)
            con.executescript(
                """
                CREATE TABLE itemTypes (itemTypeID INT PRIMARY KEY, typeName TEXT);
                CREATE TABLE items (itemID INT PRIMARY KEY, key TEXT, itemTypeID INT, dateAdded TEXT);
                CREATE TABLE deletedItems (itemID INT PRIMARY KEY);
                CREATE TABLE fields (fieldID INT PRIMARY KEY, fieldName TEXT);
                CREATE TABLE itemDataValues (valueID INT PRIMARY KEY, value TEXT);
                CREATE TABLE itemData (itemID INT, fieldID INT, valueID INT);
                CREATE TABLE creators (creatorID INT PRIMARY KEY, lastName TEXT, firstName TEXT, fieldMode INT);
                CREATE TABLE itemCreators (itemID INT, creatorID INT, orderIndex INT);
                CREATE TABLE tags (tagID INT PRIMARY KEY, name TEXT);
                CREATE TABLE itemTags (itemID INT, tagID INT);
                CREATE TABLE collections (collectionID INT PRIMARY KEY, collectionName TEXT);
                CREATE TABLE collectionItems (collectionID INT, itemID INT);
                CREATE TABLE itemAttachments (itemID INT PRIMARY KEY, parentItemID INT, linkMode INT, contentType TEXT, path TEXT);
                CREATE TABLE itemAnnotations (itemID INT PRIMARY KEY, parentItemID INT, type INT, text TEXT, comment TEXT, color TEXT, pageLabel TEXT, sortIndex TEXT);

                INSERT INTO itemTypes VALUES (1, 'book'), (2, 'attachment'), (3, 'annotation');
                INSERT INTO fields VALUES (1, 'title'), (2, 'date');
                INSERT INTO items VALUES (1, 'BOOKKEY1', 1, '2026-01-01 00:00:00');
                INSERT INTO items VALUES (2, 'ATTKEY01', 2, '2026-01-01 00:00:00');
                INSERT INTO items VALUES (3, 'ATTKEY02', 2, '2026-01-02 00:00:00');
                INSERT INTO items VALUES (4, 'ANNKEY01', 3, '2026-01-03 00:00:00');
                INSERT INTO items VALUES (5, 'ANNKEY02', 3, '2026-01-04 00:00:00');
                INSERT INTO itemDataValues VALUES (1, 'Test Book'), (2, '2024');
                INSERT INTO itemData VALUES (1, 1, 1), (1, 2, 2);
                INSERT INTO itemAttachments VALUES (2, 1, 0, 'application/pdf', 'storage:Test.pdf');
                INSERT INTO itemAttachments VALUES (3, 1, 2, 'application/pdf', 'attachments:Test_1.pdf');
                INSERT INTO itemAnnotations VALUES (4, 2, 1, 'Repeated quote', 'note', '#ffd400', '5', '00001');
                INSERT INTO itemAnnotations VALUES (5, 3, 1, 'Repeated   quote', 'note', '#ffd400', '5', '00001');
                """
            )
            con.commit()
            con.close()

            items = load_zotero_items(db)
            self.assertEqual(len(items), 1)
            self.assertEqual(len(items[0].annotations), 1)
            self.assertEqual(items[0].primary_filename, "Test_1.pdf")


if __name__ == "__main__":
    unittest.main()
