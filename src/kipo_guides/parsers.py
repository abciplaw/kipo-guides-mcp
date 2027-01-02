"""Multi-format official KIPO IP regulations parser & data_guides builder.

Supports:
  - PDF with embedded bookmarks (`patent_exam`, `patent_tech_guide`, `trial_manual`)
  - PDF with KIPO 5-6 digit page codes (`tm_exam`)
  - PDF specialized classification tables (`tm_similar_criteria`, `tm_service_guide`, `design_articles_2026`)
  - General / statutory PDFs (`design_exam`, `registration_manual`, `pct_guide`, `pct_isa_ipea`, `hague_agreement`, etc.)
  - Broken-CMap / outlined-font PDFs recovered via built-in Windows Korean OCR (`win_ocr.py`, tagged explicitly!)
  - Native HWPX (`zipfile` + `xml.etree.ElementTree`, zero external deps)
  - Native OLE HWP5 (`olefile` + `zlib` BodyText binary stream)
  - Native DOCX (`zipfile` + `word/document.xml`)
"""

from __future__ import annotations

import io
import json
import re
import struct
import tempfile
import xml.etree.ElementTree as ET
import zipfile
import zlib
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .downloader import DEFAULT_GUIDES_DIR, DEFAULT_RAW_DIR, PROJECT_ROOT
from .trademark_special import (
    _clean_ws,
    _write_json,
    normalize_class_no,
    parse_tm_exam_doc,
    parse_tm_service_guide_doc,
    parse_tm_similar_criteria_doc,
)
from .win_ocr import ocr_pdf_with_cache, ocr_specific_pages_with_cache

KST = timezone(timedelta(hours=9))


# =============================================================================
# Text Quality Gate
# =============================================================================


def assess_text_quality(text: str) -> dict[str, Any]:
    s = re.sub(r"\s+", "", text)
    n = len(s)
    if n == 0:
        return {"len": 0, "ko_pct": 0.0, "en_pct": 0.0, "weird_pct": 0.0, "clean": False, "reason": "empty"}
    ko = len(re.findall(r"[\uAC00-\uD7A3]", s))
    en_num = len(re.findall(r"[A-Za-z0-9]", s))
    normal = len(
        re.findall(
            r"[\uAC00-\uD7A3\u4E00-\u9FFFA-Za-z0-9.,;:!?()\[\]{}<>\"'`~@#$%^&*_+=|\\/·ㆍ\-–—◦○●•①-⑳「」『』【】《》〈〉§%★☆※△▲□■◇◈⇒→←↑↓×÷±≤≥°℃]",
            s,
        )
    )
    weird = n - normal
    ko_pct = round(ko / n * 100.0, 1)
    en_pct = round(en_num / n * 100.0, 1)
    weird_pct = round(weird / n * 100.0, 1)
    punct_runs = len(re.findall(r"[!\"#$%&'()*+,\-./:;<=>?@]{5,}", text))

    clean = True
    reason = "ok"
    if n < 30:
        clean, reason = False, "tiny"
    elif ko_pct < 12.0 and en_pct < 35.0:
        clean, reason = False, "broken_cmap_low_ko_en"
    elif weird_pct > 25.0:
        clean, reason = False, "broken_cmap_high_weird"
    elif punct_runs >= 15 and ko_pct < 25.0:
        clean, reason = False, "broken_cmap_punct_runs"
    return {"len": n, "ko_pct": ko_pct, "en_pct": en_pct, "weird_pct": weird_pct, "clean": clean, "reason": reason}


# =============================================================================
# Native HWPX, OLE HWP, DOCX Extractors
# =============================================================================


def _collect_direct_text(elem: ET.Element, stop_tags: set[str]) -> str:
    """Collect text under a <p> element without descending into nested <p>/<table>/<txbxContent>."""
    parts: list[str] = []

    def _walk(node: ET.Element, is_root: bool = False) -> None:
        tag = node.tag.split("}")[-1]
        if not is_root and tag in stop_tags:
            return
        if tag == "t" and node.text:
            parts.append(node.text)
            return
        if tag == "tab":
            parts.append(" ")
            return
        if tag in ("lineBreak", "br"):
            parts.append("\n")
            return
        for child in node:
            _walk(child, False)

    _walk(elem, True)
    return re.sub(r"[ \t]+", " ", "".join(parts)).strip()


def extract_hwpx_text(path: Path) -> str:
    """Extract 1.00x clean reading-order paragraphs and tables from an HWPX ZIP archive (zero nested-<p> duplication)."""
    out_lines: list[str] = []
    stop_in_p = {"p", "tbl", "subList", "drawText", "container", "rect", "ellipse", "polygon", "curve", "connectLine"}

    def _walk_node(node: ET.Element) -> None:
        tag = node.tag.split("}")[-1]
        if tag == "tbl":
            for tr in node:
                if tr.tag.split("}")[-1] != "tr":
                    continue
                cell_texts: list[str] = []
                for tc in tr:
                    if tc.tag.split("}")[-1] != "tc":
                        continue
                    c_lines: list[str] = []
                    for sub in tc.iter():
                        if sub.tag.split("}")[-1] == "p":
                            pt = _collect_direct_text(sub, stop_in_p)
                            if pt:
                                c_lines.append(pt)
                    cell_val = " ".join(c_lines).strip()
                    if cell_val:
                        cell_texts.append(cell_val)
                if cell_texts:
                    out_lines.append(" | ".join(cell_texts))
            return
        if tag == "p":
            txt = _collect_direct_text(node, stop_in_p)
            if txt:
                out_lines.append(txt)
            # Still walk any nested tables/textboxes inside this <p> ONCE (without re-emitting outer text)
            for child in node:
                ctag = child.tag.split("}")[-1]
                if ctag in ("run", "r"):
                    for gchild in child:
                        if gchild.tag.split("}")[-1] in stop_in_p:
                            _walk_node(gchild)
                elif ctag in stop_in_p:
                    _walk_node(child)
            return
        for child in node:
            _walk_node(child)

    with zipfile.ZipFile(path, "r") as zf:
        sec_names = sorted(n for n in zf.namelist() if re.match(r"^Contents/section\d+\.xml$", n, re.I))
        for sn in sec_names:
            root = ET.fromstring(zf.read(sn))
            _walk_node(root)

    return _clean_ws("\n".join(out_lines))


def extract_ole_hwp_text(path: Path) -> str:
    """Extract clean UTF-16LE paragraph text from an OLE HWP5 binary document."""
    import olefile

    out: list[str] = []
    with olefile.OleFileIO(str(path)) as ole:
        header = ole.openstream("FileHeader").read()
        compressed = bool(header[36] & 1)
        sec_names = sorted([e for e in ole.listdir() if e[0] == "BodyText"])
        for sn in sec_names:
            raw = ole.openstream(sn).read()
            data = zlib.decompress(raw, -15) if compressed else raw
            i = 0
            while i + 4 <= len(data):
                hdr = struct.unpack_from("<I", data, i)[0]
                tag_id = hdr & 0x3FF
                size = (hdr >> 20) & 0xFFF
                i += 4
                if size == 0xFFF:
                    size = struct.unpack_from("<I", data, i)[0]
                    i += 4
                payload = data[i : i + size]
                i += size
                if tag_id == 67:  # HWPTAG_PARA_TEXT
                    j = 0
                    chars: list[str] = []
                    while j + 2 <= len(payload):
                        code = struct.unpack_from("<H", payload, j)[0]
                        if code in (1, 2, 3, 11, 12, 14, 15, 16, 17, 18, 21, 22, 23):
                            j += 16
                        elif code in (0, 4, 5, 6, 7, 8, 9, 10, 13, 19, 20, 24, 25, 26, 27, 28, 29, 30, 31):
                            if code in (10, 13):
                                chars.append("\n")
                            elif code == 9:
                                chars.append(" ")
                            j += 2
                        elif 0xD800 <= code <= 0xDFFF:
                            # Skip lone UTF-16 surrogate code units in HWP5 control streams
                            j += 2
                        else:
                            chars.append(chr(code))
                            j += 2
                    line = re.sub(r"[ \t]+", " ", "".join(chars)).strip()
                    if line:
                        out.append(line)
    return _clean_ws("\n".join(out))


def _decode_hwp5_para_text(payload: bytes) -> str:
    j = 0
    chars: list[str] = []
    while j + 2 <= len(payload):
        code = struct.unpack_from("<H", payload, j)[0]
        if code in (1, 2, 3, 11, 12, 14, 15, 16, 17, 18, 21, 22, 23):
            j += 16
        elif code in (0, 4, 5, 6, 7, 8, 9, 10, 13, 19, 20, 24, 25, 26, 27, 28, 29, 30, 31):
            if code in (10, 13):
                chars.append("\n")
            elif code == 9:
                chars.append(" ")
            j += 2
        elif 0xD800 <= code <= 0xDFFF:
            j += 2
        else:
            chars.append(chr(code))
            j += 2
    return re.sub(r"[ \t]+", " ", "".join(chars)).strip()


def _format_hwp5_table(nrows: int, ncols: int, cells: list[dict[str, Any]]) -> list[str]:
    """Render an HWP5 binary table with exact rowSpan/colSpan expansion.

    Full-width banner/note rows are emitted as standalone lines; multi-column tables expand
    merged cells and pair each value column with its full column header so reading any single
    line tells you which subject has which rate/amount/value.
    """
    if nrows <= 0 or ncols <= 0 or not cells:
        return []

    grid: list[list[dict[str, Any] | None]] = [[None] * ncols for _ in range(nrows)]
    for c in cells:
        r0, c0, rs, cs = c["row"], c["col"], max(1, c["rspan"]), max(1, c["cspan"])
        for rr in range(r0, min(nrows, r0 + rs)):
            for cc in range(c0, min(ncols, c0 + cs)):
                grid[rr][cc] = c

    def _cell_text(c: dict[str, Any] | None) -> str:
        if not c:
            return ""
        return " ".join(c["lines"]).strip()

    def _is_full_width_row(r: int) -> bool:
        c0 = grid[r][0]
        if c0 is None:
            return False
        return all(grid[r][cc] is c0 for cc in range(ncols))

    out: list[str] = []
    emitted_full_cells: set[int] = set()
    r = 0
    while r < nrows:
        if _is_full_width_row(r):
            c0 = grid[r][0]
            if c0 is not None and id(c0) not in emitted_full_cells:
                emitted_full_cells.add(id(c0))
                for ln in c0["lines"]:
                    if ln.strip():
                        out.append(ln.strip())
            r += 1
            continue

        blk_start = r
        while r < nrows and not _is_full_width_row(r):
            r += 1
        blk_end = r
        blk_rows = list(range(blk_start, blk_end))

        header_end = blk_start
        if len(blk_rows) >= 2:
            r0_cells = [grid[blk_start][cc] for cc in range(ncols) if grid[blk_start][cc] is not None]
            r0_texts = [_cell_text(c) for c in r0_cells]
            is_form_box = any(
                k in t for t in r0_texts for k in ("【", "□", "서명", "귀하", "■", "[별표", "[별지", "특허로(")
            )
            # Only promote header rows when row 0 is concise labels and not a single-row key/value form pair
            if not is_form_box and r0_texts and all(len(t) <= 60 for t in r0_texts if t):
                r0_max_span = 1
                for c in r0_cells:
                    if c["row"] == blk_start and 1 < c["rspan"] <= 3:
                        r0_max_span = max(r0_max_span, c["rspan"])
                if blk_start + r0_max_span < blk_end:
                    header_end = blk_start + r0_max_span

        col_headers: list[str] = []
        if header_end > blk_start:
            for cc in range(ncols):
                parts: list[str] = []
                for hr in range(blk_start, header_end):
                    t = _cell_text(grid[hr][cc])
                    if t and (not parts or parts[-1] != t):
                        parts.append(t)
                col_headers.append(" > ".join(parts))
            uniq_hdrs: list[str] = []
            for h in col_headers:
                if h and (not uniq_hdrs or uniq_hdrs[-1] != h):
                    uniq_hdrs.append(h)
            if uniq_hdrs:
                out.append(" | ".join(uniq_hdrs))

        subj_cols = 0
        if col_headers:
            first_h = col_headers[0]
            if first_h:
                while subj_cols < ncols and col_headers[subj_cols] == first_h:
                    subj_cols += 1
            if subj_cols == ncols:
                subj_cols = 0

        for dr in range(header_end, blk_end):
            row_cells = [grid[dr][cc] for cc in range(ncols)]
            if col_headers and 0 < subj_cols < ncols:
                subj_parts: list[str] = []
                for cc in range(subj_cols):
                    t = _cell_text(row_cells[cc])
                    if t and (not subj_parts or subj_parts[-1] != t):
                        subj_parts.append(t)
                subj_str = " > ".join(subj_parts)
                val_parts: list[str] = []
                seen_val_ids: set[int] = set()
                for cc in range(subj_cols, ncols):
                    c = row_cells[cc]
                    val = _cell_text(c)
                    ch = col_headers[cc]
                    if c is not None and id(c) in seen_val_ids and cc > subj_cols and col_headers[cc] == col_headers[cc - 1]:
                        continue
                    if c is not None:
                        seen_val_ids.add(id(c))
                    if ch and val:
                        val_parts.append(f"{ch}: {val}")
                    elif val:
                        val_parts.append(val)
                parts = ([subj_str] if subj_str else []) + val_parts
                if parts:
                    out.append(" | ".join(parts))
            else:
                row_parts: list[str] = []
                prev_id: int | None = None
                for c in row_cells:
                    if c is None or id(c) == prev_id:
                        continue
                    prev_id = id(c)
                    t = _cell_text(c)
                    if t:
                        row_parts.append(t)
                if row_parts:
                    out.append(" | ".join(row_parts))

    return out


