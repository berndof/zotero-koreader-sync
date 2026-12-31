"""Pure-Python recursive-descent Lua table parser for KOReader metadata.*.lua files."""

from __future__ import annotations

import datetime as dt
import pathlib
import re
from dataclasses import dataclass, field
from typing import Any


@dataclass
class KoreaderHighlight:
    text: str
    chapter: str = ""
    pageno: int | None = None
    datetime_str: str = ""
    note: str = ""


@dataclass
class KoreaderBook:
    sdr_path: pathlib.Path
    metadata_path: pathlib.Path
    book_filename: str
    doc_pages: int | None = None
    last_page: int | None = None
    percent_finished: float | None = None
    status: str = ""
    modified_date: str = ""
    highlights: list[KoreaderHighlight] = field(default_factory=list)


class LuaParseError(ValueError):
    """Raised when a Lua metadata table cannot be parsed."""


class _LuaParser:
    def __init__(self, src: str) -> None:
        self.src = src
        self.n = len(src)
        self.i = 0

    def _skip_ws_and_comments(self) -> None:
        while self.i < self.n:
            ch = self.src[self.i]
            if ch in " \t\r\n\f\v":
                self.i += 1
                continue
            if ch == "-" and self.i + 1 < self.n and self.src[self.i + 1] == "-":
                self.i += 2
                # Long comment --[[ ... ]]
                if self.i < self.n and self.src[self.i] == "[":
                    eq_count = self._peek_long_bracket()
                    if eq_count is not None:
                        self._read_long_bracket(eq_count)
                        continue
                while self.i < self.n and self.src[self.i] != "\n":
                    self.i += 1
                continue
            break

    def _peek_long_bracket(self) -> int | None:
        if self.i >= self.n or self.src[self.i] != "[":
            return None
        j = self.i + 1
        while j < self.n and self.src[j] == "=":
            j += 1
        if j < self.n and self.src[j] == "[":
            return j - (self.i + 1)
        return None

    def _read_long_bracket(self, eq_count: int) -> str:
        # Advance past opening [=*[
        self.i += eq_count + 2
        if self.i < self.n and self.src[self.i] == "\r":
            self.i += 1
        if self.i < self.n and self.src[self.i] == "\n":
            self.i += 1
        close = "]" + ("=" * eq_count) + "]"
        end = self.src.find(close, self.i)
        if end == -1:
            raise LuaParseError(f"Unterminated long bracket starting at {self.i}")
        val = self.src[self.i : end]
        self.i = end + len(close)
        return val

    def _read_string(self) -> str:
        quote = self.src[self.i]
        self.i += 1
        out: list[str] = []
        while self.i < self.n:
            ch = self.src[self.i]
            self.i += 1
            if ch == quote:
                return "".join(out)
            if ch != "\\":
                out.append(ch)
                continue
            if self.i >= self.n:
                raise LuaParseError("Unterminated escape sequence")
            esc = self.src[self.i]
            self.i += 1
            simple = {
                "a": "\a",
                "b": "\b",
                "f": "\f",
                "n": "\n",
                "r": "\r",
                "t": "\t",
                "v": "\v",
                "\\": "\\",
                '"': '"',
                "'": "'",
                "\n": "\n",
            }
            if esc in simple:
                out.append(simple[esc])
            elif esc == "\r":
                if self.i < self.n and self.src[self.i] == "\n":
                    self.i += 1
                out.append("\n")
            elif esc == "z":
                while self.i < self.n and self.src[self.i] in " \t\r\n\f\v":
                    self.i += 1
            elif esc == "x" and self.i + 2 <= self.n:
                hex_val = self.src[self.i : self.i + 2]
                self.i += 2
                out.append(chr(int(hex_val, 16)))
            elif esc == "u" and self.i < self.n and self.src[self.i] == "{":
                end = self.src.find("}", self.i + 1)
                if end == -1:
                    raise LuaParseError("Unterminated \\u{...} escape")
                codepoint = int(self.src[self.i + 1 : end], 16)
                self.i = end + 1
                out.append(chr(codepoint))
            elif esc.isdigit():
                digits = esc
                for _ in range(2):
                    if self.i < self.n and self.src[self.i].isdigit():
                        digits += self.src[self.i]
                        self.i += 1
                    else:
                        break
                out.append(chr(int(digits)))
            else:
                out.append(esc)
        raise LuaParseError("Unterminated string literal")

    def _read_number(self) -> int | float:
        m = re.match(
            r"-?(?:0[xX][0-9a-fA-F]+|(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?)",
            self.src[self.i :],
        )
        if not m:
            raise LuaParseError(f"Invalid number at {self.i}: {self.src[self.i:self.i+20]!r}")
        raw = m.group(0)
        self.i += len(raw)
        if raw.lower().startswith(("0x", "-0x")):
            return int(raw, 16)
        if any(c in raw for c in ".eE"):
            return float(raw)
        return int(raw)

    def _read_ident(self) -> str:
        m = re.match(r"[A-Za-z_][A-Za-z0-9_]*", self.src[self.i :])
        if not m:
            raise LuaParseError(f"Expected identifier at {self.i}")
        val = m.group(0)
        self.i += len(val)
        return val

    def _parse_value(self) -> Any:
        self._skip_ws_and_comments()
        if self.i >= self.n:
            raise LuaParseError("Unexpected end of input")
        ch = self.src[self.i]
        if ch == "{":
            return self._parse_table()
        if ch in ('"', "'"):
            return self._read_string()
        if ch == "[":
            eq_count = self._peek_long_bracket()
            if eq_count is not None:
                return self._read_long_bracket(eq_count)
            raise LuaParseError(f"Unexpected '[' at {self.i}")
        if ch.isdigit() or ch == "." or (ch == "-" and self.i + 1 < self.n and (self.src[self.i + 1].isdigit() or self.src[self.i + 1] == ".")):
            return self._read_number()
        if ch.isalpha() or ch == "_":
            ident = self._read_ident()
            if ident == "true":
                return True
            if ident == "false":
                return False
            if ident == "nil":
                return None
            return ident
        raise LuaParseError(f"Unexpected character {ch!r} at {self.i}")

    def _parse_table(self) -> dict[Any, Any] | list[Any]:
        self.i += 1  # consume '{'
        entries: list[tuple[Any, Any, bool]] = []
        seq_idx = 1
        while True:
            self._skip_ws_and_comments()
            if self.i >= self.n:
                raise LuaParseError("Unterminated table")
            if self.src[self.i] == "}":
                self.i += 1
                break

            if self.src[self.i] == "[":
                eq_count = self._peek_long_bracket()
                if eq_count is not None:
                    # Positional long string value
                    val = self._read_long_bracket(eq_count)
                    entries.append((seq_idx, val, True))
                    seq_idx += 1
                else:
                    self.i += 1  # '['
                    key = self._parse_value()
                    self._skip_ws_and_comments()
                    if self.i >= self.n or self.src[self.i] != "]":
                        raise LuaParseError(f"Expected ']' at {self.i}")
                    self.i += 1
                    self._skip_ws_and_comments()
                    if self.i >= self.n or self.src[self.i] != "=":
                        raise LuaParseError(f"Expected '=' at {self.i}")
                    self.i += 1
                    val = self._parse_value()
                    entries.append((key, val, False))
            else:
                saved = self.i
                parsed_named = False
                if self.src[self.i].isalpha() or self.src[self.i] == "_":
                    ident = self._read_ident()
                    self._skip_ws_and_comments()
                    if self.i < self.n and self.src[self.i] == "=" and (self.i + 1 >= self.n or self.src[self.i + 1] != "="):
                        self.i += 1
                        val = self._parse_value()
                        entries.append((ident, val, False))
                        parsed_named = True
                    else:
                        self.i = saved
                if not parsed_named:
                    val = self._parse_value()
                    entries.append((seq_idx, val, True))
                    seq_idx += 1

            self._skip_ws_and_comments()
            if self.i < self.n and self.src[self.i] in ",;":
                self.i += 1

        if not entries:
            return {}
        if all(is_pos for _, _, is_pos in entries):
            return [val for _, val, _ in entries]
        return {k: v for k, v, _ in entries}

    def parse(self) -> Any:
        self._skip_ws_and_comments()
        if self.src[self.i : self.i + 6] == "return" and (
            self.i + 6 >= self.n or not (self.src[self.i + 6].isalnum() or self.src[self.i + 6] == "_")
        ):
            self.i += 6
        return self._parse_value()


