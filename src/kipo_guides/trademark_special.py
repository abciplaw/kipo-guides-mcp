"""Self-contained specialized parsers for KIPO Trademark primary reference guides.

Handles:
  - `tm_exam` (상표심사기준 — 10부 85장, 5~6자리 기준쪽 코드 + 부칙 + 별첨 1~6)
  - `tm_similar_criteria` (유사상품 심사기준 니스 제13판 — Ⅰ. 총칙, Ⅱ. 별표 1 교차류, Ⅲ. 45류 주해/복수유사군/(구)코드, Ⅳ. 별표 2 932개 블록 + 한/영 예시)
  - `tm_service_guide` (서비스업 유사군코드 해설서 — 35~45류 215개 S* 코드 정의·거래실정·제공자·수요자·대표업체)
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any


def normalize_class_no(val: Any) -> str:
    if val is None:
        return ""
    s = str(val).strip()
    if not s:
        return ""
    m = re.match(r"^(\d+)(?:\.0+)?$", s)
    if m:
        return f"{int(m.group(1)):02d}"
    m2 = re.match(r"^(\d+)\s*류$", s)
    if m2:
        return f"{int(m2.group(1)):02d}"
    return s


_CTRL_STRIP_RE = re.compile(r"[\x00-\x07\x0b\x0c\x0e-\x1f\u200b-\u200d\ufeff\u00ad]")


def _clean_ws(text: str) -> str:
    if not text:
        return ""
    text = _CTRL_STRIP_RE.sub("", text)
    text = (
        text.replace("\u00a0", " ")
        .replace("\u2009", " ")
        .replace("\x08", " ")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
    )
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.split("\n")]
    out: list[str] = []
    for ln in lines:
        if not ln:
            if out and out[-1] != "":
                out.append("")
        else:
            out.append(ln)
    while out and out[-1] == "":
        out.pop()
    return "\n".join(out)


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def parse_tm_exam_doc(pdf_path: Path, doc_out_dir: Path, spec: dict[str, Any]) -> dict[str, Any]:
    """Parse 상표심사기준 into unified docs/tm_exam/ structure."""
    import pymupdf

    doc = pymupdf.open(str(pdf_path))
    try:
        part_titles: dict[int, str] = {}
        toc_chapters: dict[str, dict[str, Any]] = {}
        cur_part_no = 0
        cur_part_title = ""
        toc_lines: list[str] = []
        for pno in range(6, min(23, len(doc))):
            raw = doc[pno].get_text("text")
            for ln in raw.splitlines():
                s = re.sub(r"[ \t]+", " ", ln.replace("\u00a0", " ")).strip()
                if not s or s == "상표심사기준" or re.fullmatch(r"[ivxlcdm]+", s, re.I):
                    continue
                toc_lines.append(s)

        i = 0
        while i < len(toc_lines):
            ln = toc_lines[i]
            mp = re.match(r"^제(\d+)부\s+(.+)$", ln)
            if mp:
                cur_part_no = int(mp.group(1))
                cur_part_title = f"제{cur_part_no}부 {re.sub(r'\s+', ' ', mp.group(2)).strip()}"
                part_titles[cur_part_no] = cur_part_title
                i += 1
                continue
            mc = re.match(r"^제(\d+)장\s+(.+)$", ln)
            if mc:
                ch_no = int(mc.group(1))
                rest = mc.group(2)
                code_m = re.search(r"[·\.・\s]+(\d{5,6})$", rest)
                if not code_m and i + 1 < len(toc_lines):
                    nxt = toc_lines[i + 1]
                    if not re.match(r"^(제\d+부|제\d+장|\d+\.)", nxt):
                        rest = rest + " " + nxt
                        code_m = re.search(r"[·\.・\s]+(\d{5,6})$", rest)
                        i += 1
                if code_m:
                    code_start = code_m.group(1)
                    ch_id = code_start[:-2]
                    ch_title = re.sub(r"[·\.・]+$", "", rest[: code_m.start()]).strip()
                    toc_chapters[ch_id] = {
                        "section_id": ch_id,
                        "part_no": cur_part_no,
                        "part_title": cur_part_title,
                        "chapter_no": ch_no,
                        "chapter_title": f"제{ch_no}장 {ch_title}",
                        "code_start": code_start,
                    }
            i += 1

        chapters_pages: dict[str, list[dict[str, Any]]] = defaultdict(list)
        chapter_order: list[str] = []
        chapter_fallback_titles: dict[str, str] = {}
        current_ch_id: str | None = None

        for idx in range(24, min(538, len(doc))):
            pdf_page = idx + 1
            non_empty = [ln.strip() for ln in doc[idx].get_text("text").splitlines() if ln.strip()]
            if len(" ".join(non_empty)) < 20:
                continue
            page_code = None
            code_line_idx = -1
            for li, ln in enumerate(non_empty[:6]):
                if re.fullmatch(r"\d{5,6}", ln):
                    page_code = ln
                    code_line_idx = li
                    break
            if page_code:
                ch_id = page_code[:-2]
                current_ch_id = ch_id
                if ch_id not in chapters_pages:
                    chapter_order.append(ch_id)
                body_lines = non_empty[code_line_idx + 1 :]
                if ch_id not in chapter_fallback_titles and code_line_idx > 0 and non_empty[0].startswith("제"):
                    chapter_fallback_titles[ch_id] = re.sub(r"\s+", " ", non_empty[0])
            else:
                if len(non_empty) <= 3 and any(re.match(r"^제\d+부", ln) for ln in non_empty):
                    continue
                if current_ch_id is None:
                    continue
                ch_id = current_ch_id
                body_lines = non_empty

            page_text = _clean_ws("\n".join(body_lines))
            if page_text:
                chapters_pages[ch_id].append({"code": page_code or "", "pdf_page": pdf_page, "text": page_text})

        sec_dir = doc_out_dir / "sections"
        sec_dir.mkdir(parents=True, exist_ok=True)
        toc_entries: list[dict[str, Any]] = []
        chunks: list[dict[str, Any]] = []
        total_chars = 0

        # Include front matter (cover, revision history, 범례 p.1~6)
        front_pages = []
        for idx in range(0, min(6, len(doc))):
            ft_p = _clean_ws(doc[idx].get_text("text"))
            if len(ft_p) >= 20:
                front_pages.append({"code": "FRONT", "pdf_page": idx + 1, "text": ft_p})
        if front_pages:
            ft_all = "\n\n".join(f"[PDF p.{p['pdf_page']}]\n{p['text']}" for p in front_pages)
            total_chars += len(ft_all)
            cit_f = f"상표심사기준(2025.12.10.) 개정연혁 및 범례 (PDF p.{front_pages[0]['pdf_page']}~{front_pages[-1]['pdf_page']})"
            _write_json(
                sec_dir / "FRONT.json",
                {
                    "doc_id": "tm_exam",
                    "section_id": "FRONT",
                    "part_no": 0,
                    "title": "개정연혁 및 범례",
                    "hierarchy": "서두 > 개정연혁 및 범례",
                    "pdf_page_start": front_pages[0]["pdf_page"],
                    "pdf_page_end": front_pages[-1]["pdf_page"],
                    "citation": cit_f,
                    "pages": front_pages,
                    "text": ft_all,
                },
            )
            toc_entries.append(
                {
                    "section_id": "FRONT",
                    "part_no": 0,
                    "title": "개정연혁 및 범례",
                    "hierarchy": "서두 > 개정연혁 및 범례",
                    "code_range": "FRONT",
                    "pdf_page_start": front_pages[0]["pdf_page"],
                    "pdf_page_end": front_pages[-1]["pdf_page"],
                    "page_count": len(front_pages),
                }
            )
            chunks.append(
                {
                    "doc_id": "tm_exam",
                    "domain": "trademark",
                    "section_id": "FRONT",
                    "title": "상표심사기준 개정연혁 및 범례",
                    "hierarchy": "서두 > 개정연혁 및 범례",
                    "citation": cit_f,
                    "pdf_pages": [p["pdf_page"] for p in front_pages],
                    "text": ft_all,
                }
            )

        for ch_id in chapter_order:
            pages = chapters_pages[ch_id]
            meta_ch = toc_chapters.get(ch_id)
            if meta_ch:
                part_no = meta_ch["part_no"]
                part_title = meta_ch["part_title"]
                chapter_title = meta_ch["chapter_title"]
            else:
                part_no = int(ch_id[:-2])
                chapter_title = chapter_fallback_titles.get(ch_id, f"제{int(ch_id[-2:])}장")
                part_title = part_titles.get(part_no, f"제{part_no}부")

            codes = [p["code"] for p in pages if p["code"]]
            code_start = codes[0] if codes else f"{ch_id}01"
            code_end = codes[-1] if codes else code_start
            p_start, p_end = pages[0]["pdf_page"], pages[-1]["pdf_page"]
            hierarchy = f"{part_title} > {chapter_title}"
            citation = f"상표심사기준(2025.12.10.) {part_title} {chapter_title} (기준쪽 {code_start}~{code_end}, PDF p.{p_start}~{p_end})"
            full_text = "\n\n".join(f"[기준쪽 {p['code']} | PDF p.{p['pdf_page']}]\n{p['text']}" for p in pages)
            total_chars += len(full_text)

            sec_obj = {
                "doc_id": "tm_exam",
                "section_id": ch_id,
                "part_no": part_no,
                "title": chapter_title,
                "hierarchy": hierarchy,
                "code_start": code_start,
                "code_end": code_end,
                "pdf_page_start": p_start,
                "pdf_page_end": p_end,
                "citation": citation,
                "pages": pages,
                "text": full_text,
            }
            _write_json(sec_dir / f"{ch_id}.json", sec_obj)
            toc_entries.append(
                {
                    "section_id": ch_id,
                    "part_no": part_no,
                    "title": chapter_title,
                    "hierarchy": hierarchy,
                    "code_range": f"{code_start}~{code_end}",
                    "pdf_page_start": p_start,
                    "pdf_page_end": p_end,
                    "page_count": len(pages),
                }
            )
            for p in pages:
                p_code = p["code"] or ch_id
                chunks.append(
                    {
                        "doc_id": "tm_exam",
                        "domain": "trademark",
                        "section_id": p_code,
                        "chapter_id": ch_id,
                        "title": f"{hierarchy} (기준쪽 {p_code})",
                        "hierarchy": hierarchy,
                        "citation": f"상표심사기준(2025.12.10.) {part_title} {chapter_title}, 기준쪽 {p_code}, PDF p.{p['pdf_page']}",
                        "pdf_pages": [p["pdf_page"]],
                        "text": p["text"],
                    }
                )

        # Addenda + Annexes 1..6
        addenda_pages = []
        for idx in range(538, min(543, len(doc))):
            non_empty = [ln.strip() for ln in doc[idx].get_text("text").splitlines() if ln.strip()]
            if len(" ".join(non_empty)) < 20 or (len(non_empty) == 1 and re.sub(r"\s+", "", non_empty[0]) == "부칙"):
                continue
            body = [ln for ln in non_empty if ln not in ("부 칙", "부  칙", "상표심사기준")]
            addenda_pages.append({"code": "ADDENDA", "pdf_page": idx + 1, "text": _clean_ws("\n".join(body))})
        if addenda_pages:
            ft = "\n\n".join(f"[PDF p.{p['pdf_page']}]\n{p['text']}" for p in addenda_pages)
            total_chars += len(ft)
            cit = f"상표심사기준(2025.12.10.) 부칙 (PDF p.{addenda_pages[0]['pdf_page']}~{addenda_pages[-1]['pdf_page']})"
            _write_json(
                sec_dir / "ADDENDA.json",
                {
                    "doc_id": "tm_exam",
                    "section_id": "ADDENDA",
                    "part_no": 11,
                    "title": "부칙",
                    "hierarchy": "부칙",
                    "pdf_page_start": addenda_pages[0]["pdf_page"],
                    "pdf_page_end": addenda_pages[-1]["pdf_page"],
                    "citation": cit,
                    "pages": addenda_pages,
                    "text": ft,
                },
            )
            toc_entries.append(
                {
                    "section_id": "ADDENDA",
                    "part_no": 11,
                    "title": "부칙",
                    "hierarchy": "부칙",
                    "code_range": "ADDENDA",
                    "pdf_page_start": addenda_pages[0]["pdf_page"],
                    "pdf_page_end": addenda_pages[-1]["pdf_page"],
                    "page_count": len(addenda_pages),
                }
            )
            chunks.append(
                {
                    "doc_id": "tm_exam",
                    "domain": "trademark",
                    "section_id": "ADDENDA",
                    "title": "상표심사기준 부칙",
                    "hierarchy": "부칙",
                    "citation": cit,
                    "pdf_pages": [p["pdf_page"] for p in addenda_pages],
                    "text": ft,
                }
            )

        annexes: dict[int, dict[str, Any]] = {}
        cur_annex: int | None = None
        for idx in range(544, min(574, len(doc))):
            non_empty = [ln.strip() for ln in doc[idx].get_text("text").splitlines() if ln.strip()]
            if len(" ".join(non_empty)) < 15:
                continue
            for ln in non_empty[:5]:
                ma = re.match(r"^별첨\s*(\d+)\s*(.*)$", ln)
                if ma:
                    cur_annex = int(ma.group(1))
                    if cur_annex not in annexes:
                        annexes[cur_annex] = {"title": f"별첨 {cur_annex} {ma.group(2).strip()}".strip(), "pages": []}
                    break
            if cur_annex is not None:
                body = [ln for ln in non_empty if ln not in ("별 첨", "별  첨")]
                annexes[cur_annex]["pages"].append(
                    {"code": f"ANNEX_{cur_annex:02d}", "pdf_page": idx + 1, "text": _clean_ws("\n".join(body))}
                )
        for anum in sorted(annexes):
            aid = f"ANNEX_{anum:02d}"
            ap = annexes[anum]["pages"]
            at = annexes[anum]["title"]
            ft = "\n\n".join(f"[PDF p.{p['pdf_page']}]\n{p['text']}" for p in ap)
            total_chars += len(ft)
            cit = f"상표심사기준(2025.12.10.) {at} (PDF p.{ap[0]['pdf_page']}~{ap[-1]['pdf_page']})"
            _write_json(
                sec_dir / f"{aid}.json",
                {
                    "doc_id": "tm_exam",
                    "section_id": aid,
                    "part_no": 12,
                    "title": at,
                    "hierarchy": f"별첨 > {at}",
                    "pdf_page_start": ap[0]["pdf_page"],
                    "pdf_page_end": ap[-1]["pdf_page"],
                    "citation": cit,
                    "pages": ap,
                    "text": ft,
                },
            )
            toc_entries.append(
                {
                    "section_id": aid,
                    "part_no": 12,
                    "title": at,
                    "hierarchy": f"별첨 > {at}",
                    "code_range": aid,
                    "pdf_page_start": ap[0]["pdf_page"],
                    "pdf_page_end": ap[-1]["pdf_page"],
                    "page_count": len(ap),
                }
            )
            chunks.append(
                {
                    "doc_id": "tm_exam",
                    "domain": "trademark",
                    "section_id": aid,
                    "title": at,
                    "hierarchy": f"별첨 > {at}",
                    "citation": cit,
                    "pdf_pages": [p["pdf_page"] for p in ap],
                    "text": ft,
                }
            )

        toc_data = {
            "doc_id": "tm_exam",
            "domain": "trademark",
            "title": spec["title"],
            "edition": spec["edition"],
            "extraction_method": "pymupdf_kipo_page_code",
            "total_pages": len(doc),
            "section_count": len(toc_entries),
            "extracted_chars": total_chars,
            "sections": toc_entries,
        }
        _write_json(doc_out_dir / "toc.json", toc_data)
        md = [f"# {spec['title']} ({spec['edition']})", ""] + [
            f"- `{s['section_id']}` **{s['hierarchy']}** (`{s['code_range']}`, PDF p.{s['pdf_page_start']}~{s['pdf_page_end']})"
            for s in toc_entries
        ]
        (doc_out_dir / "toc.md").write_text("\n".join(md) + "\n", encoding="utf-8")
        return {"toc": toc_data, "chunks": chunks}
    finally:
        doc.close()


def parse_tm_similar_criteria_doc(
    pdf_path: Path,
    doc_out_dir: Path,
    special_dir: Path,
    spec: dict[str, Any],
) -> dict[str, Any]:
    """Parse 유사상품 심사기준(니스 제13판) into both docs/tm_similar_criteria/ and trademark_special/."""
    import pymupdf

    doc = pymupdf.open(str(pdf_path))
    try:
        special_dir.mkdir(parents=True, exist_ok=True)
        sec_dir = doc_out_dir / "sections"
        sec_dir.mkdir(parents=True, exist_ok=True)
        chunks: list[dict[str, Any]] = []
        toc_entries: list[dict[str, Any]] = []

        # --- Part I: 총칙 (p.5..17) ---
        page_lines: list[tuple[int, str]] = []
        for idx in range(4, min(18, len(doc))):
            pdf_page = idx + 1
            lines = [ln.strip() for ln in doc[idx].get_text("text").splitlines() if ln.strip()]
            if len(" ".join(lines)) < 40:
                continue
            for ln in lines:
                if re.match(r"^(?:Ⅰ\.\s*총\s*칙\s*\d+|\d+\s+유사상품\s*심사기준|유사상품\s*심사기준\s*\d+)$", ln):
                    continue
                page_lines.append((pdf_page, ln))

        p1_articles: list[dict[str, Any]] = []
        cur_id, cur_title, cur_lines = "개요", "유사상품 심사기준(총칙)", []
        in_addenda = False

        def _flush_p1() -> None:
            if not cur_lines:
                return
            pages = sorted({p for p, _ in cur_lines})
            txt = _clean_ws("\n".join(s for _, s in cur_lines))
            cit = (
                f"유사상품 심사기준(니스 제13판, 지식재산처 예규 제6호) Ⅰ. 총칙 {cur_id}({cur_title}), PDF p.{pages[0]}"
                if cur_id.startswith("제")
                else f"유사상품 심사기준(니스 제13판, 지식재산처 예규 제6호) Ⅰ. 총칙 {cur_id}, PDF p.{pages[0]}"
            )
            p1_articles.append(
                {"article_no": cur_id, "title": cur_title, "pdf_pages": pages, "citation": cit, "text": txt}
            )

        for pno, s in page_lines:
            if re.match(r"^\[별지\s*제1호서식\]", s):
                _flush_p1()
                in_addenda = False
                cur_id, cur_title, cur_lines = "별지 제1호서식", "자동분류기준 개정조서", [(pno, s)]
                continue
            if re.match(r"^부\s*칙\s*<", s):
                if not in_addenda:
                    _flush_p1()
                    in_addenda = True
                    cur_id, cur_title, cur_lines = "부칙", "부칙 (제23호~제6호)", [(pno, s)]
                else:
                    cur_lines.append((pno, s))
                continue
            if not in_addenda:
                ma = re.match(r"^(제\d+조)\(([^)]+)\)", s)
                if ma:
                    _flush_p1()
                    cur_id, cur_title, cur_lines = ma.group(1), ma.group(2).strip(), [(pno, s)]
                    continue
            cur_lines.append((pno, s))
        _flush_p1()

        _write_json(special_dir / "similar_general.json", {"edition": spec["edition"], "articles": p1_articles})
        for idx_a, a in enumerate(p1_articles, 1):
            sid = f"P1_{idx_a:02d}_{a['article_no']}"
            _write_json(
                sec_dir / f"{sid}.json",
                {
                    "doc_id": "tm_similar_criteria",
                    "section_id": sid,
                    "title": f"{a['article_no']}({a['title']})",
                    "hierarchy": f"Ⅰ. 총칙 > {a['article_no']}",
                    "pdf_page_start": a["pdf_pages"][0],
                    "pdf_page_end": a["pdf_pages"][-1],
                    "citation": a["citation"],
                    "text": a["text"],
                },
            )
            toc_entries.append(
                {
                    "section_id": sid,
                    "title": f"{a['article_no']}({a['title']})",
                    "hierarchy": f"Ⅰ. 총칙 > {a['article_no']}",
                    "pdf_page_start": a["pdf_pages"][0],
                    "pdf_page_end": a["pdf_pages"][-1],
                }
            )
            chunks.append(
                {
                    "doc_id": "tm_similar_criteria",
                    "domain": "trademark",
                    "section_id": sid,
                    "title": f"유사상품 심사기준 총칙 {a['article_no']}({a['title']})",
                    "hierarchy": f"Ⅰ. 총칙 > {a['article_no']}",
                    "citation": a["citation"],
                    "pdf_pages": a["pdf_pages"],
                    "text": a["text"],
                }
            )

        # --- Part II: 별표 1 교차 류 매핑 (p.19..60) ---
        cross_groups: dict[str, dict[str, Any]] = {}
        current_major, last_sg, section_kind = "", "", "상품류"
        for idx in range(18, min(60, len(doc))):
            pdf_page = idx + 1
            page = doc[idx]
            if "2. 서비스업류 구분" in page.get_text("text"):
                section_kind = "서비스업류"
            majors = []
            for b in page.get_text("blocks"):
                txt = re.sub(r"\s+", " ", b[4]).strip()
                if re.match(r"^[GS]\d{2}\s+\S", txt) and not re.match(r"^[GS]\d{4}", txt):
                    majors.append((b[1], txt))
            majors.sort(key=lambda x: x[0])
            for tab in page.find_tables().tables:
                for my, mtxt in majors:
                    if my <= tab.bbox[1] + 5:
                        current_major = mtxt
                rows = tab.extract()
                if not rows or len(rows[0]) < 4:
                    continue
                hdr = [re.sub(r"\s+", "", str(c or "")) for c in rows[0]]
                if hdr[0] == "류" and "류제목" in "".join(hdr):
                    continue
                data_rows = rows[1:] if hdr[0] == "유사군" else rows
                for row in data_rows:
                    c0 = re.sub(r"\s+", "", str(row[0] or ""))
                    c1 = re.sub(r"\s+", "", str(row[1] or ""))
                    c2 = re.sub(r"\s+", " ", str(row[2] or "")).strip()
                    c3 = re.sub(r"\s+", "", str(row[3] or ""))
                    if c0 == "유사군" or c1 in ("상품류", "서비스업류"):
                        continue
                    if c0 and re.match(r"^[GS]\d{4,}[A-Z0-9]*$", c0):
                        last_sg = c0
                    elif c0 and re.match(r"^[GS]\d{2}$", c0):
                        continue
                    if not last_sg:
                        continue
                    cls_m = re.search(r"\d+", c1)
                    if not cls_m and not c2:
                        continue
                    if not cls_m:
                        if last_sg in cross_groups and cross_groups[last_sg]["entries"] and c2:
                            cross_groups[last_sg]["entries"][-1]["examples"] = (
                                cross_groups[last_sg]["entries"][-1]["examples"] + " " + c2
                            ).strip()
                        continue
                    cls_no = normalize_class_no(cls_m.group(0))
                    if last_sg not in cross_groups:
                        cross_groups[last_sg] = {
                            "similar_group": last_sg,
                            "kind": section_kind,
                            "major_group": current_major,
                            "classes": [],
                            "entries": [],
                        }
                    if cls_no not in cross_groups[last_sg]["classes"]:
                        cross_groups[last_sg]["classes"].append(cls_no)
                    cross_groups[last_sg]["entries"].append(
                        {"class_no": cls_no, "examples": c2, "doc_page": c3, "pdf_page": pdf_page}
                    )
        _write_json(special_dir / "similar_cross_class.json", {"group_count": len(cross_groups), "groups": cross_groups})

        # --- Part III: 45류 주해 & 복수유사군 & (구)코드 (p.61..91) ---
        classes: dict[str, dict[str, Any]] = {}
        cur_cls: str | None = None

        def _ensure_cls(cno: str, pdf_page: int) -> dict[str, Any]:
            if cno not in classes:
                classes[cno] = {
                    "class_no": cno,
                    "summary_ko": "",
                    "heading_ko": "",
                    "especially_included": [],
                    "especially_excluded": [],
                    "group_mappings": [],
                    "pdf_pages": [],
                }
            if pdf_page not in classes[cno]["pdf_pages"]:
                classes[cno]["pdf_pages"].append(pdf_page)
            return classes[cno]

        def _bullets(text: str) -> list[str]:
            items: list[str] = []
            for ln in (x.strip() for x in text.splitlines() if x.strip()):
                if re.match(r"^[◦○•]\s*특히\s*포함", ln):
                    continue
                if ln.startswith("-"):
                    items.append(ln.lstrip("- ").strip())
                elif items:
                    items[-1] = (items[-1] + " " + ln).strip()
                else:
                    items.append(ln)
            return items

        def _parse_gcell(code_cell: str, ex_cell: str) -> dict[str, Any] | None:
            code_raw, ex_raw = (code_cell or "").strip(), _clean_ws(ex_cell or "")
            if not code_raw and not ex_raw:
                return None
            old_raw = re.findall(r"\(구\)\s*[A-Z0-9,\s]+", code_raw) + re.findall(r"\(구\)\s*[A-Z0-9,\s]+", ex_raw)
            old_clean = [re.sub(r"\s+", "", o) for o in old_raw]
            codes = re.findall(r"[GS]\d{4,}[A-Z0-9]*", re.sub(r"\(구\)\s*[A-Z0-9,\s]+", "", code_raw))
            if not codes:
                return None
            ex_clean = re.sub(r"\s+", " ", re.sub(r"\(구\)\s*[A-Z0-9,\s]+", "", ex_raw)).strip()
            return {"similar_groups": codes, "examples": ex_clean, "old_codes": old_clean}

        for idx in range(60, min(92, len(doc))):
            pdf_page = idx + 1
            for tab in doc[idx].find_tables().tables:
                for row in tab.extract():
                    nn = [str(c).strip() if c is not None else "" for c in row]
                    if not any(nn):
                        continue
                    c0 = re.sub(r"\s+", "", nn[0])
                    if c0 == "류":
                        continue
                    if c0.isdigit() and 1 <= int(c0) <= 45:
                        cur_cls = normalize_class_no(c0)
                        _ensure_cls(cur_cls, pdf_page)
                    if cur_cls is None:
                        continue
                    ent = _ensure_cls(cur_cls, pdf_page)
                    rest = nn[1:]
                    joined = " ".join(c for c in rest if c)
                    if "특히 포함되는" in joined or "특히 포함되지 않는" in joined:
                        for c in rest:
                            if not c:
                                continue
                            if "특히 포함되는" in c and "특히 포함되지 않는" in c:
                                parts = re.split(r"(?=[◦○•]?\s*특히\s*포함되지\s*않는)", c, maxsplit=1)
                                ent["especially_included"].extend(_bullets(parts[0]))
                                if len(parts) > 1:
                                    ent["especially_excluded"].extend(_bullets(parts[1]))
                            elif "특히 포함되는" in c:
                                ent["especially_included"].extend(_bullets(c))
                            elif "특히 포함되지 않는" in c:
                                ent["especially_excluded"].extend(_bullets(c))
                        continue
                    if re.search(r"[GS]\d{4,}", joined):
                        if len(rest) >= 2:
                            m1 = _parse_gcell(rest[0], rest[1])
                            if m1:
                                ent["group_mappings"].append(m1)
                        if len(rest) >= 4:
                            m2 = _parse_gcell(rest[2], rest[3])
                            if m2:
                                ent["group_mappings"].append(m2)
                        continue
                    ne = [re.sub(r"\s+", " ", c).strip() for c in rest if c.strip()]
                    if ne:
                        if not ent["especially_included"] and not ent["group_mappings"]:
                            txt = " ".join(ne)
                            if txt.startswith("본류에는"):
                                ent["summary_ko"] = (ent["summary_ko"] + " " + txt).strip()
                            else:
                                ent["heading_ko"] = (ent["heading_ko"] + " " + txt).strip()
                        elif ent["especially_included"] and not ent["group_mappings"] and len(rest) >= 3:
                            if rest[0].strip():
                                ent["especially_included"].extend(_bullets(rest[0]))
                            if rest[2].strip():
                                ent["especially_excluded"].extend(_bullets(rest[2]))

        for cno in sorted(classes):
            c = classes[cno]
            p_str = f"p.{c['pdf_pages'][0]}" if len(c["pdf_pages"]) == 1 else f"p.{c['pdf_pages'][0]}~{c['pdf_pages'][-1]}"
            c["citation"] = f"유사상품 심사기준(니스 제13판, 지식재산처 예규 제6호) Ⅲ. 상품 류별 유사군코드 구분 제{int(cno)}류, PDF {p_str}"
            chunk_text = "\n".join(
                p
                for p in [
                    f"제{int(cno)}류",
                    c["summary_ko"],
                    c["heading_ko"],
                    "특히 포함되는 상품: " + "; ".join(c["especially_included"]) if c["especially_included"] else "",
                    "특히 포함되지 않는 상품: " + "; ".join(c["especially_excluded"]) if c["especially_excluded"] else "",
                ]
                if p
            )
            sid = f"P3_C{cno}"
            _write_json(
                sec_dir / f"{sid}.json",
                {
                    "doc_id": "tm_similar_criteria",
                    "section_id": sid,
                    "title": f"제{int(cno)}류 주해 및 유사군 구분",
                    "hierarchy": f"Ⅲ. 류별 구분 > 제{int(cno)}류",
                    "pdf_page_start": c["pdf_pages"][0],
                    "pdf_page_end": c["pdf_pages"][-1],
                    "citation": c["citation"],
                    "text": chunk_text,
                },
            )
            toc_entries.append(
                {
                    "section_id": sid,
                    "title": f"제{int(cno)}류 주해 및 유사군 구분",
                    "hierarchy": f"Ⅲ. 류별 구분 > 제{int(cno)}류",
                    "pdf_page_start": c["pdf_pages"][0],
                    "pdf_page_end": c["pdf_pages"][-1],
                }
            )
            chunks.append(
                {
                    "doc_id": "tm_similar_criteria",
                    "domain": "trademark",
                    "section_id": sid,
                    "title": f"제{int(cno)}류 류 주해 및 복수유사군 구분",
                    "hierarchy": f"Ⅲ. 류별 구분 > 제{int(cno)}류",
                    "citation": c["citation"],
                    "pdf_pages": c["pdf_pages"],
                    "text": chunk_text,
                }
            )
        _write_json(special_dir / "similar_class_notes.json", {"class_count": len(classes), "classes": classes})

        # --- Part IV: 별표 2 932개 블록 (p.93..1010) ---
        blocks_out: list[dict[str, Any]] = []
        examples_by_class: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
        cur: dict[str, Any] | None = None
        cur_mode = ""
        cur_ko: list[str] = []
        cur_en: list[str] = []

        def _flush_pair() -> None:
            nonlocal cur_ko, cur_en
            if cur is None:
                cur_ko, cur_en = [], []
                return
            ko = re.sub(r"\s+", " ", " ".join(cur_ko)).strip()
            en = re.sub(r"\s+", " ", " ".join(cur_en)).strip()
            if ko or en:
                cur["narrow_broad_terms" if cur_mode == "narrow_broad" else "included_examples"].append({"ko": ko, "en": en})
            cur_ko, cur_en = [], []

        def _cbul(lines: list[str], bchars: tuple[str, ...]) -> list[str]:
            items: list[str] = []
            for raw in lines:
                s = re.sub(r"\s+", " ", raw).strip()
                if not s:
                    continue
                if any(s.startswith(b) for b in bchars):
                    items.append(s.lstrip("".join(bchars) + " ").strip())
                elif items:
                    items[-1] = (items[-1] + " " + s).strip()
                else:
                    items.append(s)
            return items

        def _flush_blk() -> None:
            nonlocal cur
            if cur is None:
                return
            _flush_pair()
            cno = cur["class_no"]
            sgs = cur["similar_groups"]
            sg_disp, sg_key = ", ".join(sgs), "+".join(sgs)
            ps, pe = cur["pdf_page_start"], cur["pdf_page_end"]
            p_str = f"p.{ps}" if ps == pe else f"p.{ps}~{pe}"
            cit = f"유사상품 심사기준(니스 제13판, 지식재산처 예규 제6호) 별표 2 [제{int(cno)}류/{sg_disp}], PDF {p_str}"
            rec = {
                "key": f"{cno}/{sg_key}",
                "class_no": cno,
                "similar_group": sg_disp,
                "similar_groups": sgs,
                "header_title": re.sub(r"\s+", " ", " ".join(cur["header_lines"])).strip(),
                "scope": _cbul(cur["scope_lines"], ("◦", "○", "•")),
                "other_class_or_group_examples": _cbul(cur["other_lines"], ("-", "◦", "•")),
                "narrow_broad_terms": cur["narrow_broad_terms"],
                "included_examples_count": len(cur["included_examples"]),
                "pdf_page_start": ps,
                "pdf_page_end": pe,
                "citation": cit,
            }
            blocks_out.append(rec)
            examples_by_class[cno][sg_key] = {
                "class_no": cno,
                "similar_group": sg_disp,
                "similar_groups": sgs,
                "header_title": rec["header_title"],
                "narrow_broad_terms": rec["narrow_broad_terms"],
                "included_examples": cur["included_examples"],
                "citation": cit,
            }
            cur = None

        b_scope = re.compile(r"^(?:상품|서비스업)의\s*범위$")
        b_other = re.compile(r"^타류[·ㆍ\.]타유사군에\s*속하는\s*(?:상품|서비스업)\s*\(예시\)$")
        b_narrow = re.compile(r"^협의의\s*포괄명칭$")
        b_incl = re.compile(r"^포함되는\s*(?:상품|서비스업)\s*\(예시\)$")
        hdr_re = re.compile(r"^\[제\s*(\d+)\s*류\s*/\s*([GS][A-Z0-9,\s]+?)\]\s*(.*)$")

        for idx in range(92, min(len(doc) - 1, 1010)):
            pdf_page = idx + 1
            page = doc[idx]
            mid_x = page.rect.width * 0.5
            col_lines: list[list[tuple[float, float, float, str]]] = [[], []]
            for blk in page.get_text("dict").get("blocks", []):
                if blk.get("type") != 0:
                    continue
                for ln in blk.get("lines", []):
                    x0, y0, x1, y1 = ln["bbox"]
                    if y0 < 58 or y0 > 782:
                        continue
                    txt = "".join(sp.get("text", "") for sp in ln.get("spans", [])).strip()
                    if not txt:
                        continue
                    if x0 < 100 and x1 > 350 and not hdr_re.match(txt):
                        if re.match(r"^제\s*\d+\s*류$", txt) or txt.startswith("포괄상품명칭"):
                            _flush_blk()
                            cur_mode = ""
                        continue
                    col_lines[0 if x0 < mid_x - 5 else 1].append((y0, x0, x1, txt))

            for ci in (0, 1):
                lc = col_lines[ci]
                if not lc:
                    continue
                lc.sort(key=lambda t: (round(t[0] / 3.0), t[1]))
                en_x = (50.0 if ci == 0 else 302.0) + 102.0
                rgroups: list[list[tuple[float, float, float, str]]] = []
                for it in lc:
                    if rgroups and abs(it[0] - rgroups[-1][0][0]) <= 4.0:
                        rgroups[-1].append(it)
                    else:
                        rgroups.append([it])
                for rg in rgroups:
                    rg.sort(key=lambda t: t[1])
                    ftxt = " ".join(it[3] for it in rg).strip()
                    if re.match(r"^제\s*\d+\s*류$", ftxt) or ftxt in ("포괄상품명칭 유사군코드 (구)포괄코드", "포괄상품명칭"):
                        _flush_blk()
                        cur_mode = ""
                        continue
                    mh = hdr_re.match(ftxt)
                    if mh:
                        sgs = re.findall(r"[GS]\d{4,}[A-Z0-9]*", mh.group(2).upper())
                        if sgs:
                            _flush_blk()
                            cur = {
                                "class_no": normalize_class_no(mh.group(1)),
                                "similar_groups": sgs,
                                "header_lines": [mh.group(3).strip()] if mh.group(3).strip() else [],
                                "scope_lines": [],
                                "other_lines": [],
                                "narrow_broad_terms": [],
                                "included_examples": [],
                                "pdf_page_start": pdf_page,
                                "pdf_page_end": pdf_page,
                            }
                            cur_mode = "header"
                            continue
                    if cur is None:
                        continue
                    cur["pdf_page_end"] = pdf_page
                    comp = re.sub(r"\s+", " ", ftxt).strip()
                    if b_scope.match(comp):
                        _flush_pair()
                        cur_mode = "scope"
                        continue
                    if b_other.match(comp):
                        _flush_pair()
                        cur_mode = "other"
                        continue
                    if b_narrow.match(comp):
                        _flush_pair()
                        cur_mode = "narrow_broad"
                        continue
                    if b_incl.match(comp):
                        _flush_pair()
                        cur_mode = "included"
                        continue
                    if cur_mode == "header":
                        cur["header_lines"].append(ftxt)
                    elif cur_mode == "scope":
                        cur["scope_lines"].append(ftxt)
                    elif cur_mode == "other":
                        cur["other_lines"].append(ftxt)
                    elif cur_mode in ("narrow_broad", "included"):
                        kp = [it[3] for it in rg if it[1] < en_x]
                        ep = [it[3] for it in rg if it[1] >= en_x]
                        if kp and ep:
                            if cur_ko and cur_en:
                                _flush_pair()
                            cur_ko.extend(kp)
                            cur_en.extend(ep)
                        elif kp:
                            if cur_en:
                                _flush_pair()
                            cur_ko.extend(kp)
                        elif ep:
                            cur_en.extend(ep)
        _flush_blk()

        ex_dir = special_dir / "similar_examples"
        ex_dir.mkdir(parents=True, exist_ok=True)
        total_ex = 0
        for cno, sg_map in sorted(examples_by_class.items()):
            for rec in sg_map.values():
                total_ex += len(rec["included_examples"])
            _write_json(ex_dir / f"class_{cno}.json", sg_map)

        _write_json(
            special_dir / "similar_group_criteria.json",
            {"block_count": len(blocks_out), "total_included_examples": total_ex, "blocks": blocks_out},
        )
        for b in blocks_out:
            narrow_s = ", ".join(x["ko"] for x in b["narrow_broad_terms"] if x["ko"])
            txt = "\n".join(
                p
                for p in [
                    f"[제{int(b['class_no'])}류/{b['similar_group']}] {b['header_title']}",
                    "범위: " + "; ".join(b["scope"]) if b["scope"] else "",
                    "타류·타유사군 예시: " + "; ".join(b["other_class_or_group_examples"])
                    if b["other_class_or_group_examples"]
                    else "",
                    "협의의 포괄명칭: " + narrow_s if narrow_s else "",
                ]
                if p
            )
            chunks.append(
                {
                    "doc_id": "tm_similar_criteria",
                    "domain": "trademark",
                    "section_id": f"G_{b['key'].replace('/', '_')}",
                    "similar_group": b["similar_groups"][0],
                    "class_no": b["class_no"],
                    "title": f"[제{int(b['class_no'])}류/{b['similar_group']}] {b['header_title'][:70]}",
                    "hierarchy": f"Ⅳ. 별표 2 > 제{int(b['class_no'])}류 > {b['similar_group']}",
                    "citation": b["citation"],
                    "pdf_pages": list(range(b["pdf_page_start"], b["pdf_page_end"] + 1)),
                    "text": txt,
                }
            )

        toc_data = {
            "doc_id": "tm_similar_criteria",
            "domain": "trademark",
            "title": spec["title"],
            "edition": spec["edition"],
            "extraction_method": "pymupdf_structured_tables",
            "total_pages": len(doc),
            "section_count": len(toc_entries),
            "special_counts": {
                "general_articles": len(p1_articles),
                "cross_class_groups": len(cross_groups),
                "class_notes": len(classes),
                "group_criteria_blocks": len(blocks_out),
                "part4_examples": total_ex,
            },
            "extracted_chars": sum(len(c["text"]) for c in chunks),
            "sections": toc_entries,
        }
        _write_json(doc_out_dir / "toc.json", toc_data)
        md = [
            f"# {spec['title']} ({spec['edition']})",
            f"- 총칙 {len(p1_articles)}항목 / 별표 1 교차류 {len(cross_groups)}유사군 / Ⅲ 45류 주해 / 별표 2 {len(blocks_out)}블록 ({total_ex} 예시)",
            "",
        ] + [f"- `{s['section_id']}` **{s['hierarchy']}** (PDF p.{s['pdf_page_start']}~{s['pdf_page_end']})" for s in toc_entries]
        (doc_out_dir / "toc.md").write_text("\n".join(md) + "\n", encoding="utf-8")
        return {"toc": toc_data, "chunks": chunks}
    finally:
        doc.close()


def parse_tm_service_guide_doc(
    pdf_path: Path,
    doc_out_dir: Path,
    special_dir: Path,
    spec: dict[str, Any],
) -> dict[str, Any]:
    """Parse 서비스업 유사군코드 해설서 (215 S* codes)."""
    import pymupdf

    doc = pymupdf.open(str(pdf_path))
    try:
        special_dir.mkdir(parents=True, exist_ok=True)
        sec_dir = doc_out_dir / "sections"
        sec_dir.mkdir(parents=True, exist_ok=True)
        entries: dict[str, dict[str, Any]] = {}
        entry_order: list[str] = []
        sg_pages: dict[str, list[int]] = {}
        cur_sg: str | None = None

        for idx in range(12, len(doc)):
            raw = doc[idx].get_text("text")
            m = re.search(r"<\s*(S\d+[A-Z0-9]*)\s*>", raw)
            if m:
                cur_sg = m.group(1).upper()
                if cur_sg not in sg_pages:
                    sg_pages[cur_sg] = []
                    entry_order.append(cur_sg)
                sg_pages[cur_sg].append(idx)
            elif cur_sg is not None and len(raw.strip()) > 20:
                sg_pages[cur_sg].append(idx)

        def _clean_svc(txt: str) -> str:
            lines = []
            for ln in _clean_ws(txt).splitlines():
                if ln in ("유사군 코드 해설집", "유사군 코드 해설서", "세부목차로 이동") or re.fullmatch(r"\d{1,3}", ln):
                    continue
                lines.append(ln)
            return "\n".join(lines).strip()

        def _prose(text: str) -> str:
            out: list[str] = []
            for ln in (x.strip() for x in text.splitlines() if x.strip()):
                if not out:
                    out.append(ln)
                    continue
                prev = out[-1]
                if re.match(r"^([가-힣A-Za-z0-9/·\s()]{2,20}:|[-•◦○])", ln):
                    out.append(ln)
                elif re.search(r"[가-힣]$", prev) and re.match(r"^[가-힣]", ln) and not prev.endswith(("다.", "음.", "함.")):
                    out[-1] = prev + ln
                else:
                    out[-1] = prev + " " + ln
            return "\n".join(out)

        chunks: list[dict[str, Any]] = []
        toc_entries: list[dict[str, Any]] = []

        for sg in entry_order:
            p_indices = sg_pages[sg]
            pdf_pages = [i + 1 for i in p_indices]
            cit = (
                f"서비스업 유사군코드 해설서(2026.03.03.) <{sg}>, PDF p.{pdf_pages[0]}"
                if len(pdf_pages) == 1
                else f"서비스업 유사군코드 해설서(2026.03.03.) <{sg}>, PDF p.{pdf_pages[0]}~{pdf_pages[-1]}"
            )
            rec: dict[str, Any] = {
                "similar_group": sg,
                "entry_no": "",
                "class_no": "",
                "representative_names": "",
                "definition": "",
                "trade_practice": "",
                "main_providers": "",
                "main_consumers": "",
                "representative_companies": "",
                "pdf_pages": pdf_pages,
                "citation": cit,
                "raw_text": "",
            }
            raw_parts: list[str] = []
            expect_trade, expect_rep = False, False

            for idx in p_indices:
                page = doc[idx]
                raw_parts.append(_clean_svc(page.get_text("text")))
                for tab in page.find_tables().tables:
                    for row in tab.extract():
                        cells = [str(c).strip() if c is not None else "" for c in row]
                        if not any(cells):
                            continue
                        c0 = re.sub(r"\s+", "", cells[0])
                        rj = " ".join(c for c in cells if c)
                        if expect_trade:
                            val = _clean_svc("\n".join(c for c in cells if c))
                            if val and c0 not in ("주요제공자", "주요수요자", "대표업체", "정의", "설명"):
                                rec["trade_practice"] = (rec["trade_practice"] + "\n" + val).strip()
                                expect_trade = False
                                continue
                            expect_trade = False
                        if expect_rep:
                            cm = re.search(rf"{re.escape(sg)}\s*(\d{{2}})", rj)
                            if cm:
                                rec["class_no"] = normalize_class_no(cm.group(1))
                            else:
                                for c in cells:
                                    if re.fullmatch(r"\d{2}", c.strip()):
                                        rec["class_no"] = normalize_class_no(c.strip())
                                        break
                            reps = []
                            for c in cells:
                                cs = c.strip()
                                if not cs or cs == sg or re.fullmatch(r"\d{2}", cs):
                                    continue
                                cs2 = re.sub(rf"^{re.escape(sg)}\s*\d{{2}}\s*", "", cs).strip()
                                if cs2 and cs2 != sg:
                                    reps.append(re.sub(r"\s+", " ", cs2))
                            if reps:
                                rec["representative_names"] = ", ".join(reps)
                            expect_rep = False
                            continue
                        val = _clean_svc("\n".join(c for c in cells[1:] if c))
                        if c0 == "No":
                            mn = re.search(r"\d+", val)
                            if mn:
                                rec["entry_no"] = mn.group(0)
                        elif c0 in ("유사군", "유사군코드") and "대표명칭" in rj:
                            expect_rep = True
                        elif c0 == "정의" and val:
                            rec["definition"] = (rec["definition"] + "\n" + val).strip()
                        elif c0 == "거래실정":
                            if val:
                                rec["trade_practice"] = (rec["trade_practice"] + "\n" + val).strip()
                            else:
                                expect_trade = True
                        elif c0 == "주요제공자" and val:
                            rec["main_providers"] = (rec["main_providers"] + "\n" + val).strip()
                        elif c0 == "주요수요자" and val:
                            rec["main_consumers"] = (rec["main_consumers"] + "\n" + val).strip()
                        elif c0 == "대표업체" and val:
                            rec["representative_companies"] = (
                                rec["representative_companies"] + ", " + val if rec["representative_companies"] else val
                            )
                        elif idx != p_indices[0] and not c0.startswith("<") and len(rj) > 25:
                            cl = _clean_svc(rj)
                            if cl:
                                if rec["main_consumers"] and not rec["representative_companies"]:
                                    rec["main_consumers"] += "\n" + cl
                                elif rec["main_providers"] and not rec["main_consumers"]:
                                    rec["main_providers"] += "\n" + cl
                                elif rec["trade_practice"] and not rec["main_providers"]:
                                    rec["trade_practice"] += "\n" + cl

            rec["raw_text"] = "\n\n".join(p for p in raw_parts if p)
            if not rec["class_no"]:
                mc = re.search(r"(?:류|니스분류\s*제)\s*(\d{2})", rec["raw_text"])
                if mc:
                    rec["class_no"] = normalize_class_no(mc.group(1))
            for fld in ("definition", "trade_practice", "main_providers", "main_consumers"):
                if rec[fld]:
                    rec[fld] = _prose(rec[fld])
            if rec["representative_companies"]:
                rec["representative_companies"] = re.sub(r"\s+", " ", rec["representative_companies"]).strip()
            entries[sg] = rec

            full_txt = "\n".join(
                p
                for p in [
                    f"유사군코드: {sg} ({rec['class_no']}류) | 대표명칭: {rec['representative_names']}",
                    f"정의: {rec['definition']}" if rec["definition"] else "",
                    f"거래실정: {rec['trade_practice']}" if rec["trade_practice"] else "",
                    f"주요제공자: {rec['main_providers']}" if rec["main_providers"] else "",
                    f"주요수요자: {rec['main_consumers']}" if rec["main_consumers"] else "",
                    f"대표 업체: {rec['representative_companies']}" if rec["representative_companies"] else "",
                ]
                if p
            )
            _write_json(
                sec_dir / f"{sg}.json",
                {
                    "doc_id": "tm_service_guide",
                    "section_id": sg,
                    "title": f"<{sg}> ({rec['class_no']}류) {rec['representative_names']}",
                    "hierarchy": f"제{rec['class_no']}류 > {sg}",
                    "pdf_page_start": pdf_pages[0],
                    "pdf_page_end": pdf_pages[-1],
                    "citation": cit,
                    "text": full_txt,
                },
            )
            toc_entries.append(
                {
                    "section_id": sg,
                    "title": f"<{sg}> ({rec['class_no']}류) {rec['representative_names'][:65]}",
                    "hierarchy": f"제{rec['class_no']}류 > {sg}",
                    "pdf_page_start": pdf_pages[0],
                    "pdf_page_end": pdf_pages[-1],
                }
            )
            chunks.append(
                {
                    "doc_id": "tm_service_guide",
                    "domain": "trademark",
                    "section_id": sg,
                    "similar_group": sg,
                    "class_no": rec["class_no"],
                    "title": f"<{sg}> ({rec['class_no']}류) {rec['representative_names'][:65]}",
                    "hierarchy": f"제{rec['class_no']}류 > {sg}",
                    "citation": cit,
                    "pdf_pages": pdf_pages,
                    "text": full_txt,
                }
            )

        _write_json(special_dir / "service_group_guides.json", {"guide_count": len(entries), "guides": entries})
        toc_data = {
            "doc_id": "tm_service_guide",
            "domain": "trademark",
            "title": spec["title"],
            "edition": spec["edition"],
            "extraction_method": "pymupdf_structured_tables",
            "total_pages": len(doc),
            "section_count": len(toc_entries),
            "special_counts": {
                "guide_count": len(entries),
                "with_definition": sum(1 for g in entries.values() if g["definition"]),
                "with_trade_practice": sum(1 for g in entries.values() if g["trade_practice"]),
            },
            "extracted_chars": sum(len(c["text"]) for c in chunks),
            "sections": toc_entries,
        }
        _write_json(doc_out_dir / "toc.json", toc_data)
        md = [f"# {spec['title']} ({spec['edition']})", ""] + [
            f"- `{s['section_id']}` **{s['title']}** (PDF p.{s['pdf_page_start']}~{s['pdf_page_end']})" for s in toc_entries
        ]
        (doc_out_dir / "toc.md").write_text("\n".join(md) + "\n", encoding="utf-8")
        return {"toc": toc_data, "chunks": chunks}
    finally:
        doc.close()