def extract_ole_hwp_structured(source: Path | bytes) -> str:
    """Extract UTF-16LE paragraphs and span-expanded tables from an OLE HWP5 binary document."""
    import olefile

    out: list[str] = []
    ole_arg: Any = io.BytesIO(source) if isinstance(source, (bytes, bytearray)) else str(source)
    with olefile.OleFileIO(ole_arg) as ole:
        header = ole.openstream("FileHeader").read()
        compressed = bool(header[36] & 1)
        sec_names = sorted([e for e in ole.listdir() if e[0] == "BodyText"])
        for sn in sec_names:
            raw = ole.openstream(sn).read()
            data = zlib.decompress(raw, -15) if compressed else raw
            i = 0
            records: list[tuple[int, int, bytes]] = []
            while i + 4 <= len(data):
                hdr = struct.unpack_from("<I", data, i)[0]
                tag_id = hdr & 0x3FF
                level = (hdr >> 10) & 0x3FF
                size = (hdr >> 20) & 0xFFF
                i += 4
                if size == 0xFFF:
                    size = struct.unpack_from("<I", data, i)[0]
                    i += 4
                payload = data[i : i + size]
                i += size
                records.append((tag_id, level, payload))

            nrec = len(records)

            def _consume_table_into(start_idx: int, dest_buf: list[str]) -> int:
                _tid, tbl_lvl, pl = records[start_idx]
                if len(pl) < 8:
                    return start_idx + 1
                _, nrows, ncols = struct.unpack_from("<IHH", pl, 0)
                cells: list[dict[str, Any]] = []
                cur_cell: dict[str, Any] | None = None
                k = start_idx + 1
                while k < nrec:
                    ktid, klvl, kpl = records[k]
                    if klvl < tbl_lvl:
                        break
                    if ktid == 72 and klvl == tbl_lvl and len(kpl) >= 16:
                        col, row, cspan, rspan = struct.unpack_from("<HHHH", kpl, 8)
                        cur_cell = {"col": col, "row": row, "cspan": cspan, "rspan": rspan, "lines": []}
                        cells.append(cur_cell)
                        k += 1
                        continue
                    if ktid == 77 and klvl > tbl_lvl:
                        sub_buf: list[str] = []
                        k = _consume_table_into(k, sub_buf)
                        if cur_cell is not None:
                            cur_cell["lines"].extend(sub_buf)
                        continue
                    if ktid == 67 and klvl > tbl_lvl and cur_cell is not None:
                        txt = _decode_hwp5_para_text(kpl)
                        if txt:
                            cur_cell["lines"].append(txt)
                    k += 1
                dest_buf.extend(_format_hwp5_table(nrows, ncols, cells))
                return k

            idx = 0
            while idx < nrec:
                tid, _lvl, pl = records[idx]
                if tid == 77:
                    idx = _consume_table_into(idx, out)
                    continue
                if tid == 67:
                    txt = _decode_hwp5_para_text(pl)
                    if txt:
                        out.append(txt)
                idx += 1
    return _clean_ws("\n".join(out))


def _extract_hwpx_bytes(raw: bytes) -> str:
    out_lines: list[str] = []
    stop_in_p = {"p", "tbl", "subList", "drawText", "container", "rect", "ellipse", "polygon", "curve", "connectLine"}

    def _walk_node(node: ET.Element) -> None:
        tag = node.tag.split("}")[-1]
        if tag == "tbl":
            for tr in node:
                if tr.tag.split("}")[-1] != "tr":
                    continue
                cell_texts: list[str] = []
                for tc in tr:
                    if tc.tag.split("}")[-1] != "tc":
                        continue
                    c_lines: list[str] = []
                    for sub in tc.iter():
                        if sub.tag.split("}")[-1] == "p":
                            pt = _collect_direct_text(sub, stop_in_p)
                            if pt:
                                c_lines.append(pt)
                    cell_val = " ".join(c_lines).strip()
                    if cell_val:
                        cell_texts.append(cell_val)
                if cell_texts:
                    out_lines.append(" | ".join(cell_texts))
            return
        if tag == "p":
            txt = _collect_direct_text(node, stop_in_p)
            if txt:
                out_lines.append(txt)
            for child in node:
                ctag = child.tag.split("}")[-1]
                if ctag in ("run", "r"):
                    for gchild in child:
                        if gchild.tag.split("}")[-1] in stop_in_p:
                            _walk_node(gchild)
                elif ctag in stop_in_p:
                    _walk_node(child)
            return
        for child in node:
            _walk_node(child)

    with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
        sec_names = sorted(n for n in zf.namelist() if re.match(r"^Contents/section\d+\.xml$", n, re.I))
        for sn in sec_names:
            root = ET.fromstring(zf.read(sn))
            _walk_node(root)
    return _clean_ws("\n".join(out_lines))


def extract_law_bundle_text(path: Path, ocr_cache_dir: Path | None = None) -> tuple[str, str, dict[str, str]]:
    """Extract unified text from a law.go.kr ZIP bundle (HWPX body + structured HWP/PDF annexes & forms).

    Returns (full_text, extraction_method, official_titles_by_section_id).
    """
    import pymupdf

    parts_out: list[str] = []
    used_methods: list[str] = []
    official_titles: dict[str, str] = {}
    any_ocr = False

    with zipfile.ZipFile(path, "r") as zf:
        bmeta = json.loads(zf.read("_law_bundle.json").decode("utf-8"))
        law_name = bmeta.get("law_name", "")
        for mem in bmeta.get("members", []):
            arc = mem["arcname"]
            raw = zf.read(arc)
            kind = mem.get("kind", "")
            mg = mem.get("magic", "")
            title = mem.get("title", "")

            if kind in ("table", "form") and title:
                m_t_ann = re.match(r"^\[별표(?:\s*(\d+[^\]]*))?\s*\]\s*(.*)$", title)
                m_t_frm = re.match(r"^\[별지\s*제\s*(\d+[^\]]*)\]\s*(.*)$", title)
                if m_t_ann:
                    anum = (m_t_ann.group(1) or "").strip()
                    sid_k = f"별표{re.sub(r'\s+', '', anum)}" if anum else "별표"
                    nm = re.sub(r"<[^>]+>", "", m_t_ann.group(2)).strip()
                    if nm:
                        official_titles[sid_k] = nm
                elif m_t_frm:
                    fnum = re.sub(r"\s+", "", m_t_frm.group(1))
                    sid_k = f"별지제{fnum}"
                    nm = re.sub(r"<[^>]+>", "", m_t_frm.group(2)).strip()
                    if nm:
                        official_titles[sid_k] = nm

            if mg == "deleted_notice":
                txt = _clean_ws(raw.decode("utf-8", errors="replace"))
            elif mg == "zip_or_hwpx":
                txt = _extract_hwpx_bytes(raw)
                if "hwpx_xml_native" not in used_methods:
                    used_methods.append("hwpx_xml_native")
            elif mg == "ole_hwp":
                txt = extract_ole_hwp_structured(raw)
                if "hwp5_ole_structured" not in used_methods:
                    used_methods.append("hwp5_ole_structured")
            elif mg == "pdf":
                with pymupdf.open(stream=raw, filetype="pdf") as d:
                    p_texts = [_clean_ws(pg.get_text("text")) for pg in d]
                joined = "\n".join(p for p in p_texts if p)
                if not assess_text_quality(joined)["clean"] and ocr_cache_dir is not None:
                    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tf:
                        tf.write(raw)
                        tmp_pdf = Path(tf.name)
                    try:
                        ocr_ps = ocr_pdf_with_cache(
                            pdf_path=tmp_pdf,
                            doc_id=f"{bmeta.get('doc_id', 'law')}_{mem.get('byl_seq', arc)}",
                            cache_dir=ocr_cache_dir,
                            dpi=175,
                            workers=4,
                            sha256=mem.get("sha256", ""),
                        )
                        txt = _clean_ws("\n".join(p.get("text", "") for p in ocr_ps))
                        any_ocr = True
                    finally:
                        tmp_pdf.unlink(missing_ok=True)
                else:
                    txt = _clean_ws(joined)
                if "pymupdf_native" not in used_methods:
                    used_methods.append("pymupdf_native")
            else:
                txt = ""

            if not txt:
                continue

            if kind in ("table", "form"):
                # Ensure canonical law-prefixed header at top if the official form omits it (e.g. English PCT forms)
                head_lines = [ln.strip() for ln in txt.splitlines()[:5] if ln.strip()]
                has_hdr = any(
                    re.match(r"^(?:■\s*[^\[]+?\s+)?\[(?:별표|별지)", hl)
                    for hl in head_lines
                )
                if not has_hdr and title:
                    txt = f"■ {law_name} {title}\n{txt}"
                # Prevent inner cross-references inside a form/annex from being misread as a new top-level annex
                safe_lines: list[str] = []
                for li, ln in enumerate(txt.splitlines()):
                    ls = ln.strip()
                    if li > 0 and re.match(r"^(?:■\s*[^\[]+?\s+)?\[(?:별표|별지)", ls):
                        # Keep top header (li==0), neutralize accidental line-start cross-ref inside the same file
                        if not (li <= 2 and not re.match(r"^(?:■\s*[^\[]+?\s+)?\[(?:별표|별지)", txt.splitlines()[0].strip())):
                            ln = "  " + ls if not ls.startswith("■") else ln
                    safe_lines.append(ln)
                txt = "\n".join(safe_lines)

            parts_out.append(txt)

    method_str = "+".join(used_methods) if used_methods else "law_bundle"
    if any_ocr:
        method_str += "+windows_korean_ocr"
    return _clean_ws("\n\n".join(parts_out)), method_str, official_titles


def extract_docx_text(path: Path) -> str:
    """Extract 1.00x clean paragraphs and tables from a DOCX archive (zero nested-<p>/textbox duplication)."""
    out_lines: list[str] = []
    stop_in_p = {"p", "tbl", "txbxContent", "Fallback"}

    def _walk_node(node: ET.Element) -> None:
        tag = node.tag.split("}")[-1]
        if tag == "Fallback":
            # Avoid duplicate mc:AlternateContent Fallback copy of textboxes
            return
        if tag == "tbl":
            for tr in node:
                if tr.tag.split("}")[-1] != "tr":
                    continue
                cell_texts: list[str] = []
                for tc in tr:
                    if tc.tag.split("}")[-1] != "tc":
                        continue
                    c_lines: list[str] = []
                    for sub in tc:
                        if sub.tag.split("}")[-1] == "p":
                            pt = _collect_direct_text(sub, stop_in_p)
                            if pt:
                                c_lines.append(pt)
                    cv = " ".join(c_lines).strip()
                    if cv:
                        cell_texts.append(cv)
                if cell_texts:
                    out_lines.append(" | ".join(cell_texts))
            return
        if tag == "p":
            txt = _collect_direct_text(node, stop_in_p)
            if txt:
                out_lines.append(txt)
            # Extract textboxes inside this paragraph once (skipping AlternateContent/Fallback)
            for child in node:
                _walk_embedded_boxes(child)
            return
        for child in node:
            _walk_node(child)

    def _walk_embedded_boxes(node: ET.Element) -> None:
        tag = node.tag.split("}")[-1]
        if tag == "Fallback":
            return
        if tag == "txbxContent":
            for child in node:
                _walk_node(child)
            return
        if tag in ("p", "tbl"):
            return
        for child in node:
            _walk_embedded_boxes(child)

    with zipfile.ZipFile(path, "r") as zf:
        root = ET.fromstring(zf.read("word/document.xml"))
        body = next((c for c in root if c.tag.split("}")[-1] == "body"), root)
        _walk_node(body)
    return _clean_ws("\n".join(out_lines))


# =============================================================================
# Specialized Design Articles 2026 Parser (로카르노 15판)
# =============================================================================