def parse_lua_table(src: str) -> Any:
    """Parse a KOReader Lua table snippet (`return { ... }`)."""
    return _LuaParser(src).parse()


def _as_int(val: Any) -> int | None:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, (int, float)):
        return int(val)
    if isinstance(val, str) and val.strip().isdigit():
        return int(val.strip())
    return None


def _as_float(val: Any) -> float | None:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    return None


def _extract_date_str(data: dict[Any, Any], metadata_path: pathlib.Path) -> str:
    summary = data.get("summary")
    if isinstance(summary, dict):
        mod = summary.get("modified")
        if isinstance(mod, str) and mod.strip():
            return mod.strip()[:10]
    last_open = data.get("last_open")
    if isinstance(last_open, (int, float)) and last_open > 1_000_000_000:
        return dt.datetime.fromtimestamp(float(last_open)).strftime("%Y-%m-%d")
    return dt.datetime.fromtimestamp(metadata_path.stat().st_mtime).strftime("%Y-%m-%d")


def _extract_highlights(data: dict[Any, Any]) -> list[KoreaderHighlight]:
    results: list[KoreaderHighlight] = []
    seen: set[tuple[str, str, int | None]] = set()

    # 1. Modern KOReader `annotations` array
    ann_raw = data.get("annotations")
    if isinstance(ann_raw, list):
        items = ann_raw
    elif isinstance(ann_raw, dict):
        items = [ann_raw[k] for k in sorted(ann_raw, key=lambda x: int(x) if isinstance(x, int) else 0)]
    else:
        items = []

    for entry in items:
        if not isinstance(entry, dict):
            continue
        text = str(entry.get("text") or "").strip()
        note = str(entry.get("note") or "").strip()
        if not text and not note:
            continue
        pageno = _as_int(entry.get("pageno") or entry.get("page"))
        chapter = str(entry.get("chapter") or "").strip()
        dt_str = str(entry.get("datetime") or "").strip()
        key = (text, note, pageno)
        if key not in seen:
            seen.add(key)
            results.append(
                KoreaderHighlight(
                    text=text,
                    chapter=chapter,
                    pageno=pageno,
                    datetime_str=dt_str,
                    note=note,
                )
            )

    # 2. Legacy KOReader `highlight` nested map: { [pageno] = { [idx] = { text, chapter, datetime, ... } } }
    if not results:
        hl_map = data.get("highlight")
        if isinstance(hl_map, dict):
            page_keys = sorted(hl_map.keys(), key=lambda x: _as_int(x) or 0)
            for pk in page_keys:
                page_entries = hl_map[pk]
                if isinstance(page_entries, dict):
                    iterable = list(page_entries.values())
                elif isinstance(page_entries, list):
                    iterable = page_entries
                else:
                    continue
                for entry in iterable:
                    if not isinstance(entry, dict):
                        continue
                    text = str(entry.get("text") or "").strip()
                    note = str(entry.get("note") or "").strip()
                    if not text and not note:
                        continue
                    pageno = _as_int(entry.get("pageno") or pk)
                    chapter = str(entry.get("chapter") or "").strip()
                    dt_str = str(entry.get("datetime") or "").strip()
                    key = (text, note, pageno)
                    if key not in seen:
                        seen.add(key)
                        results.append(
                            KoreaderHighlight(
                                text=text,
                                chapter=chapter,
                                pageno=pageno,
                                datetime_str=dt_str,
                                note=note,
                            )
                        )

    return results


