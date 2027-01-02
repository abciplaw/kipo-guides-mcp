"""Zero-dependency runtime query engine for unified Korean official IP regulations hub.

Covers 6 official IP domains:
  - patent    (특허·실용신안 심사기준, 기술분야별 심사실무가이드, 특허법 시행규칙/별지서식, 심사사무취급규정, 우선심사 고시/가이드/첨단기술 공고문, PCT 등)
  - design    (디자인 심사기준, 디자인심사사무취급규정, 디자인 우선심사 고시, 디자인 물품목록, 도면 가이드북, 헤이그 등)
  - trademark (상표심사기준, 상표심사사무취급규정, 우선심사 고시, 유사상품 심사기준 니스 13판, 서비스업 유사군코드 해설서, 마드리드 등)
  - common    (특허료 등의 징수규칙 시행일별 3판, 일괄심사 고시, 출원방식심사기준, 등록업무 편람, 등록사무취급규정, 등록실무지침, 권리회복 가이드라인)
  - trial     (특허심판원 심판편람 제14판)
  - copyright (문화체육관광부 · 한국저작권위원회 생성형 AI 저작권 상담사례집 및 안내서 4종: 저작권 안내서·등록·분쟁 예방·공정이용)
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_GUIDES_DIR = PROJECT_ROOT / "data_guides"
VALID_DOMAINS = ("patent", "design", "trademark", "common", "trial", "copyright")


def resolve_default_guides_dir() -> Path:
    env_dir = os.environ.get("KIPO_GUIDES_DATA_DIR", "").strip()
    return Path(env_dir) if env_dir else DEFAULT_GUIDES_DIR

_KO_PARTICLE_RE = re.compile(
    r"(?:으로|에서|에게|까지|부터|처럼|보다|이란|라는|으로의|에는|에의|은|는|이|가|을|를|의|에|와|과|도|로|만)$"
)


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", "", text or "").lower()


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


def _tokenize_query(query: str) -> list[str]:
    raw_tokens = [t.strip() for t in re.split(r"[,;/|()\[\]\s]+", query.strip()) if t.strip()]
    out: list[str] = []
    for tok in raw_tokens:
        if tok not in out:
            out.append(tok)
        if len(tok) >= 3 and re.search(r"[가-힣]", tok):
            stem = _KO_PARTICLE_RE.sub("", tok)
            if len(stem) >= 2 and stem != tok and stem not in out:
                out.append(stem)
    return out


def _build_snippet(text: str, tokens: list[str], max_len: int = 380) -> str:
    if not text:
        return ""
    flat = re.sub(r"\s+", " ", text).strip()
    if len(flat) <= max_len:
        return flat
    best_pos = -1
    flat_low = flat.lower()
    for tok in sorted(tokens, key=len, reverse=True):
        pos = flat_low.find(tok.lower())
        if pos >= 0:
            best_pos = pos
            break
    if best_pos < 0:
        for tok in sorted(tokens, key=len, reverse=True):
            if len(tok) >= 2:
                m = re.search(r"\s*".join(re.escape(ch) for ch in tok), flat, re.I)
                if m:
                    best_pos = m.start()
                    break
    if best_pos < 0:
        return flat[:max_len].rstrip() + "..."
    start = max(0, best_pos - 120)
    end = min(len(flat), start + max_len)
    if end - start < max_len:
        start = max(0, end - max_len)
    snip = flat[start:end].strip()
    if start > 0:
        snip = "..." + snip
    if end < len(flat):
        snip = snip + "..."
    return snip


class GuidesHubEngine:
    """Thread-safe, zero-dependency, lazy-loading query engine for all official KIPO guides."""

    def __init__(self, guides_dir: str | Path | None = None) -> None:
        self.guides_dir = Path(guides_dir) if guides_dir is not None else resolve_default_guides_dir()
        self._lock = threading.RLock()
        self._meta: dict[str, Any] | None = None
        self._tocs: dict[str, dict[str, Any]] = {}
        self._sections: dict[tuple[str, str], dict[str, Any]] = {}
        self._domain_chunks: dict[str, list[dict[str, Any]]] = {}
        self._design_articles: dict[str, Any] | None = None
        self._tm_cross: dict[str, Any] | None = None
        self._tm_class_notes: dict[str, Any] | None = None
        self._tm_criteria: dict[str, Any] | None = None
        self._tm_criteria_by_sg: dict[str, list[dict[str, Any]]] | None = None
        self._tm_service: dict[str, Any] | None = None
        self._tm_examples_cache: dict[str, dict[str, Any]] = {}

    def _require_ready(self) -> None:
        if not (self.guides_dir / "meta.json").exists():
            raise FileNotFoundError(
                f"Local data_guides/ not built yet (missing meta.json at {self.guides_dir}). "
                "Run: python -B kipo_guides.py download && python -B kipo_guides.py build"
            )

    def _read_json(self, rel_path: str) -> Any:
        self._require_ready()
        return json.loads((self.guides_dir / rel_path).read_text(encoding="utf-8"))

    def _load_meta(self) -> dict[str, Any]:
        with self._lock:
            if self._meta is None:
                self._meta = self._read_json("meta.json")
            return self._meta

    def _load_toc(self, doc_id: str) -> dict[str, Any]:
        with self._lock:
            if doc_id not in self._tocs:
                p = self.guides_dir / "docs" / doc_id / "toc.json"
                if not p.exists():
                    raise KeyError(f"Unknown doc_id: {doc_id!r}")
                self._tocs[doc_id] = json.loads(p.read_text(encoding="utf-8"))
            return self._tocs[doc_id]

    def _load_section(self, doc_id: str, section_id: str) -> dict[str, Any]:
        key = (doc_id, section_id)
        with self._lock:
            if key not in self._sections:
                p = self.guides_dir / "docs" / doc_id / "sections" / f"{section_id}.json"
                if not p.exists():
                    raise KeyError(f"Section {section_id!r} not found in doc {doc_id!r}")
                self._sections[key] = json.loads(p.read_text(encoding="utf-8"))
            return self._sections[key]

    def _load_domain_chunks(self, domain: str) -> list[dict[str, Any]]:
        d = domain.strip().lower()
        with self._lock:
            if d not in self._domain_chunks:
                p = self.guides_dir / "search_chunks" / f"{d}.jsonl"
                chunks: list[dict[str, Any]] = []
                if p.exists():
                    with p.open("r", encoding="utf-8") as f:
                        for line in f:
                            line = line.strip()
                            if not line:
                                continue
                            obj = json.loads(line)
                            obj["_ntitle"] = normalize_text(obj.get("title", ""))
                            obj["_ntext"] = normalize_text(obj.get("text", ""))
                            chunks.append(obj)
                self._domain_chunks[d] = chunks
            return self._domain_chunks[d]

    def _load_design_articles(self) -> dict[str, Any]:
        with self._lock:
            if self._design_articles is None:
                latest_path = self.guides_dir / "design_articles" / "articles_latest.json"
                rel = "design_articles/articles_latest.json" if latest_path.exists() else "design_articles/articles_2026.json"
                self._design_articles = self._read_json(rel)
            return self._design_articles

    def _indexed_doc_ids(self) -> set[str]:
        try:
            meta = self._load_meta()
            return {str(d.get("doc_id", "")) for d in meta.get("documents", [])}
        except Exception:
            return set()

    def _load_tm_special(self) -> None:
        with self._lock:
            if self._tm_cross is None:
                self._tm_cross = self._read_json("trademark_special/similar_cross_class.json")
            if self._tm_class_notes is None:
                self._tm_class_notes = self._read_json("trademark_special/similar_class_notes.json")
            if self._tm_criteria is None or self._tm_criteria_by_sg is None:
                raw = self._read_json("trademark_special/similar_group_criteria.json")
                by_sg: dict[str, list[dict[str, Any]]] = {}
                for blk in raw.get("blocks", []):
                    for code in blk.get("similar_groups") or [blk.get("similar_group", "")]:
                        cu = str(code).strip().upper()
                        if cu:
                            by_sg.setdefault(cu, []).append(blk)
                self._tm_criteria = raw
                self._tm_criteria_by_sg = by_sg
            if self._tm_service is None:
                svc_path = self.guides_dir / "trademark_special" / "service_group_guides.json"
                self._tm_service = json.loads(svc_path.read_text(encoding="utf-8")) if svc_path.exists() else {"guides": {}}

    def _load_tm_examples(self, class_no: str) -> dict[str, Any]:
        cno = normalize_class_no(class_no)
        with self._lock:
            if cno not in self._tm_examples_cache:
                p = self.guides_dir / "trademark_special" / "similar_examples" / f"class_{cno}.json"
                self._tm_examples_cache[cno] = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
            return self._tm_examples_cache[cno]

    # =========================================================================
    # Public API
    # =========================================================================

    def list_docs(self, domain: str | None = None) -> dict[str, Any]:
        meta = self._load_meta()
        docs = meta.get("documents", [])
        if domain:
            d = domain.strip().lower()
            docs = [x for x in docs if x.get("domain") == d]
        return {
            "built_at_kst": meta.get("built_at_kst"),
            "domain_filter": domain.strip().lower() if domain else None,
            "total_documents": len(docs),
            "by_domain": meta.get("by_domain"),
            "documents": docs,
        }

    def get_toc(self, doc_id: str, filter_keyword: str | None = None) -> dict[str, Any]:
        toc = self._load_toc(doc_id.strip())
        secs = toc.get("sections", [])
        if filter_keyword:
            fn = normalize_text(filter_keyword)
            secs = [
                s
                for s in secs
                if fn in normalize_text(s.get("title", "")) or fn in normalize_text(s.get("hierarchy", ""))
            ]
        return {
            "doc_id": toc["doc_id"],
            "domain": toc["domain"],
            "title": toc["title"],
            "edition": toc["edition"],
            "extraction_method": toc.get("extraction_method"),
            "total_pages": toc.get("total_pages"),
            "section_count": len(secs),
            "sections": secs,
        }

    def search_guides(
        self,
        query: str,
        domains: list[str] | None = None,
        doc_ids: list[str] | None = None,
        limit: int = 12,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        tokens = _tokenize_query(query)
        if not tokens:
            return {"query": query, "count": 0, "total_matches": 0, "elapsed_ms": 0.0, "results": []}

        meta = self._load_meta()
        doc_id_set = {x.strip() for x in doc_ids if x.strip()} if doc_ids else None
        if domains:
            target_domains = [d.strip().lower() for d in domains if d.strip().lower() in VALID_DOMAINS]
        elif doc_id_set:
            doc_dom_map = {d["doc_id"]: d["domain"] for d in meta.get("documents", [])}
            target_domains = sorted({doc_dom_map[did] for did in doc_id_set if did in doc_dom_map})
        else:
            target_domains = list(VALID_DOMAINS)

        norm_q = normalize_text(query)
        uniq_nt: list[str] = []
        for t in tokens:
            nt = normalize_text(t)
            if nt and nt not in uniq_nt:
                uniq_nt.append(nt)

        scored: list[tuple[float, dict[str, Any]]] = []
        for dom in target_domains:
            for ch in self._load_domain_chunks(dom):
                if doc_id_set and ch["doc_id"] not in doc_id_set:
                    continue
                ntitle = ch["_ntitle"]
                ntext = ch["_ntext"]
                matched = 0
                score = 0.0
                for nt in uniq_nt:
                    in_t = nt in ntitle
                    in_x = nt in ntext
                    if in_t or in_x:
                        matched += 1
                        w = 1.0 + min(len(nt), 8) * 0.25
                        if in_t:
                            score += 6.0 * w
                        if in_x:
                            score += (2.5 + 0.6 * min(ntext.count(nt), 8)) * w
                if matched == 0:
                    continue
                cov = matched / len(uniq_nt)
                score *= 0.4 + 1.6 * (cov ** 1.5)
                if len(norm_q) >= 3 and norm_q in ntext:
                    score += 25.0
                if len(norm_q) >= 3 and norm_q in ntitle:
                    score += 35.0
                if cov >= 0.6 and ch["doc_id"].endswith(("_notice", "_rules")):
                    score += 5.0
                scored.append((score, ch))

        scored.sort(key=lambda x: x[0], reverse=True)
        top = scored[: max(1, min(limit, 50))]

        results: list[dict[str, Any]] = []
        for sc, ch in top:
            did = ch["doc_id"]
            sid = ch["section_id"]
            if did in ("tm_similar_criteria", "tm_service_guide") and ch.get("similar_group"):
                hint = f"kipo_ip_tm_group_guide(similar_group='{ch['similar_group']}')"
            else:
                hint = f"kipo_ip_get_section(doc_id='{did}', ref='{sid}')"
            results.append(
                {
                    "doc_id": did,
                    "domain": ch["domain"],
                    "section_id": sid,
                    "title": ch["title"],
                    "hierarchy": ch.get("hierarchy", ""),
                    "citation": ch["citation"],
                    "pdf_pages": ch.get("pdf_pages", []),
                    "score": round(sc, 2),
                    "snippet": _build_snippet(ch["text"], tokens),
                    "followup_hint": hint,
                }
            )

        return {
            "query": query,
            "domains_searched": target_domains,
            "doc_ids_filter": sorted(doc_id_set) if doc_id_set else None,
            "total_matches": len(scored),
            "count": len(results),
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "results": results,
        }

    def get_section(
        self,
        doc_id: str,
        ref: str,
        pdf_page: int | None = None,
        max_chars: int = 16000,
    ) -> dict[str, Any]:
        did = doc_id.strip()
        r = ref.strip()
        toc = self._load_toc(did)
        secs = toc.get("sections", [])

        # Special handling for tm_exam 5-6 digit page code (e.g. '60213')
        if did == "tm_exam" and re.fullmatch(r"\d{5,6}", r):
            ch_id = r[:-2]
            sec = self._load_section(did, ch_id)
            match_p = next((p for p in sec.get("pages", []) if p.get("code") == r), None)
            if match_p:
                return self._finalize_section(
                    {
                        "doc_id": did,
                        "domain": toc["domain"],
                        "section_id": r,
                        "chapter_id": ch_id,
                        "title": sec["title"],
                        "hierarchy": sec["hierarchy"],
                        "extraction_method": toc.get("extraction_method"),
                        "citation": f"상표심사기준(2025.12.10.) {sec['hierarchy']}, 기준쪽 {r}, PDF p.{match_p['pdf_page']}",
                        "pdf_pages": [match_p["pdf_page"]],
                        "text": match_p["text"],
                    },
                    max_chars,
                )

        # Match exact section_id, numeric article ('6' -> '제6조'), Q-case ('Q.1' -> 'q01'), PDF page number, or title substring
        r_norm = normalize_text(r)
        if re.fullmatch(r"\d+", r_norm):
            art_norm = f"제{r_norm}조"
        else:
            art_norm = r_norm
        m_q = re.fullmatch(r"q\.?(\d{1,2})", r_norm)
        q_norm = f"q{int(m_q.group(1)):02d}" if m_q else ""

        target_sid = None
        for s in secs:
            sid_norm = normalize_text(s["section_id"])
            if s["section_id"] == r or sid_norm in (r_norm, art_norm) or (q_norm and sid_norm == q_norm):
                target_sid = s["section_id"]
                break
        # Explicit PDF page reference ('p.4', 'p4') MUST take precedence over title substring match ('p.49~60')!
        if target_sid is None and re.fullmatch(r"p\.?(\d+)", r, re.I):
            pnum = int(re.sub(r"[^0-9]", "", r))
            matching_secs = [
                s for s in secs if s.get("pdf_page_start", 0) <= pnum <= s.get("pdf_page_end", 0)
            ]
            if len(matching_secs) > 1:
                # Spread PDF page split across two adjacent sections (e.g. left half Q02, right half Q03)
                parts_txt: list[str] = []
                hiers: list[str] = []
                any_ocr = False
                for ms in matching_secs:
                    msec = self._load_section(did, ms["section_id"])
                    hits = [p for p in msec.get("pages", []) if p.get("pdf_page") == pnum]
                    if hits:
                        hiers.append(msec["hierarchy"])
                        for hp in hits:
                            side = hp.get("spread_side")
                            lbl = f"[PDF p.{pnum} ({'좌' if side == 'L' else '우'})]\n" if side in ("L", "R") else ""
                            parts_txt.append(f"{lbl}{hp['text']}")
                            if hp.get("ocr"):
                                any_ocr = True
                if parts_txt:
                    em = str(toc.get("extraction_method", ""))
                    is_ocr = any_ocr or ("windows_korean_ocr" in em and "partial_winocr" not in em)
                    ocr_tag = " [WinOCR]" if is_ocr else ""
                    hier_joined = " / ".join(hiers)
                    cit = f"{toc['title']}({toc['edition']}) {hier_joined}, PDF p.{pnum}{ocr_tag}"
                    return self._finalize_section(
                        {
                            "doc_id": did,
                            "domain": toc["domain"],
                            "section_id": matching_secs[0]["section_id"],
                            "title": matching_secs[0]["title"],
                            "hierarchy": hier_joined,
                            "extraction_method": toc.get("extraction_method"),
                            "citation": cit,
                            "pdf_pages": [pnum],
                            "text": "\n\n".join(parts_txt),
                        },
                        max_chars,
                    )
            if matching_secs:
                target_sid = matching_secs[0]["section_id"]
                pdf_page = pnum
        if target_sid is None:
            for s in secs:
                if art_norm and (
                    art_norm in normalize_text(s.get("title", "")) or art_norm in normalize_text(s.get("hierarchy", ""))
                ):
                    target_sid = s["section_id"]
                    break

        if target_sid is None:
            raise KeyError(
                f"Reference {ref!r} not found in {did!r}. Call kipo_ip_get_toc('{did}') to inspect available section_ids."
            )

        sec = self._load_section(did, target_sid)
        text = sec.get("text", "")
        cit = sec.get("citation", "")
        pdf_pages = list(range(sec.get("pdf_page_start", 1), sec.get("pdf_page_end", 1) + 1))

        if pdf_page is not None and sec.get("pages"):
            hit_pages = [p for p in sec["pages"] if p.get("pdf_page") == pdf_page]
            if hit_pages:
                if len(hit_pages) == 1:
                    text = hit_pages[0]["text"]
                else:
                    text = "\n\n".join(
                        (
                            f"[PDF p.{pdf_page} ({'좌' if p.get('spread_side') == 'L' else '우'})]\n{p['text']}"
                            if p.get("spread_side") in ("L", "R")
                            else p["text"]
                        )
                        for p in hit_pages
                    )
                pdf_pages = [pdf_page]
                em = str(toc.get("extraction_method", ""))
                is_ocr = any(bool(p.get("ocr")) for p in hit_pages) or (
                    "windows_korean_ocr" in em and "partial_winocr" not in em
                )
                ocr_tag = " [WinOCR]" if is_ocr else ""
                cit = f"{toc['title']}({toc['edition']}) {sec['hierarchy']}, PDF p.{pdf_page}{ocr_tag}"

        return self._finalize_section(
            {
                "doc_id": did,
                "domain": toc["domain"],
                "section_id": target_sid,
                "title": sec["title"],
                "hierarchy": sec["hierarchy"],
                "extraction_method": toc.get("extraction_method"),
                "citation": cit,
                "pdf_pages": pdf_pages,
                "text": text,
            },
            max_chars,
        )

    def _finalize_section(self, payload: dict[str, Any], max_chars: int) -> dict[str, Any]:
        txt = payload.get("text", "")
        total = len(txt)
        if max_chars > 0 and total > max_chars:
            payload["text"] = txt[:max_chars].rstrip() + f"\n\n... [truncated: showing {max_chars}/{total} chars]"
            payload["truncated"] = True
        else:
            payload["truncated"] = False
        payload["total_chars"] = total
        return payload

    def search_design_articles(
        self,
        query: str,
        class_no: str | None = None,
        limit: int = 25,
    ) -> dict[str, Any]:
        data = self._load_design_articles()
        cno = normalize_class_no(class_no) if class_no else None
        nq = normalize_text(query)
        tokens = [normalize_text(t) for t in _tokenize_query(query) if normalize_text(t)]

        exact_matches: list[dict[str, Any]] = []
        scored: list[tuple[float, dict[str, Any]]] = []
        for a in data.get("articles", []):
            if cno and a["class_no"] != cno:
                continue
            nko = normalize_text(a["ko_name"])
            nen = normalize_text(a.get("en_name", ""))
            if nq == nko or (nq and nq == nen):
                exact_matches.append(a)
                scored.append((100.0, a))
                continue
            sc = 0.0
            if nq and (nq in nko or nq in nen):
                sc += 30.0 + (10.0 if nko.startswith(nq) else 0.0)
            else:
                hits = sum(1 for t in tokens if t in nko or t in nen)
                if hits:
                    sc += 15.0 * (hits / max(1, len(tokens)))
            if sc > 0:
                scored.append((sc, a))

        scored.sort(key=lambda x: (-x[0], len(x[1]["ko_name"]), x[1]["class_no"]))
        top = [x[1] for x in scored[: max(1, min(limit, 100))]]
        out: dict[str, Any] = {
            "document": data["document"],
            "edition": data["edition"],
            "query": query,
            "class_filter": cno,
            "exact_match_found": len(exact_matches) > 0,
            "exact_matches": exact_matches[:10],
            "total_matches": len(scored),
            "count": len(top),
            "results": top,
        }
        if "2026" in str(data.get("edition", "")) and "design_articles_2027_reason" in self._indexed_doc_ids():
            out["revision_notice"] = (
                "2027.1.1 시행 지식재산처고시 제2026-23호(로카르노 제16판) 개정이 공고되었습니다. "
                "개정 취지는 doc_id='design_articles_2027_reason'으로 조회할 수 있으며, "
                "간행물 클린 PDF가 게시되면 `kipo_guides.py download`가 최신판으로 자동 갱신합니다."
            )
        return out

    def get_tm_group_guide(
        self,
        similar_group: str,
        class_no: str | None = None,
        include_examples: bool = False,
        examples_limit: int = 50,
    ) -> dict[str, Any]:
        self._load_tm_special()
        sg = similar_group.strip().upper()
        cno = normalize_class_no(class_no) if class_no else None

        cross = (self._tm_cross or {}).get("groups", {}).get(sg)
        crit_list = (self._tm_criteria_by_sg or {}).get(sg, [])
        if cno:
            crit_list = [b for b in crit_list if b["class_no"] == cno]

        crit_out: list[dict[str, Any]] = []
        citations: list[str] = []
        if cross:
            cl_s = ", ".join(f"{int(c)}류" for c in cross.get("classes", []))
            fp = cross["entries"][0]["pdf_page"] if cross.get("entries") else ""
            ed_label = (self._tm_cross or {}).get("edition") or "니스 제13판, 예규 제6호"
            citations.append(f"유사상품 심사기준({ed_label}) 별표 1 {sg} ({cl_s}), PDF p.{fp}")
        for blk in crit_list:
            item = dict(blk)
            if include_examples:
                ex_map = self._load_tm_examples(blk["class_no"])
                ex_key = blk["key"].split("/", 1)[1] if "/" in blk.get("key", "") else sg
                ex_all = (ex_map.get(ex_key) or ex_map.get(sg) or {}).get("included_examples", [])
                item["included_examples"] = ex_all[: max(1, examples_limit)]
                item["included_examples_truncated"] = len(ex_all) > len(item["included_examples"])
            crit_out.append(item)
            if blk.get("citation"):
                citations.append(blk["citation"])

        svc_raw = (self._tm_service or {}).get("guides", {}).get(sg)
        svc_out = None
        if svc_raw:
            svc_out = {k: svc_raw.get(k) for k in (
                "similar_group", "entry_no", "class_no", "representative_names",
                "definition", "trade_practice", "main_providers", "main_consumers",
                "representative_companies", "pdf_pages", "citation",
            )}
            if svc_out.get("citation"):
                citations.append(svc_out["citation"])

        res_payload: dict[str, Any] = {
            "found": bool(cross or crit_out or svc_out),
            "similar_group": sg,
            "class_no": cno,
            "cross_class_mapping": cross,
            "group_criteria": crit_out,
            "service_guide": svc_out,
            "citations": citations,
        }
        if "tm_similar_criteria_2027_rules" in self._indexed_doc_ids():
            res_payload["latest_rules_notice"] = (
                "2027.1.1 시행 개정 총칙(지식재산처 예규 제9호, 2026.12.24. 일부개정)은 "
                "doc_id='tm_similar_criteria_2027_rules'로 원문 조회할 수 있습니다."
            )
        return res_payload

    def get_tm_class_notes(self, class_no: str) -> dict[str, Any]:
        self._load_tm_special()
        cno = normalize_class_no(class_no)
        all_notes = (self._tm_class_notes or {}).get("classes", {})
        if cno not in all_notes:
            raise ValueError(f"Unknown NICE class: {class_no!r} (expected 01..45)")
        return all_notes[cno]