def parse_design_articles_doc(
    pdf_path: Path,
    doc_out_dir: Path,
    design_articles_dir: Path,
    spec: dict[str, Any],
) -> dict[str, Any]:
    """Parse 2026 디자인 물품류별 물품목록 PDF into structured class/subgroup/article JSON."""
    import pymupdf

    doc = pymupdf.open(str(pdf_path))
    try:
        design_articles_dir.mkdir(parents=True, exist_ok=True)
        sec_dir = doc_out_dir / "sections"
        sec_dir.mkdir(parents=True, exist_ok=True)

        classes_meta: dict[str, dict[str, Any]] = {}
        articles: list[dict[str, Any]] = []
        set_articles_pages: list[dict[str, Any]] = []
        general_pages: list[dict[str, Any]] = []

        # Include front matter / 고시 제2025-8호 총칙 (p.1..15)
        for idx in range(0, min(15, len(doc))):
            ft_p = _clean_ws(doc[idx].get_text("text"))
            if len(ft_p) >= 25:
                general_pages.append({"pdf_page": idx + 1, "text": ft_p})

        cur_cls = ""
        cur_cls_name = ""
        cur_group = ""
        cur_scope = ""
        mode = ""  # 'scope' | 'names' | 'notes' | 'set_appendix'
        in_appendix = False
        cls_title_norms: set[str] = set()

        def _is_balanced(text: str) -> bool:
            return text.count("(") <= text.count(")") and text.count("[") <= text.count("]")

        def _split_ko_en(entry: str) -> tuple[str, str]:
            # Split on the LAST balanced ASCII-starting (...) group so '안전복(EOD)(Protective suits...)' works cleanly
            s = entry.strip()
            if s.endswith(")"):
                depth = 0
                open_idx = -1
                for pos in range(len(s) - 1, -1, -1):
                    ch = s[pos]
                    if ch == ")":
                        depth += 1
                    elif ch == "(":
                        depth -= 1
                        if depth == 0:
                            open_idx = pos
                            break
                if open_idx > 0:
                    inner = s[open_idx + 1 : -1].strip()
                    outer = s[:open_idx].strip()
                    if outer and re.match(r"^[A-Za-z0-9]", inner) and not re.search(r"[\uAC00-\uD7A3]", inner):
                        return outer, inner
            return s, ""

        for idx in range(15, len(doc)):
            pdf_page = idx + 1
            raw = doc[idx].get_text("text")
            lines = [re.sub(r"[ \t]+", " ", ln.replace("\u00a0", " ")).strip() for ln in raw.splitlines()]
            lines = [ln for ln in lines if ln]
            if not lines:
                continue

            page_joined = " ".join(lines[:6])
            if "한 벌 물품의 구분" in page_joined or "부록" in lines[:3]:
                in_appendix = True

            if in_appendix:
                set_articles_pages.append({"pdf_page": pdf_page, "text": "\n".join(lines)})
                continue

            # Detect class divider page (contains "군" + "물품의 범위" table overview and NO "물품의 명칭" -> reset mode)
            if "물품의 명칭" not in raw and ("★주" in raw or ("군" in lines and "물품의 범위" in lines)):
                mode = ""
                # Find the class declared on this divider page (often near bottom: "제N류" + title)
                for li, ln_d in enumerate(lines):
                    mcd = re.match(r"^제\s*(\d{1,2})\s*류$", ln_d)
                    if mcd:
                        c_div = f"{int(mcd.group(1)):02d}"
                        cur_cls = c_div
                        cur_group = ""
                        cur_scope = ""
                        if li + 1 < len(lines) and not re.match(r"^(제\s*\d+\s*류|-\s*\d+\s*-|\d{2}군|★|물품의)", lines[li + 1]):
                            cur_cls_name = lines[li + 1]
                            cls_title_norms.add(re.sub(r"\s+", "", cur_cls_name))
                        if cur_cls not in classes_meta:
                            classes_meta[cur_cls] = {
                                "class_no": cur_cls,
                                "class_name": cur_cls_name,
                                "notes": [],
                                "subgroups": {},
                                "pdf_pages": [],
                            }
                        if pdf_page not in classes_meta[cur_cls]["pdf_pages"]:
                            classes_meta[cur_cls]["pdf_pages"].append(pdf_page)
                # Collect ★주 notes on this divider page cleanly
                if cur_cls and cur_cls in classes_meta:
                    note_buf: list[str] = []
                    collecting = False
                    for ln_d in lines:
                        if ln_d.startswith("★"):
                            collecting = True
                            note_buf.append(ln_d)
                        elif collecting:
                            if ln_d in ("군", "물품의 범위") or re.match(r"^(제\s*\d+\s*류|\d{2}$)", ln_d):
                                collecting = False
                            else:
                                note_buf.append(ln_d)
                    if note_buf:
                        classes_meta[cur_cls]["notes"].append(" ".join(note_buf))
                continue

            i = 0
            while i < len(lines):
                ln = lines[i]
                if re.fullmatch(r"-\s*\d+\s*-", ln):
                    i += 1
                    continue

                # Class header e.g. "제1 류" followed by class name line (both new class AND continuation page!)
                mc = re.match(r"^제\s*(\d{1,2})\s*류$", ln)
                if mc:
                    new_cls = f"{int(mc.group(1)):02d}"
                    is_new = new_cls != cur_cls
                    if is_new:
                        cur_cls = new_cls
                        cur_group = ""
                        cur_scope = ""
                        mode = ""
                    # ALWAYS check & consume repeated class title line right after "제N 류"
                    if i + 1 < len(lines):
                        nxt = lines[i + 1]
                        nxt_norm = re.sub(r"\s+", "", nxt)
                        if is_new and not re.match(r"^(제\s*\d+\s*류|-\s*\d+\s*-|\d{2}군|★|물품의)", nxt):
                            cur_cls_name = nxt
                            cls_title_norms.add(nxt_norm)
                            i += 1
                        elif not is_new and (
                            nxt_norm == re.sub(r"\s+", "", cur_cls_name)
                            or nxt_norm in cls_title_norms
                            or (i <= 3 and not re.match(r"^(제\s*\d+\s*류|-\s*\d+\s*-|\d{2}군|★|물품의)", nxt) and "(" not in nxt)
                        ):
                            i += 1
                    if cur_cls not in classes_meta:
                        classes_meta[cur_cls] = {
                            "class_no": cur_cls,
                            "class_name": cur_cls_name,
                            "notes": [],
                            "subgroups": {},
                            "pdf_pages": [],
                        }
                    if pdf_page not in classes_meta[cur_cls]["pdf_pages"]:
                        classes_meta[cur_cls]["pdf_pages"].append(pdf_page)
                    i += 1
                    continue

                # Skip stray running class title at top of continuation page
                if cur_cls and i <= 3 and re.sub(r"\s+", "", ln) in cls_title_norms:
                    i += 1
                    continue

                if cur_cls and ln.startswith("★"):
                    classes_meta[cur_cls]["notes"].append(ln)
                    mode = "notes"
                    i += 1
                    continue

                mg = re.match(r"^(\d{2})군$", ln)
                if mg and cur_cls:
                    cur_group = mg.group(1)
                    cur_scope = ""
                    mode = ""
                    if cur_group not in classes_meta[cur_cls]["subgroups"]:
                        classes_meta[cur_cls]["subgroups"][cur_group] = {
                            "subgroup": cur_group,
                            "scope": "",
                            "article_count": 0,
                            "pdf_page": pdf_page,
                        }
                    i += 1
                    continue

                if ln == "물품의 범위":
                    mode = "scope"
                    i += 1
                    continue
                if ln == "물품의 명칭":
                    mode = "names"
                    i += 1
                    continue

                if mode == "notes" and cur_cls:
                    classes_meta[cur_cls]["notes"][-1] = (classes_meta[cur_cls]["notes"][-1] + " " + ln).strip()
                    i += 1
                    continue

                if mode == "scope" and cur_cls and cur_group:
                    cur_scope = (cur_scope + " " + ln).strip()
                    classes_meta[cur_cls]["subgroups"][cur_group]["scope"] = cur_scope
                    i += 1
                    continue

                if mode == "names" and cur_cls and cur_group:
                    # Guard against note/prose leakage (e.g. "나. ... 제외한다.")
                    if re.match(r"^[가-하]\.\s+", ln) and ("포함하지 않는다" in ln or "제외" in ln or "포함한다" in ln):
                        classes_meta[cur_cls]["notes"].append(ln)
                        mode = "notes"
                        i += 1
                        continue
                    # Merge wrapped lines until parentheses & brackets balance
                    entry_txt = ln
                    merges = 0
                    while not _is_balanced(entry_txt) and i + 1 < len(lines) and merges < 4:
                        nxt = lines[i + 1]
                        if re.match(r"^(제\s*\d+\s*류|\d{2}군|물품의|-\s*\d+\s*-|★)", nxt):
                            break
                        # Join Korean split without space if inside '[...]' Korean word break, else space
                        if re.search(r"[\uAC00-\uD7A3]$", entry_txt) and re.match(r"^[\uAC00-\uD7A3\]]", nxt) and entry_txt.count("[") > entry_txt.count("]"):
                            entry_txt = entry_txt + nxt
                        else:
                            entry_txt = entry_txt + " " + nxt
                        i += 1
                        merges += 1

                    # Dangling English tail without Korean or opening '(' -> attach to previous article
                    if (
                        articles
                        and articles[-1]["class_no"] == cur_cls
                        and articles[-1]["subgroup"] == cur_group
                        and not re.search(r"[\uAC00-\uD7A3]", entry_txt)
                        and entry_txt.endswith(")")
                        and "(" not in entry_txt
                    ):
                        prev_en = articles[-1]["en_name"]
                        tail = entry_txt.rstrip(")").strip()
                        articles[-1]["en_name"] = (prev_en + " " + tail).strip()
                        i += 1
                        continue

                    ko_name, en_name = _split_ko_en(entry_txt)
                    ko_norm = re.sub(r"\s+", "", ko_name)
                    if (
                        ko_name
                        and not re.match(r"^(군|류|쪽)$", ko_name)
                        and ko_norm not in cls_title_norms
                        and not ko_name.endswith(("포함하지 않는다.", "제외한다.", "포함한다."))
                    ):
                        articles.append(
                            {
                                "class_no": cur_cls,
                                "class_name": classes_meta[cur_cls]["class_name"],
                                "subgroup": cur_group,
                                "code": f"{cur_cls}-{cur_group}",
                                "ko_name": ko_name,
                                "en_name": en_name,
                                "pdf_page": pdf_page,
                            }
                        )
                        classes_meta[cur_cls]["subgroups"][cur_group]["article_count"] += 1
                i += 1

        # Save specialized Design Articles DB (both edition-agnostic latest and legacy alias)
        doc_id_key = spec.get("doc_id", "design_articles_2026")
        title_label = spec.get("title", "디자인 물품류별 물품목록")
        edition_label = spec.get("edition", "")
        db_payload = {
            "doc_id": doc_id_key,
            "document": title_label,
            "edition": edition_label,
            "class_count": len(classes_meta),
            "article_count": len(articles),
            "classes": classes_meta,
            "articles": articles,
        }
        _write_json(design_articles_dir / "articles_latest.json", db_payload)
        _write_json(design_articles_dir / "articles_2026.json", db_payload)

        # Build per-class sections & search chunks
        by_cls: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for a in articles:
            by_cls[a["class_no"]].append(a)

        toc_entries: list[dict[str, Any]] = []
        chunks: list[dict[str, Any]] = []
        if general_pages:
            gen_txt = "\n\n".join(f"[PDF p.{p['pdf_page']}]\n{p['text']}" for p in general_pages)
            ps_g, pe_g = general_pages[0]["pdf_page"], general_pages[-1]["pdf_page"]
            cit_g = f"{title_label}({edition_label}) 총칙 및 목차, PDF p.{ps_g}~{pe_g}"
            _write_json(
                sec_dir / "GENERAL.json",
                {
                    "doc_id": doc_id_key,
                    "section_id": "GENERAL",
                    "title": "고시 총칙 및 목차",
                    "hierarchy": "총칙 및 목차",
                    "pdf_page_start": ps_g,
                    "pdf_page_end": pe_g,
                    "citation": cit_g,
                    "pages": general_pages,
                    "text": gen_txt,
                },
            )
            toc_entries.append(
                {
                    "section_id": "GENERAL",
                    "title": "고시 총칙 및 목차",
                    "hierarchy": "총칙 및 목차",
                    "pdf_page_start": ps_g,
                    "pdf_page_end": pe_g,
                }
            )
            chunks.append(
                {
                    "doc_id": doc_id_key,
                    "domain": "design",
                    "section_id": "GENERAL",
                    "title": f"{title_label} 총칙",
                    "hierarchy": "총칙 및 목차",
                    "citation": cit_g,
                    "pdf_pages": [p["pdf_page"] for p in general_pages],
                    "text": gen_txt,
                }
            )
        for cno in sorted(classes_meta):
            cm = classes_meta[cno]
            c_arts = by_cls.get(cno, [])
            p_start = cm["pdf_pages"][0] if cm["pdf_pages"] else 1
            p_end = cm["pdf_pages"][-1] if cm["pdf_pages"] else p_start
            sid = f"C{cno}"
            cit = f"{title_label}({edition_label}) 제{int(cno)}류({cm['class_name']}), PDF p.{p_start}~{p_end}"

            lines_out = [f"[제{int(cno)}류 {cm['class_name']}]"]
            for note in cm["notes"]:
                lines_out.append(note)
            for sg_no in sorted(cm["subgroups"]):
                sg = cm["subgroups"][sg_no]
                sg_arts = [a for a in c_arts if a["subgroup"] == sg_no]
                names_str = ", ".join(f"{a['ko_name']}({a['en_name']})" if a["en_name"] else a["ko_name"] for a in sg_arts)
                lines_out.append(f"\n[{cno}-{sg_no}군] 범위: {sg['scope']}\n물품명칭({len(sg_arts)}건): {names_str}")

            full_txt = "\n".join(lines_out)
            _write_json(
                sec_dir / f"{sid}.json",
                {
                    "doc_id": doc_id_key,
                    "section_id": sid,
                    "title": f"제{int(cno)}류 {cm['class_name']}",
                    "hierarchy": f"제{int(cno)}류 {cm['class_name']}",
                    "pdf_page_start": p_start,
                    "pdf_page_end": p_end,
                    "citation": cit,
                    "article_count": len(c_arts),
                    "text": full_txt,
                },
            )
            toc_entries.append(
                {
                    "section_id": sid,
                    "title": f"제{int(cno)}류 {cm['class_name']} ({len(c_arts)}건)",
                    "hierarchy": f"제{int(cno)}류 {cm['class_name']}",
                    "pdf_page_start": p_start,
                    "pdf_page_end": p_end,
                }
            )
            chunks.append(
                {
                    "doc_id": doc_id_key,
                    "domain": "design",
                    "section_id": sid,
                    "title": f"디자인 물품목록 제{int(cno)}류 {cm['class_name']}",
                    "hierarchy": f"제{int(cno)}류 {cm['class_name']}",
                    "citation": cit,
                    "pdf_pages": cm["pdf_pages"],
                    "text": full_txt,
                }
            )

        if set_articles_pages:
            ap_txt = "\n\n".join(f"[PDF p.{p['pdf_page']}]\n{p['text']}" for p in set_articles_pages)
            p_s, p_e = set_articles_pages[0]["pdf_page"], set_articles_pages[-1]["pdf_page"]
            cit = f"{title_label} 부록 한 벌 물품의 구분, PDF p.{p_s}~{p_e}"
            _write_json(
                sec_dir / "APPENDIX_SETS.json",
                {
                    "doc_id": doc_id_key,
                    "section_id": "APPENDIX_SETS",
                    "title": "부록: 한 벌 물품의 구분",
                    "hierarchy": "부록 > 한 벌 물품의 구분",
                    "pdf_page_start": p_s,
                    "pdf_page_end": p_e,
                    "citation": cit,
                    "text": ap_txt,
                },
            )
            toc_entries.append(
                {
                    "section_id": "APPENDIX_SETS",
                    "title": "부록: 한 벌 물품의 구분",
                    "hierarchy": "부록 > 한 벌 물품의 구분",
                    "pdf_page_start": p_s,
                    "pdf_page_end": p_e,
                }
            )
            chunks.append(
                {
                    "doc_id": doc_id_key,
                    "domain": "design",
                    "section_id": "APPENDIX_SETS",
                    "title": "디자인 물품목록 부록: 한 벌 물품의 구분",
                    "hierarchy": "부록 > 한 벌 물품의 구분",
                    "citation": cit,
                    "pdf_pages": [p["pdf_page"] for p in set_articles_pages],
                    "text": ap_txt,
                }
            )

        toc_data = {
            "doc_id": doc_id_key,
            "domain": "design",
            "title": title_label,
            "edition": edition_label,
            "extraction_method": "pymupdf_design_articles_structured",
            "total_pages": len(doc),
            "section_count": len(toc_entries),
            "special_counts": {"class_count": len(classes_meta), "article_count": len(articles)},
            "extracted_chars": sum(len(c["text"]) for c in chunks),
            "sections": toc_entries,
        }
        _write_json(doc_out_dir / "toc.json", toc_data)
        md = [
            f"# {spec['title']} ({spec['edition']})",
            f"- 총 {len(classes_meta)}개 류 / 공식 물품명칭 {len(articles)}건",
            "",
        ] + [f"- `{s['section_id']}` **{s['title']}** (PDF p.{s['pdf_page_start']}~{s['pdf_page_end']})" for s in toc_entries]
        (doc_out_dir / "toc.md").write_text("\n".join(md) + "\n", encoding="utf-8")
        return {"toc": toc_data, "chunks": chunks}
    finally:
        doc.close()