def _infer_book_filename(sdr_path: pathlib.Path, metadata_path: pathlib.Path, data: dict[Any, Any]) -> str:
    doc_path = data.get("doc_path")
    if isinstance(doc_path, str) and doc_path.strip():
        return pathlib.PurePosixPath(doc_path.replace("\\", "/")).name
    stem = sdr_path.name.removesuffix(".sdr")
    ext = metadata_path.name.removeprefix("metadata.").removesuffix(".lua")
    if ext and not stem.lower().endswith(f".{ext.lower()}"):
        return f"{stem}.{ext}"
    return stem


def scan_koreader_books(books_dir: pathlib.Path) -> list[KoreaderBook]:
    """Recursively scan `books_dir` for KOReader `*.sdr/metadata.*.lua` sidecars."""
    if not books_dir.is_dir():
        return []
    found: list[KoreaderBook] = []
    for meta in sorted(books_dir.rglob("*.sdr/metadata.*.lua")):
        if meta.name.endswith(".old"):
            continue
        raw = meta.read_text(encoding="utf-8", errors="replace")
        parsed = parse_lua_table(raw)
        if not isinstance(parsed, dict):
            continue

        sdr_path = meta.parent
        stats = parsed.get("stats") if isinstance(parsed.get("stats"), dict) else {}
        summary = parsed.get("summary") if isinstance(parsed.get("summary"), dict) else {}

        doc_pages = _as_int(parsed.get("doc_pages") or stats.get("pages"))
        last_page = _as_int(parsed.get("last_page") or stats.get("page"))
        pct = _as_float(parsed.get("percent_finished"))
        if pct is None and last_page is not None and doc_pages and doc_pages > 0:
            pct = min(1.0, max(0.0, last_page / doc_pages))
        if last_page is None and pct is not None and doc_pages and doc_pages > 0:
            last_page = max(1, round(pct * doc_pages))

        status = str(summary.get("status") or "").strip().lower()
        found.append(
            KoreaderBook(
                sdr_path=sdr_path,
                metadata_path=meta,
                book_filename=_infer_book_filename(sdr_path, meta, parsed),
                doc_pages=doc_pages,
                last_page=last_page,
                percent_finished=pct,
                status=status,
                modified_date=_extract_date_str(parsed, meta),
                highlights=_extract_highlights(parsed),
            )
        )
    return found