# =============================================================================
# Generic Statutory / Bookmark-PDF / Heading-PDF / OCR-PDF Parsers
# =============================================================================


_FORM_BOILERPLATE_RE = re.compile(
    r"^(?:특허로\(|온라인으로\s*제출|\(앞쪽\)|\(뒤쪽\)|\(제\d+쪽\)|\(\s*\d+\s*쪽|\(총\s*\d+쪽|210[㎜m]|※|\d+쪽\s*중)"
)


def _extract_statutory_annex_title(
    label_prefix: str,
    raw_rest: str,
    lines: list[str],
    idx_l: int,
    has_law_prefix: bool,
    fallback_id: str,
    official_name: str | None = None,
) -> str:
    """Resolve human-searchable annex/form title while preserving existing 48-doc behavior."""
    rest = raw_rest.strip()
    rest_primary = rest.split("|", 1)[0].strip()
    is_angle_only = bool(re.fullmatch(r"<[^>]+>", rest_primary))
    if not has_law_prefix and not is_angle_only and not official_name:
        return rest or fallback_id

    rev_tags = re.findall(r"<[^>]+>", rest_primary)
    rev_suffix = " ".join(rev_tags).strip()
    name_part = official_name or re.sub(r"<[^>]+>", "", rest_primary).strip()

    if not name_part:
        for look in range(idx_l + 1, min(len(lines), idx_l + 8)):
            cand = lines[look].strip()
            if not cand:
                continue
            cand_primary = cand.split("|", 1)[0].strip()
            if not cand_primary or _FORM_BOILERPLATE_RE.match(cand_primary):
                continue
            if re.match(r"^(?:■\s*[^\[]+?\s+)?\[(?:별표|별지)", cand_primary):
                break
            m_bk = re.fullmatch(r"【([^】]+)】", cand_primary)
            if m_bk:
                name_part = m_bk.group(1).strip()
                break
            if cand_primary.startswith("【"):
                break
            name_part = cand_primary[:100]
            break

    pieces = [label_prefix]
    if name_part:
        pieces.append(name_part)
    if rev_suffix:
        pieces.append(rev_suffix)
    return " ".join(pieces).strip()


def _split_statutory_articles(
    text: str,
    line_pages: list[int] | None = None,
    official_titles: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Split statutory notice/directive/rule text into 제N조 articles (incl. 삭제) + 부칙 + 별표 + 별지서식."""
    lines = text.splitlines()
    sections: list[dict[str, Any]] = []
    cur_id = "전문"
    cur_title = "서지 및 개요"
    cur_lines: list[str] = []
    cur_pages: list[int] = []
    in_addenda = False
    in_annex = False
    annex_seq = 0

    def _flush() -> None:
        if not cur_lines:
            return
        body = _clean_ws("\n".join(cur_lines))
        if not body:
            return
        p_uniq = sorted(set(cur_pages)) if cur_pages else [1]
        sections.append(
            {
                "article_no": cur_id,
                "title": cur_title,
                "pdf_pages": p_uniq,
                "text": body,
            }
        )

    for idx_l, ln in enumerate(lines):
        pno = line_pages[idx_l] if (line_pages and idx_l < len(line_pages)) else 1
        s = ln.strip()
        if not s:
            if cur_lines:
                cur_lines.append("")
            continue
        m_ann = re.match(r"^(?:(■\s*[^\[]+?)\s+)?\[별표(?:\s*(\d+[^\]]*))?\s*\]\s*(.*)$", s)
        if m_ann:
            # Skip indented cross-references neutralized inside an annex/form body
            if not (ln.startswith("  ") and in_annex and not m_ann.group(1)):
                _flush()
                in_annex = True
                in_addenda = False
                has_pref = bool(m_ann.group(1))
                ann_num = (m_ann.group(2) or "").strip()
                if ann_num:
                    cur_id = f"별표{re.sub(r'\s+', '', ann_num)}"
                    label_pref = f"별표 {ann_num}"
                else:
                    annex_seq += 1
                    cur_id = "별표" if annex_seq == 1 else f"별표_{annex_seq}"
                    label_pref = "별표"
                cur_title = _extract_statutory_annex_title(
                    label_pref,
                    m_ann.group(3),
                    lines,
                    idx_l,
                    has_pref,
                    cur_id,
                    official_name=(official_titles or {}).get(cur_id),
                )
                cur_lines = [s]
                cur_pages = [pno]
                continue
        m_form = re.match(r"^(?:(■\s*[^\[]+?)\s+)?\[별지\s*제\s*(\d+[^\]]*)\]\s*(.*)$", s)
        if m_form:
            if not (ln.startswith("  ") and in_annex and not m_form.group(1)):
                _flush()
                in_annex = True
                in_addenda = False
                has_pref = bool(m_form.group(1))
                form_num_raw = m_form.group(2).strip()
                form_num_compact = re.sub(r"\s+", "", form_num_raw)
                cur_id = f"별지제{form_num_compact}"
                label_pref = f"별지 제{form_num_raw}"
                cur_title = _extract_statutory_annex_title(
                    label_pref,
                    m_form.group(3),
                    lines,
                    idx_l,
                    has_pref,
                    cur_id,
                    official_name=(official_titles or {}).get(cur_id),
                )
                cur_lines = [s]
                cur_pages = [pno]
                continue
        if re.match(r"^부\s*칙\b", s) and not in_annex:
            if not in_addenda:
                _flush()
                in_addenda = True
                cur_id = "부칙"
                cur_title = s[:60]
                cur_lines = [s]
                cur_pages = [pno]
            else:
                cur_lines.append(s)
                cur_pages.append(pno)
            continue
        if not in_addenda and not in_annex:
            ma = re.match(r"^(제\s*\d+\s*조(?:의\s*\d+)?)\s*(?:\(([^)]+)\)|\s+(삭제\b[^\n]*))", s)
            if ma:
                _flush()
                cur_id = re.sub(r"\s+", "", ma.group(1))
                cur_title = (ma.group(2) or ma.group(3) or "").strip()
                cur_lines = [s]
                cur_pages = [pno]
                continue
        cur_lines.append(s)
        cur_pages.append(pno)
    _flush()

    if len(sections) <= 1:
        p_all = sorted(set(line_pages)) if line_pages else [1]
        return [{"article_no": "FULL", "section_id": "FULL", "title": "전문", "pdf_pages": p_all, "text": _clean_ws(text)}]

    seen: dict[str, int] = {}
    for sec in sections:
        base = sec["article_no"]
        if base in seen:
            seen[base] += 1
            sec["section_id"] = f"{base}_{seen[base]}"
        else:
            seen[base] = 1
            sec["section_id"] = base
    return sections


def parse_text_document(
    full_text: str,
    doc_out_dir: Path,
    spec: dict[str, Any],
    extraction_method: str,
    official_titles: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Parse HWPX / HWP / DOCX statutory or general document into sections + chunks."""
    doc_id = spec["doc_id"]
    domain = spec["domain"]
    sec_dir = doc_out_dir / "sections"
    sec_dir.mkdir(parents=True, exist_ok=True)

    is_stat = "statutory" in spec.get("parser_hint", "")
    raw_secs = _split_statutory_articles(full_text, official_titles=official_titles) if is_stat else []
    if not raw_secs or len(raw_secs) == 1:
        # Chunk large general text cleanly every ~8000 chars at paragraph boundaries
        paras = [p for p in full_text.split("\n") if p.strip()]
        raw_secs = []
        buf: list[str] = []
        buf_len = 0
        idx_c = 1
        for p in paras:
            buf.append(p)
            buf_len += len(p)
            if buf_len >= 7000:
                raw_secs.append({"section_id": f"SEC_{idx_c:02d}", "article_no": f"SEC_{idx_c:02d}", "title": buf[0][:60], "text": "\n".join(buf)})
                buf, buf_len = [], 0
                idx_c += 1
        if buf:
            raw_secs.append({"section_id": f"SEC_{idx_c:02d}", "article_no": f"SEC_{idx_c:02d}", "title": buf[0][:60], "text": "\n".join(buf)})

    toc_entries: list[dict[str, Any]] = []
    chunks: list[dict[str, Any]] = []
    ocr_tag = " [WinOCR]" if "windows_korean_ocr" in extraction_method else ""
    for s in raw_secs:
        sid = s.get("section_id") or s["article_no"]
        title = f"{s['article_no']}({s['title']})" if s["article_no"].startswith("제") else s["title"]
        cit = f"{spec['title']}({spec['edition']}) {title}{ocr_tag}"
        _write_json(
            sec_dir / f"{sid}.json",
            {
                "doc_id": doc_id,
                "section_id": sid,
                "title": title,
                "hierarchy": title,
                "pdf_page_start": 1,
                "pdf_page_end": 1,
                "citation": cit,
                "text": s["text"],
            },
        )
        toc_entries.append({"section_id": sid, "title": title, "hierarchy": title, "pdf_page_start": 1, "pdf_page_end": 1})
        chunks.append(
            {
                "doc_id": doc_id,
                "domain": domain,
                "section_id": sid,
                "title": f"{spec['title']} {title}",
                "hierarchy": title,
                "citation": cit,
                "pdf_pages": [1],
                "text": s["text"],
            }
        )

    q = assess_text_quality(full_text)
    toc_data = {
        "doc_id": doc_id,
        "domain": domain,
        "title": spec["title"],
        "edition": spec["edition"],
        "extraction_method": extraction_method,
        "text_quality": q,
        "total_pages": spec.get("pages") or 1,
        "section_count": len(toc_entries),
        "extracted_chars": len(full_text),
        "sections": toc_entries,
    }
    _write_json(doc_out_dir / "toc.json", toc_data)
    md = [f"# {spec['title']} ({spec['edition']})", ""] + [f"- `{s['section_id']}` **{s['title']}**" for s in toc_entries]
    (doc_out_dir / "toc.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    return {"toc": toc_data, "chunks": chunks}


def _is_page_broken_cmap(text: str) -> bool:
    """Detect whether a single PDF page has broken ToUnicode CMap garbage (not a tiny blank/cover or valid glyph table)."""
    s = re.sub(r"\s+", "", text)
    if len(s) < 12:
        return False
    # Check Hangul / ASCII / normal CJK+symbols vs broken CMap chars
    ko = len(re.findall(r"[\uAC00-\uD7A3]", s))
    en_num = len(re.findall(r"[A-Za-z0-9]", s))
    normal = len(
        re.findall(
            r"[\uAC00-\uD7A3\u4E00-\u9FFFA-Za-z0-9.,;:!?()\[\]{}<>\"'`~@#$%^&*_+=|\\/·ㆍ\-–—◦○●•①-⑳「」『』【】《》〈〉§%★☆※△▲□■◇◈⇒→←↑↓×÷±≤≥°℃\uf04a\uf04c]",
            s,
        )
    )
    weird_pct = (len(s) - normal) / len(s) * 100.0
    ko_pct = ko / len(s) * 100.0
    en_pct = en_num / len(s) * 100.0
    # Broken CMap shifted ASCII (e.g. 'ZZZ\x11SDWHQW\x11JR\x11NU', '3&7', control chars \x01-\x1f)
    ctrl_cnt = len(re.findall(r"[\x01-\x08\x0b\x0c\x0e-\x1f]", text))
    if weird_pct >= 30.0:
        return True
    if ctrl_cnt >= 3 and ko_pct < 20.0:
        return True
    if ko_pct < 10.0 and en_pct < 35.0 and len(s) >= 25:
        return True
    return False


def _extract_page_char_sorted(page: Any) -> str:
    """Reconstruct visual reading order at character level for glyph-batched PDFs (Microsoft: Print To PDF).

    Some HWP-printed 'Microsoft: Print To PDF' files emit Hangul glyphs before digits and punctuation
    within the same visual line, causing stream-order extraction to detach article numbers (e.g.
    '특허법 제\\n조\\n79') and split parentheses. Sorting individual character bounding boxes by visual
    line (y-center) then horizontal x0 restores exact reading order without losing characters.
    """
    rd = page.get_text("rawdict")
    chars: list[tuple[float, float, float, float, str]] = []
    for blk in rd.get("blocks", []):
        if blk.get("type") != 0:
            continue
        for ln in blk.get("lines", []):
            dx, dy = ln.get("dir", (1.0, 0.0))
            if abs(dy) > 0.5 and abs(dx) < 0.5:
                continue
            for sp in ln.get("spans", []):
                sz = float(sp.get("size", 10.0) or 10.0)
                for ch in sp.get("chars", []):
                    c = ch.get("c", "")
                    if not c:
                        continue
                    x0, y0, x1, y1 = ch["bbox"]
                    yc = (y0 + y1) * 0.5
                    chars.append((yc, x0, x1, sz, c))
    if not chars:
        return page.get_text("text")

    chars.sort(key=lambda t: (t[0], t[1]))
    lines_grp: list[list[tuple[float, float, float, float, str]]] = []
    line_y_sum: list[float] = []
    for ch in chars:
        yc, x0, x1, sz, c = ch
        tol = max(3.2, min(6.0, sz * 0.42))
        if not lines_grp or abs(yc - (line_y_sum[-1] / len(lines_grp[-1]))) > tol:
            lines_grp.append([ch])
            line_y_sum.append(yc)
        else:
            lines_grp[-1].append(ch)
            line_y_sum[-1] += yc

    out_lines: list[str] = []
    for grp in lines_grp:
        grp.sort(key=lambda t: t[1])
        buf: list[str] = []
        prev_x1: float | None = None
        for _, x0, x1, sz, c in grp:
            if prev_x1 is not None:
                gap = x0 - prev_x1
                if gap > sz * 0.28 and buf and buf[-1] != " " and c != " ":
                    buf.append(" ")
            buf.append(c)
            if prev_x1 is None or x1 > prev_x1:
                prev_x1 = x1
        s = re.sub(r"[ \t]+", " ", "".join(buf)).strip()
        if s:
            out_lines.append(s)
    return "\n".join(out_lines)


def _extract_pdf_pages_or_ocr(pdf_path: Path, spec: dict[str, Any], ocr_cache_dir: Path) -> tuple[list[dict[str, Any]], list[list[Any]], str]:
    """Extract PDF pages natively via PyMuPDF; run full or selective per-page Windows Korean OCR on broken CMap / image pages."""
    import pymupdf

    doc = pymupdf.open(str(pdf_path))
    try:
        toc = doc.get_toc()
        n = len(doc)
        producer = str((doc.metadata or {}).get("producer", "") or "")
        use_char_sort = "microsoft: print to pdf" in producer.lower()
        pages: list[dict[str, Any]] = []
        for idx in range(n):
            raw_txt = _extract_page_char_sorted(doc[idx]) if use_char_sort else doc[idx].get_text("text")
            pages.append({"pdf_page": idx + 1, "text": _clean_ws(raw_txt)})
    finally:
        doc.close()

    non_blank = [p for p in pages if len(re.sub(r"\s+", "", p["text"])) >= 12]
    broken_pages = [p["pdf_page"] for p in non_blank if _is_page_broken_cmap(p["text"])]

    # Case 1: Image-only PDF (almost no text) OR >=40% of non-blank pages have broken CMap -> full WinOCR
    if (len(non_blank) == 0 and n > 0) or (len(non_blank) > 0 and len(broken_pages) / len(non_blank) >= 0.40):
        print(
            f"  [WinOCR-FULL] {spec['doc_id']} ({n}p, non_blank={len(non_blank)}, broken={len(broken_pages)}) -> running Windows Korean OCR...",
            flush=True,
        )
        ocr_pages = ocr_pdf_with_cache(
            pdf_path=pdf_path,
            doc_id=spec["doc_id"],
            cache_dir=ocr_cache_dir,
            dpi=175,
            workers=4,
            sha256=spec.get("sha256", ""),
        )
        pages_clean = [{"pdf_page": int(p["page"]), "text": _clean_ws(p.get("text", "")), "ocr": True} for p in ocr_pages]
        return pages_clean, toc, "windows_korean_ocr"

    # Case 2: Selective per-page broken CMap recovery (e.g. design_exam 20p, patent_priority_guide 7p, pct_guide 8p)
    if broken_pages:
        print(
            f"  [WinOCR-PARTIAL] {spec['doc_id']} ({len(broken_pages)}/{n} broken pages: {broken_pages[:10]}) -> running selective WinOCR...",
            flush=True,
        )
        recovered = ocr_specific_pages_with_cache(
            pdf_path=pdf_path,
            doc_id=spec["doc_id"],
            page_numbers=broken_pages,
            cache_dir=ocr_cache_dir,
            dpi=175,
            workers=4,
            sha256=spec.get("sha256", ""),
        )
        for pno, ocr_txt in recovered.items():
            cleaned = _clean_ws(ocr_txt)
            if cleaned:
                pages[pno - 1]["text"] = cleaned
                pages[pno - 1]["ocr"] = True
        return pages, toc, "pymupdf_native_with_partial_winocr"

    return pages, toc, ("pymupdf_native_char_sorted" if use_char_sort else "pymupdf_native")


def _build_sections_from_bookmarks(pages: list[dict[str, Any]], toc: list[list[Any]]) -> list[dict[str, Any]]:
    """Build clean chapter-level sections from embedded PDF bookmarks (level 1-2)."""
    total_pages = len(pages)
    # Determine which bookmark level represents chapters (prefer level 2 if level 1 is Parts, else level 1)
    l1 = [t for t in toc if t[0] == 1]
    l2 = [t for t in toc if t[0] == 2]
    use_l2 = len(l2) >= 10

    nodes: list[dict[str, Any]] = []
    cur_l1 = ""
    for lvl, title, pno in toc:
        t_clean = re.sub(r"\s+", " ", str(title)).strip()
        p_int = max(1, min(total_pages, int(pno)))
        if lvl == 1:
            cur_l1 = t_clean
            if not use_l2:
                nodes.append({"title": t_clean, "hierarchy": t_clean, "start_page": p_int})
            else:
                # Keep standalone L1 entries that have no L2 children (e.g. 머리말, 목차, 부칙)
                nodes.append({"title": t_clean, "hierarchy": t_clean, "start_page": p_int, "_is_l1": True})
        elif lvl == 2 and use_l2:
            hier = f"{cur_l1} > {t_clean}" if cur_l1 else t_clean
            nodes.append({"title": t_clean, "hierarchy": hier, "start_page": p_int, "_is_l1": False})

    # Drop L1 container node if immediately followed by L2 child on same or next 2 pages
    filtered: list[dict[str, Any]] = []
    for i, nd in enumerate(nodes):
        if nd.get("_is_l1") and i + 1 < len(nodes) and not nodes[i + 1].get("_is_l1"):
            if nodes[i + 1]["start_page"] - nd["start_page"] <= 3:
                continue
        filtered.append(nd)

    # Deduplicate same start_page keeping the more specific node
    dedup: list[dict[str, Any]] = []
    for nd in filtered:
        if dedup and nd["start_page"] == dedup[-1]["start_page"]:
            if not nd.get("_is_l1"):
                dedup[-1] = nd
        elif not dedup or nd["start_page"] > dedup[-1]["start_page"]:
            dedup.append(nd)

    if not dedup:
        return []

    out: list[dict[str, Any]] = []
    # Include front matter (cover, revision history, 범례) before first bookmark
    if dedup[0]["start_page"] > 1:
        fm_pages = [pages[p - 1] for p in range(1, dedup[0]["start_page"]) if pages[p - 1]["text"]]
        if fm_pages:
            out.append(
                {
                    "section_id": "S000",
                    "title": "서두·개정연혁 및 범례",
                    "hierarchy": "서두·개정연혁 및 범례",
                    "pdf_page_start": fm_pages[0]["pdf_page"],
                    "pdf_page_end": fm_pages[-1]["pdf_page"],
                    "pages": fm_pages,
                }
            )
    for i, nd in enumerate(dedup):
        sp = nd["start_page"]
        ep = dedup[i + 1]["start_page"] - 1 if i + 1 < len(dedup) else total_pages
        if ep < sp:
            ep = sp
        sec_pages = [pages[p - 1] for p in range(sp, ep + 1) if pages[p - 1]["text"]]
        if not sec_pages:
            continue
        out.append(
            {
                "section_id": f"S{len(out) + 1:03d}",
                "title": nd["title"],
                "hierarchy": nd["hierarchy"],
                "pdf_page_start": sp,
                "pdf_page_end": ep,
                "pages": sec_pages,
            }
        )
    return out


def _build_sections_design_exam(pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Dedicated accurate Part/Chapter section builder for 디자인 심사기준 using running headers & Part dividers."""
    part_hdr_re = re.compile(r"^(제\s*\d+\s*부\s+[^\n]{2,45})$")
    chap_hdr_re = re.compile(r"^(제\s*\d+\s*장\s+[^\n]{2,45})$")
    sentence_end_re = re.compile(r"(?:한다\.|이다\.|된다\.|않는다\.|경우\.|있다\.|없다\.|본다\.)$")

    raw_part_by_page: dict[int, str] = {}
    raw_chap_by_page: dict[int, str] = {}

    for p in pages:
        pno = p["pdf_page"]
        if pno < 25:
            continue
        lines = [ln.strip() for ln in p["text"].splitlines() if ln.strip()]
        if not lines:
            continue
        # Even page running header: top 4 lines contain '제N부 ...' + '디자인심사기준'
        top25 = lines[:25]
        for ln in top25[:4]:
            if part_hdr_re.match(ln) and not sentence_end_re.search(ln):
                if any("디자인심사기준" in x or "디자인 심사기준" in x for x in top25[:6]):
                    raw_part_by_page[pno] = re.sub(r"\s+", " ", ln).strip()
                    break
            elif re.sub(r"\s+", "", ln) == "부칙" and any("디자인심사기준" in x or "디자인 심사기준" in x for x in top25[:6]):
                raw_part_by_page[pno] = "부칙"
                raw_chap_by_page[pno] = "부칙"
                break
        # Odd page running header (after vertical 1-char-per-line Part title, up to 25 lines!):
        # line immediately before 'www.moip.go.kr' is '제N장 ...' or '부 칙'
        for li, ln in enumerate(top25):
            if "www.moip.go.kr" in ln and li > 0:
                prev_ln = top25[li - 1]
                if chap_hdr_re.match(prev_ln) and not sentence_end_re.search(prev_ln):
                    raw_chap_by_page[pno] = re.sub(r"\s+", " ", prev_ln).strip()
                    break
                if re.sub(r"\s+", "", prev_ln) == "부칙":
                    raw_part_by_page[pno] = "부칙"
                    raw_chap_by_page[pno] = "부칙"
                    break

    # Look ahead for OCR'd Part divider pages (e.g. p.25, 85, 199, 215, 247, 385, 465) so they get the upcoming Part & '부 간지'
    divider_pages: set[int] = set()
    for p in pages:
        pno = p["pdf_page"]
        if pno >= 25 and p.get("ocr") and "Ministry" in p["text"]:
            divider_pages.add(pno)
            # Find the next known Part within pno+1..pno+6
            for nxt in range(pno + 1, min(len(pages) + 1, pno + 7)):
                if nxt in raw_part_by_page:
                    raw_part_by_page[pno] = raw_part_by_page[nxt]
                    break

    # Propagate Part & Chapter cleanly without leaking previous Part's last chapter into the next Part!
    page_labels: list[tuple[int, str, str]] = []
    cur_part = raw_part_by_page.get(25) or raw_part_by_page.get(28) or "제1부 총칙"
    cur_chap = raw_chap_by_page.get(27) or "제1장 목적"

    for pno in range(25, len(pages) + 1):
        new_part = None
        if pno in raw_part_by_page:
            new_part = raw_part_by_page[pno]
        elif (pno + 1) in raw_part_by_page and pno in raw_chap_by_page and raw_chap_by_page[pno].startswith("제1장"):
            new_part = raw_part_by_page[pno + 1]

        if new_part and new_part != cur_part:
            cur_part = new_part
            # Reset cur_chap immediately on Part transition!
            if pno in raw_chap_by_page:
                cur_chap = raw_chap_by_page[pno]
            elif cur_part == "부칙":
                cur_chap = "부칙"
            else:
                # Look ahead up to 4 pages for the first chapter of this new Part
                next_ch = None
                for nxt in range(pno + 1, min(len(pages) + 1, pno + 5)):
                    if nxt in raw_chap_by_page:
                        next_ch = raw_chap_by_page[nxt]
                        break
                cur_chap = next_ch or "개요"
        elif pno in raw_chap_by_page:
            cur_chap = raw_chap_by_page[pno]

        page_labels.append((pno, cur_part, cur_chap))

    sections: list[dict[str, Any]] = []
    fm = [pages[i] for i in range(0, min(24, len(pages))) if pages[i]["text"]]
    if fm:
        sections.append(
            {
                "section_id": "S001",
                "title": "서두·개정연혁 및 목차",
                "hierarchy": "서두·개정연혁 및 목차",
                "pdf_page_start": fm[0]["pdf_page"],
                "pdf_page_end": fm[-1]["pdf_page"],
                "pages": fm,
            }
        )

    groups: list[tuple[str, str, list[dict[str, Any]]]] = []
    for pno, pt, ch in page_labels:
        pg = pages[pno - 1]
        if not pg["text"]:
            continue
        if groups and groups[-1][0] == pt and groups[-1][1] == ch:
            groups[-1][2].append(pg)
        else:
            groups.append((pt, ch, [pg]))

    for pt, ch, gpages in groups:
        hier = pt if pt == ch else f"{pt} > {ch}"
        if len(gpages) > 35:
            for sub_i in range(0, len(gpages), 25):
                sub = gpages[sub_i : sub_i + 25]
                pi = sub_i // 25 + 1
                sections.append(
                    {
                        "section_id": f"S{len(sections) + 1:03d}",
                        "title": f"{ch} ({pi})",
                        "hierarchy": f"{hier} ({pi})",
                        "pdf_page_start": sub[0]["pdf_page"],
                        "pdf_page_end": sub[-1]["pdf_page"],
                        "pages": sub,
                    }
                )
        else:
            sections.append(
                {
                    "section_id": f"S{len(sections) + 1:03d}",
                    "title": ch,
                    "hierarchy": hier,
                    "pdf_page_start": gpages[0]["pdf_page"],
                    "pdf_page_end": gpages[-1]["pdf_page"],
                    "pages": gpages,
                }
            )
    return sections


def _build_sections_patent_tech_guide(pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Dedicated Part/Chapter parser for 기술분야별 심사실무가이드 PDFs without embedded bookmarks.

    Detects Part divider pages (`제N부` + field name), `{part_no}{chap_no}01` chapter starts
    (`2. 기재요건`, `3. 특허요건`, ..., `[부록]`), and `기타(구 기술분야별 심사기준)` chapters.
    """
    part_div_re = re.compile(r"^제\s*(\d+)\s*부$")
    chap_title_re = re.compile(r"^([2-9])\.\s+(\S.*)$")
    etc_chap_re = re.compile(r"^제\s*\d+\s*장\s*\S.*")

    first_part_idx: int | None = None
    part_starts: dict[int, tuple[int, str]] = {}
    etc_start_pno: int | None = None

    for idx, pg in enumerate(pages):
        pno = pg["pdf_page"]
        lines = [ln.strip() for ln in pg["text"].splitlines() if ln.strip()]
        if not lines:
            continue
        m_p = part_div_re.match(lines[0])
        if m_p and len(lines) <= 4:
            pnum = int(m_p.group(1))
            pname = re.sub(r"\s+", " ", " ".join(lines[1:])).strip()
            part_starts[pno] = (pnum, f"제{pnum}부 {pname}" if pname else f"제{pnum}부")
            if first_part_idx is None:
                first_part_idx = idx
            continue
        if etc_start_pno is None and lines[0].startswith("기타(") and any("목" in ln and "차" in ln for ln in lines[:4]):
            etc_start_pno = pno

    if len(part_starts) < 5 or first_part_idx is None:
        return _build_sections_from_headings_or_chunks(pages)

    sections: list[dict[str, Any]] = []
    fm = [pages[i] for i in range(0, first_part_idx) if pages[i]["text"]]
    if fm:
        sections.append(
            {
                "section_id": "S001",
                "title": "서두 및 목차",
                "hierarchy": "서두 및 목차",
                "pdf_page_start": fm[0]["pdf_page"],
                "pdf_page_end": fm[-1]["pdf_page"],
                "pages": fm,
            }
        )

    groups: list[tuple[str, str, list[dict[str, Any]]]] = []
    cur_part_no = 0
    cur_part = ""
    cur_chap = ""
    in_etc = False

    for idx in range(first_part_idx, len(pages)):
        pg = pages[idx]
        pno = pg["pdf_page"]
        lines = [ln.strip() for ln in pg["text"].splitlines() if ln.strip()]

        if pno in part_starts:
            cur_part_no, cur_part = part_starts[pno]
            cur_chap = "1. 개요"
            in_etc = False
        elif etc_start_pno is not None and pno == etc_start_pno:
            cur_part_no = 0
            cur_part = "기타(구 기술분야별 심사기준)"
            cur_chap = "목차"
            in_etc = True
        elif in_etc and lines:
            for ln in lines[:4]:
                if etc_chap_re.match(ln) and "삭제됨" not in ln and "·" not in ln and len(ln) <= 55:
                    cur_chap = re.sub(r"\s+", " ", ln).strip()
                    break
        elif cur_part_no > 0 and lines:
            code = next((ln for ln in lines[:4] if re.fullmatch(r"\d{4,5}", ln)), "")
            prefix = str(cur_part_no)
            if code.startswith(prefix) and len(code) == len(prefix) + 3 and code.endswith("01"):
                chap_digit = code[len(prefix)]
                if chap_digit in "23456789":
                    for ln in lines[:8]:
                        if len(ln) > 50 or "·" in ln or "..." in ln:
                            continue
                        m_c = chap_title_re.match(ln)
                        if m_c and m_c.group(1) == chap_digit:
                            cur_chap = re.sub(r"\s+", " ", ln).strip()
                            break
                        if ln == "[부록]":
                            cur_chap = "[부록]"
                            break

        if not pg["text"]:
            continue
        if groups and groups[-1][0] == cur_part and groups[-1][1] == cur_chap:
            groups[-1][2].append(pg)
        else:
            groups.append((cur_part, cur_chap, [pg]))

    for pt, ch, gpages in groups:
        hier = pt if not ch or pt == ch else f"{pt} > {ch}"
        if len(gpages) > 45:
            for sub_i in range(0, len(gpages), 30):
                sub = gpages[sub_i : sub_i + 30]
                pi = sub_i // 30 + 1
                sections.append(
                    {
                        "section_id": f"S{len(sections) + 1:03d}",
                        "title": f"{ch} ({pi})",
                        "hierarchy": f"{hier} ({pi})",
                        "pdf_page_start": sub[0]["pdf_page"],
                        "pdf_page_end": sub[-1]["pdf_page"],
                        "pages": sub,
                    }
                )
        else:
            sections.append(
                {
                    "section_id": f"S{len(sections) + 1:03d}",
                    "title": ch,
                    "hierarchy": hier,
                    "pdf_page_start": gpages[0]["pdf_page"],
                    "pdf_page_end": gpages[-1]["pdf_page"],
                    "pages": gpages,
                }
            )
    return sections


def _build_sections_from_headings_or_chunks(pages: list[dict[str, Any]], chunk_pages: int = 12) -> list[dict[str, Any]]:
    """Detect major part/chapter headings on PDF pages, or fall back to clean fixed page windows."""
    non_empty = [p for p in pages if p["text"]]
    if not non_empty:
        return []
    if len(pages) <= 15:
        return [
            {
                "section_id": "S001",
                "title": "전문",
                "hierarchy": "전문",
                "pdf_page_start": non_empty[0]["pdf_page"],
                "pdf_page_end": non_empty[-1]["pdf_page"],
                "pages": non_empty,
            }
        ]

    starts: list[tuple[int, str, str]] = []
    cur_part = ""
    # Strict word boundary after Part/PART so 'Parties'/'Partial' never match!
    heading_part_re = re.compile(
        r"^(?:제\s*\d+(?:-\d+)?\s*[부편](?:\s|$)|Part\s+[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩIVX\d]+(?:\s|$|\.)|PART\s+[IVX\d]+(?:\s|$|\.))(.*)$"
    )
    heading_chap_re = re.compile(r"^(?:제\s*\d+(?:-\d+)?\s*장(?:\s|$)|CHAPTER\s+\d+|Chapter\s+\d+|[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]\.\s+\S)(.*)$")
    sentence_end_re = re.compile(r"(?:한다\.|이다\.|된다\.|않는다\.|경우\.|있다\.|없다\.|본다\.|바란다\.)$")

    for p in pages:
        pno = p["pdf_page"]
        top_lines = [ln.strip() for ln in p["text"].splitlines() if ln.strip()][:6]
        if not top_lines:
            continue
        if sum(1 for ln in top_lines if "····" in ln or "...." in ln) >= 2:
            continue
        found_chap = None
        for ln in top_lines:
            if len(ln) > 70 or sentence_end_re.search(ln):
                continue
            if heading_part_re.match(ln):
                cur_part = re.sub(r"\s+", " ", ln)
            elif heading_chap_re.match(ln):
                cand = re.sub(r"\s+", " ", ln)
                if not starts or starts[-1][1] != cand:
                    found_chap = cand
                    break
        if found_chap:
            hier = f"{cur_part} > {found_chap}" if cur_part and cur_part not in found_chap else found_chap
            starts.append((pno, found_chap, hier))

    # Accept heading split if it produced a reasonable number of sections (between 4 and len(pages)//2)
    if 4 <= len(starts) <= max(4, len(pages) // 2):
        sections: list[dict[str, Any]] = []
        # Include front matter before first chapter if non-empty
        if starts[0][0] > 1:
            fm = [pages[i] for i in range(0, starts[0][0] - 1) if pages[i]["text"]]
            if fm:
                sections.append(
                    {
                        "section_id": "S001",
                        "title": "서두 및 목차",
                        "hierarchy": "서두 및 목차",
                        "pdf_page_start": fm[0]["pdf_page"],
                        "pdf_page_end": fm[-1]["pdf_page"],
                        "pages": fm,
                    }
                )
        for idx_s, (sp, title, hier) in enumerate(starts):
            ep = starts[idx_s + 1][0] - 1 if idx_s + 1 < len(starts) else len(pages)
            sp_pages = [pages[i] for i in range(sp - 1, ep) if pages[i]["text"]]
            if not sp_pages:
                continue
            # Split very large single chapters (>30 pages) into sub-parts so get_section stays crisp
            if len(sp_pages) > 30:
                for sub_i in range(0, len(sp_pages), 20):
                    sub = sp_pages[sub_i : sub_i + 20]
                    part_idx = sub_i // 20 + 1
                    sections.append(
                        {
                            "section_id": f"S{len(sections) + 1:03d}",
                            "title": f"{title} ({part_idx})",
                            "hierarchy": f"{hier} ({part_idx})",
                            "pdf_page_start": sub[0]["pdf_page"],
                            "pdf_page_end": sub[-1]["pdf_page"],
                            "pages": sub,
                        }
                    )
            else:
                sections.append(
                    {
                        "section_id": f"S{len(sections) + 1:03d}",
                        "title": title,
                        "hierarchy": hier,
                        "pdf_page_start": sp_pages[0]["pdf_page"],
                        "pdf_page_end": sp_pages[-1]["pdf_page"],
                        "pages": sp_pages,
                    }
                )
        return sections

    # Fallback: clean sequential page windows (never loses a single page!)
    sections = []
    for i in range(0, len(pages), chunk_pages):
        win = [p for p in pages[i : i + chunk_pages] if p["text"]]
        if not win:
            continue
        ps, pe = win[0]["pdf_page"], win[-1]["pdf_page"]
        first_line = win[0]["text"].splitlines()[0][:55]
        sections.append(
            {
                "section_id": f"P{ps:04d}_{pe:04d}",
                "title": f"p.{ps}~{pe}: {first_line}",
                "hierarchy": f"p.{ps}~{pe}",
                "pdf_page_start": ps,
                "pdf_page_end": pe,
                "pages": win,
            }
        )
    return sections


def _extract_spread_pdf_pages(pdf_path: Path) -> tuple[list[dict[str, Any]], int]:
    """Extract 2-up spread PDFs in strict left-half then right-half reading order.

    Returns (units, total_pdf_pages) where each unit preserves the real 1-based PDF sheet
    number (`pdf_page`) plus `spread_side` ('L', 'R', or '' for single-page sheets).
    """
    import pymupdf

    units: list[dict[str, Any]] = []
    with pymupdf.open(str(pdf_path)) as doc:
        total_pdf_pages = len(doc)
        for idx in range(total_pdf_pages):
            page = doc[idx]
            w, h = page.rect.width, page.rect.height
            if w > h * 1.15:
                left_txt = _clean_ws(page.get_text("text", clip=pymupdf.Rect(0, 0, w / 2, h)))
                right_txt = _clean_ws(page.get_text("text", clip=pymupdf.Rect(w / 2, 0, w, h)))
                units.append({"pdf_page": idx + 1, "spread_side": "L", "text": left_txt})
                units.append({"pdf_page": idx + 1, "spread_side": "R", "text": right_txt})
            else:
                txt = _clean_ws(page.get_text("text"))
                units.append({"pdf_page": idx + 1, "spread_side": "", "text": txt})
    return units, total_pdf_pages


def _build_sections_copyright_ai_cases(units: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Dedicated PART + Q.01~Q.NN section builder for MCST/KCC 생성형 AI 저작권 상담사례집 (2-up spread PDF)."""
    non_empty = [u for u in units if u.get("text")]
    if not non_empty:
        return []

    def _detect_part_divider(lines: list[str]) -> tuple[int, str] | None:
        if not lines or len(lines) > 6:
            return None
        if not any(ln == "PART" or re.match(r"^PART\s*0?\d+$", ln) for ln in lines):
            return None
        pnum: int | None = None
        title_parts: list[str] = []
        for ln in lines:
            if ln in ("PART", "생성형 AI 저작권 상담사례집"):
                continue
            m_p = re.match(r"^PART\s*0?(\d+)$", ln)
            if m_p:
                pnum = int(m_p.group(1))
                continue
            if re.fullmatch(r"0?[1-9]", ln):
                pnum = int(ln)
                continue
            m_trail = re.match(r"^(.*?)0([1-9])$", ln)
            if m_trail and pnum is None:
                if m_trail.group(1).strip():
                    title_parts.append(m_trail.group(1).strip())
                pnum = int(m_trail.group(2))
                continue
            title_parts.append(ln)
        if pnum is None:
            return None
        ptitle = re.sub(r"\s+", " ", " ".join(title_parts)).strip()
        label = f"PART {pnum:02d} {ptitle}" if ptitle else f"PART {pnum:02d}"
        return pnum, label

    def _detect_q_start(lines: list[str]) -> tuple[int, str] | None:
        if not lines:
            return None
        if lines[0] == "Q" and len(lines) >= 3 and re.fullmatch(r"\d{2}", lines[1]):
            qnum = int(lines[1])
            qtitle = lines[2]
            if not qtitle.endswith("?") and len(lines) >= 4 and lines[3].endswith("?") and len(lines[3]) <= 40:
                qtitle = f"{qtitle} {lines[3]}"
            return qnum, re.sub(r"\s+", " ", qtitle).strip()
        m_one = re.match(r"^Q\.?\s*(\d{2})\s+(\S.*)$", lines[0])
        if m_one:
            qnum = int(m_one.group(1))
            qtitle = m_one.group(2).strip()
            if not qtitle.endswith("?") and len(lines) >= 2 and lines[1].endswith("?") and len(lines[1]) <= 40:
                qtitle = f"{qtitle} {lines[1]}"
            return qnum, re.sub(r"\s+", " ", qtitle).strip()
        return None

    sections: list[dict[str, Any]] = []
    cur_sec: dict[str, Any] | None = None
    cur_part_label = ""
    in_cases_part = False

    def _flush() -> None:
        nonlocal cur_sec
        if cur_sec is not None and cur_sec["pages"]:
            ps = cur_sec["pages"][0]["pdf_page"]
            pe = cur_sec["pages"][-1]["pdf_page"]
            cur_sec["pdf_page_start"] = ps
            cur_sec["pdf_page_end"] = pe
            sections.append(cur_sec)
        cur_sec = None

    for u in units:
        txt = u.get("text", "")
        if not txt:
            continue
        lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
        if not lines:
            continue
        # Skip blank divider-back left pages that contain only the book running title
        if len(lines) == 1 and lines[0] == "생성형 AI 저작권 상담사례집":
            continue

        part_hit = _detect_part_divider(lines)
        if part_hit is not None:
            _flush()
            pnum, plabel = part_hit
            cur_part_label = plabel
            in_cases_part = "상담사례" in plabel or pnum == 5
            if in_cases_part:
                # Wait for Q.01..Q.NN right after the PART 05 divider page
                continue
            cur_sec = {
                "section_id": f"PART{pnum:02d}",
                "title": plabel,
                "hierarchy": plabel,
                "pages": [u],
            }
            continue

        if in_cases_part:
            q_hit = _detect_q_start(lines)
            if q_hit is not None:
                _flush()
                qnum, qtitle = q_hit
                full_q = f"Q.{qnum:02d} {qtitle}"
                hier = f"{cur_part_label} > {full_q}" if cur_part_label else full_q
                cur_sec = {
                    "section_id": f"Q{qnum:02d}",
                    "title": full_q,
                    "hierarchy": hier,
                    "pages": [u],
                }
                continue

        if cur_sec is None:
            cur_sec = {
                "section_id": "S001",
                "title": "표지 및 목차",
                "hierarchy": "표지 및 목차",
                "pages": [u],
            }
        else:
            cur_sec["pages"].append(u)

    _flush()
    if len(sections) < 4:
        return _build_sections_from_headings_or_chunks(units)
    return sections


def _build_sections_copyright_guide(pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Dedicated chapter/part/appendix section builder for MCST/KCC generative AI copyright guides.

    Handles the 3 official KCC InDesign templates:
      1) Roman-numeral Part dividers (`Ⅰ`~`Ⅳ`) + `부록1`..`부록N` (공정이용 안내서)
      2) Numeric chapter dividers (`1`~`8`) + `부록` (저작권 등록 안내서, 분쟁 예방 안내서)
      3) `제1장`~`제6장` + `Q&A` + `부록1`..`부록6` dividers with vertical margin tabs (생성형 AI 저작권 안내서)
    """
    non_empty = [p for p in pages if p.get("text")]
    if not non_empty:
        return []

    tab_tokens = frozenset({"제1장", "제2장", "제3장", "제4장", "제5장", "제6장", "Q&A", "부 록", "부록"})
    roman_set = frozenset({"Ⅰ", "Ⅱ", "Ⅲ", "Ⅳ", "Ⅴ", "Ⅵ"})

    def _strip_margin_tabs(lines: list[str]) -> list[str]:
        # Remove leading/trailing vertical right-margin index tab stacks (>=4 tab lines)
        out = list(lines)
        # Check for runs of >=4 consecutive tab tokens and remove them
        i = 0
        cleaned: list[str] = []
        while i < len(out):
            if out[i] in tab_tokens:
                j = i
                while j < len(out) and out[j] in tab_tokens:
                    j += 1
                if j - i >= 4:
                    i = j
                    continue
            cleaned.append(out[i])
            i += 1
        return cleaned

    starts: list[tuple[int, str, str]] = []  # (pdf_page, title, hierarchy)
    in_appendix = False
    seen_appendix_nums: set[str] = set()

    for p in pages:
        pno = p["pdf_page"]
        if pno < 6:
            continue
        raw_lines = [ln.strip() for ln in p["text"].splitlines() if ln.strip()]
        if not raw_lines:
            continue

        # Style 1 & 2 standalone "부록" divider page
        if raw_lines == ["부록"] or raw_lines == ["부 록"] or (
            len(raw_lines) == 2 and re.fullmatch(r"\d+", raw_lines[0]) and raw_lines[1] in ("부록", "부 록")
        ):
            in_appendix = True
            starts.append((pno, "부록", "부록"))
            continue

        # Style 1: Roman numeral divider page (e.g. "생성형 인공지능\nⅠ")
        if len(raw_lines) <= 6 and raw_lines[-1] in roman_set:
            roman = raw_lines[-1]
            title_txt = re.sub(r"\s+", " ", " ".join(raw_lines[:-1])).strip()
            full_t = f"{roman}. {title_txt}" if title_txt else roman
            starts.append((pno, full_t, full_t))
            continue

        # Style 1: Inline appendix start (`부록1`..`부록9` in top 5 or bottom 6 lines)
        if in_appendix:
            app_hit: tuple[str, str] | None = None
            for idx_l, ln in enumerate(raw_lines):
                m_ap = re.fullmatch(r"부록\s*(\d+)", ln)
                if m_ap and (idx_l < 6 or idx_l >= len(raw_lines) - 6):
                    anum = m_ap.group(1)
                    if anum in seen_appendix_nums:
                        break
                    # Collect title line(s) right before `부록N`
                    t_cands: list[str] = []
                    for back in range(idx_l - 1, max(-1, idx_l - 4), -1):
                        cand = raw_lines[back]
                        if (
                            re.fullmatch(r"\d+", cand)
                            or cand in tab_tokens
                            or cand.startswith(("•", "-", "※", "◎"))
                        ):
                            break
                        if len(cand) > 40 or cand.endswith(("함", "음", "임", "됨", "다.", "요.", "함.", "음.", "임.", "됨.")):
                            break
                        t_cands.append(cand)
                    t_cands.reverse()
                    atitle = re.sub(r"\s+", " ", " ".join(t_cands)).strip()
                    seen_appendix_nums.add(anum)
                    app_hit = (anum, f"부록{anum} {atitle}" if atitle else f"부록{anum}")
                    break
            if app_hit is not None:
                # Replace preceding bare "부록" divider entry if it was within 2 pages
                if starts and starts[-1][1] == "부록" and pno - starts[-1][0] <= 2:
                    starts[-1] = (starts[-1][0], app_hit[1], app_hit[1])
                else:
                    starts.append((pno, app_hit[1], app_hit[1]))
                continue

        # Style 2: Numeric chapter divider page (e.g. "주요\n용어\n정의\n1")
        if len(raw_lines) <= 5 and re.fullmatch(r"[1-9]", raw_lines[-1]) and len(raw_lines) >= 2:
            cnum = raw_lines[-1]
            body_l = raw_lines[:-1]
            if not any(re.fullmatch(r"\d+", x) for x in body_l) and all(len(x) <= 28 for x in body_l):
                ctitle = re.sub(r"\s+", " ", " ".join(body_l)).strip()
                if ctitle and "안내서" not in ctitle:
                    full_t = f"{cnum}. {ctitle}"
                    starts.append((pno, full_t, full_t))
                    continue

        # Style 3: Vertical-tabbed divider page (`제1장`..`제6장`, `Q&A`, `부록1`..`부록6`)
        if len(raw_lines) <= 12 and raw_lines[-1] == "Q&A" and raw_lines.count("Q&A") >= 2:
            if not starts or starts[-1][1] != "Q&A":
                starts.append((pno, "Q&A", "Q&A"))
            continue
        stripped = _strip_margin_tabs(raw_lines)
        # Drop leading page number if present
        if stripped and re.fullmatch(r"\d{1,3}", stripped[0]):
            stripped = stripped[1:]
        if 1 <= len(stripped) <= 6:
            last = stripped[-1]
            if re.fullmatch(r"제\d+장", last) and len(stripped) >= 2:
                ctitle = re.sub(r"\s+", " ", " ".join(stripped[:-1])).strip()
                full_t = f"{last} {ctitle}"
                if not starts or starts[-1][1] != full_t:
                    starts.append((pno, full_t, full_t))
                continue
            if last == "Q&A" and len(stripped) == 1:
                if not starts or starts[-1][1] != "Q&A":
                    starts.append((pno, "Q&A", "Q&A"))
                continue
            m_ap3 = re.fullmatch(r"부록\s*(\d+)", last)
            if m_ap3 and len(stripped) >= 2:
                anum = m_ap3.group(1)
                atitle = re.sub(r"\s+", " ", " ".join(stripped[:-1])).strip()
                full_t = f"부록{anum} {atitle}"
                if starts and starts[-1][1] == "부록" and pno - starts[-1][0] <= 2:
                    starts[-1] = (starts[-1][0], full_t, full_t)
                elif not starts or starts[-1][1] != full_t:
                    starts.append((pno, full_t, full_t))
                seen_appendix_nums.add(anum)
                in_appendix = True
                continue

    if len(starts) < 3:
        return _build_sections_from_headings_or_chunks(pages)

    max_pno = max(p["pdf_page"] for p in pages)
    sections: list[dict[str, Any]] = []
    if starts[0][0] > 1:
        fm = [p for p in pages if p["pdf_page"] < starts[0][0] and p.get("text")]
        if fm:
            sections.append(
                {
                    "section_id": "S001",
                    "title": "서두 및 목차",
                    "hierarchy": "서두 및 목차",
                    "pdf_page_start": fm[0]["pdf_page"],
                    "pdf_page_end": fm[-1]["pdf_page"],
                    "pages": fm,
                }
            )

    for idx_s, (sp, title, hier) in enumerate(starts):
        ep = starts[idx_s + 1][0] - 1 if idx_s + 1 < len(starts) else max_pno
        sp_pages = [p for p in pages if sp <= p["pdf_page"] <= ep and p.get("text")]
        if not sp_pages:
            continue
        if len(sp_pages) > 30:
            for sub_i in range(0, len(sp_pages), 20):
                sub = sp_pages[sub_i : sub_i + 20]
                part_idx = sub_i // 20 + 1
                sections.append(
                    {
                        "section_id": f"S{len(sections) + 1:03d}",
                        "title": f"{title} ({part_idx})",
                        "hierarchy": f"{hier} ({part_idx})",
                        "pdf_page_start": sub[0]["pdf_page"],
                        "pdf_page_end": sub[-1]["pdf_page"],
                        "pages": sub,
                    }
                )
        else:
            sections.append(
                {
                    "section_id": f"S{len(sections) + 1:03d}",
                    "title": title,
                    "hierarchy": hier,
                    "pdf_page_start": sp_pages[0]["pdf_page"],
                    "pdf_page_end": sp_pages[-1]["pdf_page"],
                    "pages": sp_pages,
                }
            )
    return sections


def parse_generic_pdf_doc(
    pdf_path: Path,
    doc_out_dir: Path,
    spec: dict[str, Any],
    ocr_cache_dir: Path,
) -> dict[str, Any]:
    """Parse general/bookmark/statutory PDF with automatic OCR fallback for broken CMap."""
    doc_id = spec["doc_id"]
    domain = spec["domain"]
    sec_dir = doc_out_dir / "sections"
    sec_dir.mkdir(parents=True, exist_ok=True)

    hint = spec.get("parser_hint", "auto")
    if hint == "copyright_ai_cases":
        pages, total_pdf_pages = _extract_spread_pdf_pages(pdf_path)
        toc = []
        method = "pymupdf_native_spread"
    else:
        pages, toc, method = _extract_pdf_pages_or_ocr(pdf_path, spec, ocr_cache_dir)
        total_pdf_pages = len(pages)
    is_full_ocr = method == "windows_korean_ocr"

    # Statutory notice PDF (e.g., tm_priority_notice, batch_exam_notice, hague_formality_rules)
    if spec.get("parser_hint") == "statutory_pdf":
        page_tagged_lines: list[str] = []
        line_pages: list[int] = []
        for p in pages:
            for ln in p["text"].splitlines():
                if "법제처" in ln and "국가법령정보센터" in ln:
                    continue
                page_tagged_lines.append(ln)
                line_pages.append(p["pdf_page"])
        raw_joined = "\n".join(page_tagged_lines)
        art_secs = _split_statutory_articles(raw_joined, line_pages=line_pages)
        toc_entries: list[dict[str, Any]] = []
        chunks: list[dict[str, Any]] = []
        ocr_tag_full = " [WinOCR]" if is_full_ocr else ""
        for a in art_secs:
            sid = a.get("section_id") or a["article_no"]
            title = f"{a['article_no']}({a['title']})" if a["article_no"].startswith("제") else a["title"]
            apages = a.get("pdf_pages") or [1]
            ps, pe = apages[0], apages[-1]
            p_str = f"p.{ps}" if ps == pe else f"p.{ps}~{pe}"
            cit = f"{spec['title']}({spec['edition']}) {title}, PDF {p_str}{ocr_tag_full}"
            _write_json(
                sec_dir / f"{sid}.json",
                {
                    "doc_id": doc_id,
                    "section_id": sid,
                    "title": title,
                    "hierarchy": title,
                    "pdf_page_start": ps,
                    "pdf_page_end": pe,
                    "citation": cit,
                    "text": a["text"],
                },
            )
            toc_entries.append({"section_id": sid, "title": title, "hierarchy": title, "pdf_page_start": ps, "pdf_page_end": pe})
            chunks.append(
                {
                    "doc_id": doc_id,
                    "domain": domain,
                    "section_id": sid,
                    "title": f"{spec['title']} {title}",
                    "hierarchy": title,
                    "citation": cit,
                    "pdf_pages": apages,
                    "text": a["text"],
                }
            )
        full_text = _clean_ws(raw_joined)
        q = assess_text_quality(full_text)
        toc_data = {
            "doc_id": doc_id,
            "domain": domain,
            "title": spec["title"],
            "edition": spec["edition"],
            "extraction_method": method,
            "text_quality": q,
            "total_pages": len(pages),
            "section_count": len(toc_entries),
            "extracted_chars": len(full_text),
            "sections": toc_entries,
        }
        _write_json(doc_out_dir / "toc.json", toc_data)
        md = [f"# {spec['title']} ({spec['edition']})", ""] + [
            f"- `{s['section_id']}` **{s['title']}** (PDF p.{s['pdf_page_start']}~{s['pdf_page_end']})" for s in toc_entries
        ]
        (doc_out_dir / "toc.md").write_text("\n".join(md) + "\n", encoding="utf-8")
        return {"toc": toc_data, "chunks": chunks}

    # Bookmark-based, dedicated design_exam / patent_tech_guide / copyright, or heading/window-based PDF
    if hint == "copyright_ai_cases":
        sections = _build_sections_copyright_ai_cases(pages)
        used_method = f"{method}_cases"
    elif hint == "copyright_guide":
        sections = _build_sections_copyright_guide(pages)
        used_method = f"{method}_copyright_chapters"
    elif doc_id == "design_exam":
        sections = _build_sections_design_exam(pages)
        used_method = f"{method}_design_headers"
    elif len(toc) >= 10:
        sections = _build_sections_from_bookmarks(pages, toc)
        used_method = f"{method}_bookmarks"
    elif doc_id == "patent_tech_guide":
        sections = _build_sections_patent_tech_guide(pages)
        used_method = f"{method}_part_headers"
    else:
        sections = _build_sections_from_headings_or_chunks(pages)
        used_method = f"{method}_headings"

    toc_entries = []
    chunks = []
    total_chars = 0
    residual_broken = 0

    for sec in sections:
        sid = sec["section_id"]
        ps, pe = sec["pdf_page_start"], sec["pdf_page_end"]
        p_str = f"p.{ps}" if ps == pe else f"p.{ps}~{pe}"
        sec_has_ocr = is_full_ocr or any(p.get("ocr") for p in sec["pages"])
        sec_ocr_tag = " [WinOCR]" if sec_has_ocr else ""
        cit = f"{spec['title']}({spec['edition']}) {sec['hierarchy']}, PDF {p_str}{sec_ocr_tag}"

        def _page_hdr(p: dict[str, Any]) -> str:
            side = p.get("spread_side")
            if side in ("L", "R"):
                return f"[PDF p.{p['pdf_page']} ({'좌' if side == 'L' else '우'})]"
            return f"[PDF p.{p['pdf_page']}]"

        full_txt = "\n\n".join(f"{_page_hdr(p)}\n{p['text']}" for p in sec["pages"])
        total_chars += len(full_txt)
        for p in sec["pages"]:
            if _is_page_broken_cmap(p["text"]):
                residual_broken += 1

        _write_json(
            sec_dir / f"{sid}.json",
            {
                "doc_id": doc_id,
                "section_id": sid,
                "title": sec["title"],
                "hierarchy": sec["hierarchy"],
                "pdf_page_start": ps,
                "pdf_page_end": pe,
                "citation": cit,
                "pages": sec["pages"],
                "text": full_txt,
            },
        )
        toc_entries.append(
            {
                "section_id": sid,
                "title": sec["title"],
                "hierarchy": sec["hierarchy"],
                "pdf_page_start": ps,
                "pdf_page_end": pe,
                "page_count": len(sec["pages"]),
            }
        )

        if len(sec["pages"]) <= 2:
            chunks.append(
                {
                    "doc_id": doc_id,
                    "domain": domain,
                    "section_id": sid,
                    "title": f"{spec['title']} | {sec['hierarchy']}",
                    "hierarchy": sec["hierarchy"],
                    "citation": cit,
                    "pdf_pages": sorted({p["pdf_page"] for p in sec["pages"]}),
                    "text": full_txt,
                }
            )
        else:
            for p in sec["pages"]:
                if len(p["text"]) < 25:
                    continue
                p_ocr_tag = " [WinOCR]" if (is_full_ocr or p.get("ocr")) else ""
                side = p.get("spread_side")
                side_lbl = f" {'좌' if side == 'L' else '우'}" if side in ("L", "R") else ""
                chunks.append(
                    {
                        "doc_id": doc_id,
                        "domain": domain,
                        "section_id": sid,
                        "pdf_page": p["pdf_page"],
                        "title": f"{spec['title']} | {sec['hierarchy']} (p.{p['pdf_page']}{side_lbl})",
                        "hierarchy": sec["hierarchy"],
                        "citation": f"{spec['title']}({spec['edition']}) {sec['hierarchy']}, PDF p.{p['pdf_page']}{p_ocr_tag}",
                        "pdf_pages": [p["pdf_page"]],
                        "text": p["text"],
                    }
                )

    q = assess_text_quality("\n".join(p["text"][:400] for p in pages if p["text"])[:40000])
    q["residual_broken_pages"] = residual_broken
    if residual_broken > 2:
        q["clean"] = False
        q["reason"] = f"residual_broken_pages={residual_broken}"
    toc_data = {
        "doc_id": doc_id,
        "domain": domain,
        "title": spec["title"],
        "edition": spec["edition"],
        "extraction_method": used_method,
        "text_quality": q,
        "total_pages": total_pdf_pages,
        "section_count": len(toc_entries),
        "extracted_chars": total_chars,
        "sections": toc_entries,
    }
    _write_json(doc_out_dir / "toc.json", toc_data)
    md = [
        f"# {spec['title']} ({spec['edition']})",
        f"- 추출방식: `{used_method}` | 총 {total_pdf_pages}쪽 | {len(toc_entries)}개 섹션",
        "",
    ] + [f"- `{s['section_id']}` **{s['hierarchy']}** (PDF p.{s['pdf_page_start']}~{s['pdf_page_end']})" for s in toc_entries]
    (doc_out_dir / "toc.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    return {"toc": toc_data, "chunks": chunks}


# =============================================================================
# Master Build Runner
# =============================================================================


def build_all_documents(
    raw_dir: Path = DEFAULT_RAW_DIR,
    guides_dir: Path = DEFAULT_GUIDES_DIR,
    only_doc_ids: list[str] | None = None,
) -> dict[str, Any]:
    manifest_path = guides_dir / "sources_manifest.json"
    if not manifest_path.exists():
        raise FileNotFoundError(f"sources_manifest.json not found at {manifest_path}. Run downloader first.")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    docs_dir = guides_dir / "docs"
    tm_special_dir = guides_dir / "trademark_special"
    design_art_dir = guides_dir / "design_articles"
    chunks_dir = guides_dir / "search_chunks"
    ocr_cache_dir = raw_dir / "_ocr_cache"

    docs_dir.mkdir(parents=True, exist_ok=True)
    chunks_dir.mkdir(parents=True, exist_ok=True)

    target_set = {x.strip() for x in only_doc_ids if x.strip()} if only_doc_ids else None
    existing_meta_path = guides_dir / "meta.json"
    existing_summaries: dict[str, dict[str, Any]] = {}
    if target_set and existing_meta_path.exists():
        old_meta = json.loads(existing_meta_path.read_text(encoding="utf-8"))
        for d in old_meta.get("documents", []):
            existing_summaries[d["doc_id"]] = d

    chunks_by_domain: dict[str, list[dict[str, Any]]] = defaultdict(list)
    if target_set:
        # Preserve existing chunks for untouched doc_ids
        for cfile in chunks_dir.glob("*.jsonl"):
            dom = cfile.stem
            with cfile.open("r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    obj = json.loads(line)
                    if obj.get("doc_id") not in target_set:
                        chunks_by_domain[dom].append(obj)

    doc_summaries: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    quality_warnings: list[dict[str, Any]] = []

    for spec in manifest["sources"]:
        doc_id = spec["doc_id"]
        domain = spec["domain"]
        if target_set and doc_id not in target_set:
            if doc_id in existing_summaries:
                doc_summaries.append(existing_summaries[doc_id])
                continue
        cand_in_raw = raw_dir / spec.get("raw_domain_relpath", f"{domain}/{Path(spec['raw_relpath']).name}")
        src_path = cand_in_raw if cand_in_raw.exists() else (PROJECT_ROOT / spec["raw_relpath"])
        out_dir = docs_dir / doc_id
        # Clear stale sections before rebuilding this document so old section IDs cannot linger
        sec_clean_dir = out_dir / "sections"
        if sec_clean_dir.exists():
            for old_f in sec_clean_dir.glob("*.json"):
                old_f.unlink()
        out_dir.mkdir(parents=True, exist_ok=True)

        try:
            hint = spec.get("parser_hint", "auto")
            magic = spec["magic"]

            if hint == "tm_exam":
                res = parse_tm_exam_doc(src_path, out_dir, spec)
            elif hint == "tm_similar_criteria":
                res = parse_tm_similar_criteria_doc(src_path, out_dir, tm_special_dir, spec)
            elif hint == "tm_service_guide":
                res = parse_tm_service_guide_doc(src_path, out_dir, tm_special_dir, spec)
            elif hint == "design_articles":
                res = parse_design_articles_doc(src_path, out_dir, design_art_dir, spec)
            elif spec["format"] == "zip" and magic == "zip_or_hwpx":
                txt, sub_method, official_titles = extract_law_bundle_text(src_path, ocr_cache_dir=ocr_cache_dir)
                res = parse_text_document(txt, out_dir, spec, sub_method, official_titles=official_titles)
            elif spec["format"] == "hwpx":
                txt = extract_hwpx_text(src_path)
                res = parse_text_document(txt, out_dir, spec, "hwpx_xml_native")
            elif spec["format"] == "hwp" and magic == "ole_hwp":
                txt = extract_ole_hwp_text(src_path)
                res = parse_text_document(txt, out_dir, spec, "hwp5_ole_native")
            elif spec["format"] == "docx":
                txt = extract_docx_text(src_path)
                res = parse_text_document(txt, out_dir, spec, "docx_xml_native")
            elif magic == "pdf":
                res = parse_generic_pdf_doc(src_path, out_dir, spec, ocr_cache_dir)
            else:
                raise ValueError(f"Unsupported format/magic: {spec['format']}/{magic}")

            toc = res["toc"]
            doc_chunks = res["chunks"]
            chunks_by_domain[domain].extend(doc_chunks)

            tq = toc.get("text_quality")
            if tq and not tq.get("clean", True):
                quality_warnings.append({"doc_id": doc_id, "text_quality": tq})

            summary = {
                "doc_id": doc_id,
                "domain": domain,
                "title": spec["title"],
                "edition": spec["edition"],
                "format": spec["format"],
                "extraction_method": toc["extraction_method"],
                "total_pages": toc["total_pages"],
                "section_count": toc["section_count"],
                "chunk_count": len(doc_chunks),
                "extracted_chars": toc["extracted_chars"],
                "raw_relpath": spec["raw_relpath"],
                "raw_sha256": spec["sha256"],
                "source_page_url": spec["source_page_url"],
                "download_url": spec["download_url"],
            }
            if toc.get("special_counts"):
                summary["special_counts"] = toc["special_counts"]
            doc_summaries.append(summary)
            print(
                f"[BUILT] {domain:9s} | {doc_id:26s} | secs={toc['section_count']:4d} | "
                f"chunks={len(doc_chunks):4d} | chars={toc['extracted_chars']:8d} | {toc['extraction_method']}",
                flush=True,
            )
        except Exception as exc:
            failures.append({"doc_id": doc_id, "domain": domain, "error": str(exc)})
            print(f"[FAIL] {doc_id}: {exc}", flush=True)

    # Clean stale section files when rebuilding a document so old section IDs don't linger
    # Write domain-sharded JSONL search chunks with deterministic LF newlines
    chunk_files_info: dict[str, dict[str, Any]] = {}
    for domain, dchunks in sorted(chunks_by_domain.items()):
        cpath = chunks_dir / f"{domain}.jsonl"
        with cpath.open("w", encoding="utf-8", newline="\n") as f:
            for ch in dchunks:
                f.write(json.dumps(ch, ensure_ascii=False) + "\n")
        chunk_files_info[domain] = {"chunks": len(dchunks), "size_mb": 0.0}

    # Compute exact file sizes AFTER all files are closed (guarantees by_domain.*.size_mb == largest_file & disk)
    max_file_bytes = 0
    max_file_rel = ""
    total_guides_bytes = 0
    for p in guides_dir.rglob("*"):
        if p.is_file():
            sz = p.stat().st_size
            total_guides_bytes += sz
            if sz > max_file_bytes:
                max_file_bytes = sz
                max_file_rel = p.relative_to(guides_dir).as_posix()
            if p.parent == chunks_dir and p.suffix == ".jsonl" and p.stem in chunk_files_info:
                chunk_files_info[p.stem]["size_mb"] = round(sz / (1024 * 1024), 2)

    empty_docs = [d["doc_id"] for d in doc_summaries if d["extracted_chars"] < 100 or d["section_count"] == 0]
    checks = {
        "all_manifest_docs_built": len(doc_summaries) == len(manifest["sources"]),
        "zero_build_failures": len(failures) == 0,
        "zero_empty_docs": len(empty_docs) == 0,
        "zero_quality_warnings": len(quality_warnings) == 0,
        "max_file_under_20mb": max_file_bytes < 20 * 1024 * 1024,
    }

    meta = {
        "built_at_kst": datetime.now(KST).isoformat(timespec="seconds"),
        "format": "kipo-official-guides-hub-v1",
        "total_documents": len(doc_summaries),
        "total_chunks": sum(v["chunks"] for v in chunk_files_info.values()),
        "total_extracted_chars": sum(d["extracted_chars"] for d in doc_summaries),
        "data_guides_size_mb": round(total_guides_bytes / (1024 * 1024), 2),
        "largest_file": {"relpath": max_file_rel, "size_mb": round(max_file_bytes / (1024 * 1024), 2)},
        "by_domain": chunk_files_info,
        "documents": doc_summaries,
        "failures": failures,
        "empty_docs": empty_docs,
        "quality_warnings": quality_warnings,
        "validation_checks": checks,
        "all_checks_passed": all(checks.values()),
    }
    _write_json(guides_dir / "meta.json", meta)

    # Human/agent readable catalog.md
    cat = [
        "# 한국 지식재산(MOIP · law.go.kr · 특허심판원 · 문체부/한국저작권위원회) 공식 규정·안내서 통합 카탈로그",
        "",
        f"- **빌드 시각**: `{meta['built_at_kst']}`",
        f"- **총 수록 공식 문서**: `{meta['total_documents']}종` (특허·실용신안 / 디자인 / 상표 / 공통 절차·등록·수수료 / 심판 / 저작권)",
        f"- **총 검색 청크**: `{meta['total_chunks']:,}개` | **구조화 DB 용량**: `{meta['data_guides_size_mb']} MB` (최대 단일 파일 `{meta['largest_file']['size_mb']} MB`)",
        f"- **무결성 검증**: `{'PASS' if meta['all_checks_passed'] else 'CHECK_REQUIRED'}`",
        "",
        "| 분야 | `doc_id` | 문서명 | 판수/기준일 | 방식 | 섹션 | 추출 글자수 |",
        "|---|---|---|---|---|---:|---:|",
    ]
    for d in doc_summaries:
        cat.append(
            f"| `{d['domain']}` | `{d['doc_id']}` | {d['title']} | {d['edition']} | `{d['extraction_method']}` | {d['section_count']} | {d['extracted_chars']:,} |"
        )
    (guides_dir / "catalog.md").write_text("\n".join(cat) + "\n", encoding="utf-8")
    return meta


if __name__ == "__main__":
    res = build_all_documents()
    print(
        f"\nBUILD COMPLETE: docs={res['total_documents']} chunks={res['total_chunks']} "
        f"size={res['data_guides_size_mb']}MB max_file={res['largest_file']} "
        f"all_checks_passed={res['all_checks_passed']}",
        flush=True,
    )
    if not res["all_checks_passed"]:
        print("CHECKS:", json.dumps(res["validation_checks"], ensure_ascii=False))
        print("WARNINGS:", json.dumps(res["quality_warnings"], ensure_ascii=False))
        print("FAILURES:", json.dumps(res["failures"], ensure_ascii=False))
