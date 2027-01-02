"""Self-contained smoke tests for the code-only public kipo-guides-mcp repository.

Runs with zero network access and zero redistributed KIPO document text, using a
synthetic temporary fixture to validate GuidesHubEngine and the 7-tool stdio MCP server.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from kipo_guides.downloader import (  # noqa: E402
    STATIC_SOURCES,
    _origin_method_for_url,
    _parse_law_go_kr_byl_items,
    parse_latest_content_edition,
)
from kipo_guides.engine import VALID_DOMAINS, GuidesHubEngine  # noqa: E402
from kipo_guides.parsers import (  # noqa: E402
    _build_sections_copyright_ai_cases,
    _build_sections_copyright_guide,
    _build_sections_patent_tech_guide,
    _extract_page_char_sorted,
    _split_statutory_articles,
)


def _write_json(path: Path, obj: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def _build_synthetic_fixture(root: Path) -> None:
    _write_json(
        root / "meta.json",
        {
            "built_at_kst": "2026-01-01T00:00:00+09:00",
            "format": "kipo-official-guides-hub-v1",
            "total_documents": 1,
            "total_chunks": 1,
            "by_domain": {"patent": {"chunks": 1, "size_mb": 0.01}},
            "documents": [
                {
                    "doc_id": "sample_doc",
                    "domain": "patent",
                    "title": "합성 테스트 기준",
                    "edition": "2026 테스트판",
                    "format": "pdf",
                    "extraction_method": "windows_korean_ocr_partial_winocr",
                    "total_pages": 2,
                    "section_count": 1,
                    "chunk_count": 1,
                }
            ],
        },
    )
    _write_json(
        root / "docs" / "sample_doc" / "toc.json",
        {
            "doc_id": "sample_doc",
            "domain": "patent",
            "title": "합성 테스트 기준",
            "edition": "2026 테스트판",
            "extraction_method": "windows_korean_ocr_partial_winocr",
            "total_pages": 2,
            "sections": [
                {
                    "section_id": "S001",
                    "title": "제1장 진보성 판단",
                    "hierarchy": "제1부 > 제1장 진보성 판단",
                    "pdf_page_start": 1,
                    "pdf_page_end": 2,
                }
            ],
        },
    )
    _write_json(
        root / "docs" / "sample_doc" / "sections" / "S001.json",
        {
            "section_id": "S001",
            "title": "제1장 진보성 판단",
            "hierarchy": "제1부 > 제1장 진보성 판단",
            "pdf_page_start": 1,
            "pdf_page_end": 2,
            "citation": "합성 테스트 기준(2026 테스트판) 제1부 > 제1장 진보성 판단, PDF p.1~2 [WinOCR]",
            "text": "선행발명의 결합 동기와 통상의 기술자 수준을 종합 검토한다.",
            "pages": [
                {"pdf_page": 1, "text": "선행발명의 결합 동기를 검토한다.", "ocr": True},
                {"pdf_page": 2, "text": "효과 현저성 기준을 검토한다.", "ocr": False},
            ],
        },
    )
    chunks_path = root / "search_chunks" / "patent.jsonl"
    chunks_path.parent.mkdir(parents=True, exist_ok=True)
    chunks_path.write_text(
        json.dumps(
            {
                "doc_id": "sample_doc",
                "domain": "patent",
                "section_id": "S001",
                "title": "제1장 진보성 판단",
                "hierarchy": "제1부 > 제1장 진보성 판단",
                "citation": "합성 테스트 기준(2026 테스트판) 제1부 > 제1장 진보성 판단, PDF p.1~2 [WinOCR]",
                "pdf_pages": [1, 2],
                "text": "선행발명의 결합 동기와 통상의 기술자 수준을 종합 검토한다.",
            },
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    _write_json(
        root / "design_articles" / "articles_2026.json",
        {
            "document": "디자인 물품류별 물품목록 (테스트)",
            "edition": "2026 테스트",
            "articles": [
                {
                    "class_no": "01",
                    "subgroup": "01-01",
                    "ko_name": "아이스크림",
                    "en_name": "Ice cream",
                    "pdf_page": 10,
                }
            ],
        },
    )
    _write_json(
        root / "trademark_special" / "similar_cross_class.json",
        {
            "groups": {
                "G390802": {
                    "classes": ["09", "42"],
                    "entries": [{"class_no": "09", "pdf_page": 43}],
                }
            }
        },
    )
    _write_json(
        root / "trademark_special" / "similar_class_notes.json",
        {
            "classes": {
                "09": {
                    "class_no": "09",
                    "title": "과학·소프트웨어 기기 (테스트)",
                    "group_mappings": [{"code": "G390802", "old_codes": []}],
                }
            }
        },
    )
    _write_json(
        root / "trademark_special" / "similar_group_criteria.json",
        {
            "blocks": [
                {
                    "key": "09/G390802",
                    "class_no": "09",
                    "similar_group": "G390802",
                    "similar_groups": ["G390802"],
                    "citation": "유사상품 심사기준 테스트 09류 G390802",
                }
            ]
        },
    )
    _write_json(
        root / "trademark_special" / "service_group_guides.json",
        {
            "guides": {
                "S0201": {
                    "similar_group": "S0201",
                    "entry_no": "1",
                    "class_no": "36",
                    "representative_names": ["금융업"],
                    "definition": "금융 서비스 테스트 정의",
                    "trade_practice": "거래실정 테스트",
                    "main_providers": "은행",
                    "main_consumers": "일반 소비자",
                    "representative_companies": "예시 은행",
                    "pdf_pages": [14],
                    "citation": "서비스업 유사군코드 해설서 테스트 S0201",
                }
            }
        },
    )


class TestPublicCodeOnlyRepo(unittest.TestCase):
    def test_no_redistributed_kipo_data_in_repo(self) -> None:
        gitignore = (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("raw_sources/", gitignore)
        self.assertIn("data_guides/", gitignore)
        # In a fresh public checkout (before user runs local build), neither data dir should be tracked.
        if (PROJECT_ROOT / ".git").exists():
            tracked = subprocess.check_output(
                ["git", "-C", str(PROJECT_ROOT), "ls-files"],
                text=True,
                encoding="utf-8",
            ).splitlines()
            bad = [f for f in tracked if f.startswith(("data_guides/", "raw_sources/"))]
            self.assertEqual(bad, [], f"KIPO data must never be tracked in public repo: {bad}")

    def test_source_catalog_integrity(self) -> None:
        self.assertGreaterEqual(len(STATIC_SOURCES), 56)
        self.assertIn("copyright", VALID_DOMAINS)
        by_id = {s.doc_id: s for s in STATIC_SOURCES}
        for required_doc in (
            "tm_similar_criteria_2027_rules",
            "tm_goods_notice_2027",
            "design_articles_2027_reason",
            "fee_rules_20261228",
            "fee_rules_20270101",
            "fee_rules_20270316",
            "patent_rules",
            "patent_forms",
            "copyright_ai_cases",
            "copyright_ai_fairuse",
            "copyright_ai_registration",
            "copyright_ai_dispute",
            "copyright_ai_guide",
        ):
            self.assertIn(required_doc, by_id)
        for fee_id in ("fee_rules_20261228", "fee_rules_20270101", "fee_rules_20270316"):
            self.assertNotIn("현행", by_id[fee_id].title)
            self.assertNotIn("현행", by_id[fee_id].edition)
        domains = {s.domain for s in STATIC_SOURCES}
        for dom in ("patent", "design", "trademark", "common", "copyright"):
            self.assertIn(dom, domains)
        allowed_prefixes = (
            "https://www.moip.go.kr/",
            "https://www.law.go.kr/",
            "https://www.copyright.or.kr/",
        )
        for s in STATIC_SOURCES:
            self.assertTrue(
                s.source_page_url.startswith(allowed_prefixes),
                f"Invalid source_page_url for {s.doc_id}: {s.source_page_url}",
            )
            if s.download_url is not None:
                self.assertTrue(
                    s.download_url.startswith(allowed_prefixes),
                    f"Invalid download_url for {s.doc_id}: {s.download_url}",
                )
        self.assertEqual(
            _origin_method_for_url("https://www.copyright.or.kr/information-materials/publication/research-report/download.do?brdctsno=56352&brdctsfileno=28780"),
            "downloaded_copyright_or_kr",
        )

    def test_law_go_kr_byl_html_parser_skips_future_preview(self) -> None:
        sample_html = '''
        <ul>
          <li>
            <a id="byl101"></a>
            <span class="pcf_cover">[별표 5] 특허료, 등록료 및 수수료의 감경</span>
            <a href="/LSW/flDownload.do?flSeq=101"><img alt="한글파일 다운로드"/></a>
            <a href="/LSW/flDownload.do?flSeq=102"><img alt="PDF 다운로드"/></a>
          </li>
          <li>
            <a id="byl102"></a>
            <span class="pcf_cover on">[별표 5] 장래 시행 예정본</span>
            <a href="/LSW/flDownload.do?flSeq=103"><img alt="한글파일 다운로드"/></a>
          </li>
          <li>
            <a id="byl201"></a>
            <span class="pcf_cover">[별지 제9호서식] 보정서</span>
            <a href="/LSW/flDownload.do?flSeq=201"><img alt="한글파일 다운로드"/></a>
          </li>
        </ul>
        '''
        items = _parse_law_go_kr_byl_items(sample_html)
        self.assertEqual([i["byl_seq"] for i in items], ["101", "201"])
        self.assertEqual(items[0]["kind"], "table")
        self.assertEqual(items[0]["hwp_url"], "https://www.law.go.kr/LSW/flDownload.do?flSeq=101")
        self.assertEqual(items[0]["pdf_url"], "https://www.law.go.kr/LSW/flDownload.do?flSeq=102")
        self.assertEqual(items[1]["kind"], "form")

    def test_statutory_parser_law_prefixed_annex_and_form(self) -> None:
        sample = (
            "제1조(목적) 테스트 목적.\n"
            "부칙 <총리령 제2182호, 2026. 12. 22.>\n"
            "제1조(시행일) 2027년 1월 1일부터 시행한다.\n"
            "■ 테스트 규칙 [별표 5] <개정 2026. 12. 22.>\n"
            "수수료 감경 표\n"
            "1. 개인 | 100분의 85\n"
            "■ 테스트 규칙 [별지 제9호서식] <개정 2025. 10. 1.>\n"
            "특허로(www.patent.go.kr)에서 온라인으로 제출 가능합니다.\n"
            "보정서\n"
            "※ 기재요령\n"
        )
        secs = _split_statutory_articles(sample)
        by_id = {s["article_no"]: s for s in secs}
        self.assertIn("부칙", by_id)
        self.assertIn("별표5", by_id)
        self.assertIn("별지제9호서식", by_id)
        self.assertNotIn("별표 5", by_id["부칙"]["text"])
        self.assertIn("수수료 감경 표", by_id["별표5"]["title"])
        self.assertIn("보정서", by_id["별지제9호서식"]["title"])

    def test_char_sorted_pdf_extractor_restores_detached_article_numbers(self) -> None:
        # Simulate Microsoft: Print To PDF emitting Hangul glyphs before digits/parens on the same visual line
        class _FakePage:
            def get_text(self, mode: str = "text") -> object:
                assert mode == "rawdict"
                # Visual line y=100..110: "특허법 제79조(특허료)" emitted out of order in PDF stream
                hangul_chars = [
                    ("특", 10.0, 20.0), ("허", 20.0, 30.0), ("법", 30.0, 40.0),
                    ("제", 44.0, 54.0), ("조", 68.0, 78.0),
                    ("특", 83.0, 93.0), ("허", 93.0, 103.0), ("료", 103.0, 113.0),
                ]
                digit_punct_chars = [
                    ("7", 54.0, 61.0), ("9", 61.0, 68.0),
                    ("(", 78.0, 83.0), (")", 113.0, 118.0),
                ]

                def _to_chars(seq: list[tuple[str, float, float]]) -> list[dict[str, object]]:
                    return [{"c": c, "bbox": (x0, 100.0, x1, 110.0)} for c, x0, x1 in seq]

                return {
                    "blocks": [
                        {
                            "type": 0,
                            "lines": [
                                {"dir": (1.0, 0.0), "spans": [{"size": 10.0, "chars": _to_chars(hangul_chars)}]},
                                {"dir": (1.0, 0.0), "spans": [{"size": 10.0, "chars": _to_chars(digit_punct_chars)}]},
                            ],
                        }
                    ]
                }

        reconstructed = _extract_page_char_sorted(_FakePage())
        self.assertEqual(reconstructed, "특허법 제79조(특허료)")

    def test_dynamic_edition_parser_upgrades_to_newer_year(self) -> None:
        sample_pub_html = '''
        <h3 class="mtit">유사상품 심사기준(니스13판, 2027)<span>(2027.01)</span></h3>
        <div class="mtitle">
          <p><a href="/ko/kpoContFileDown.do?seq=30&amp;fileNum=27" title="유사상품 심사기준(니스 제13판 2027)PDF 다운로드">유사상품</a></p>
          <p><a href="/ko/kpoContFileDown.do?seq=30&amp;fileNum=25" title="유사상품 심사기준(니스 제13판 기준)PDF 다운로드">구판</a></p>
        </div>
        <h3 class="mtit">디자인 물품류별 물품목록<span>(2027)</span></h3>
        <div class="mtitle">
          <p><a href="/ko/kpoContFileDown.do?seq=30&amp;fileNum=26" title="디자인 물품류별 물품목록(2027년)PDF 다운로드">2027</a></p>
          <p><a href="/ko/kpoContFileDown.do?seq=30&amp;fileNum=24" title="디자인 물품류별 물품목록(2026년)PDF 다운로드">2026</a></p>
        </div>
        '''
        da = parse_latest_content_edition(sample_pub_html, "design_articles_2026")
        self.assertIsNotNone(da)
        assert da is not None
        self.assertEqual(da["year"], "2027")
        self.assertTrue(da["download_url"].endswith("seq=30&fileNum=26"))

        tm = parse_latest_content_edition(sample_pub_html, "tm_similar_criteria")
        self.assertIsNotNone(tm)
        assert tm is not None
        self.assertEqual(tm["year"], "2027")
        self.assertTrue(tm["download_url"].endswith("seq=30&fileNum=27"))

        sample_design_exam_html = '''
        <h3 class="mtit">디자인 심사기준<span>(2027.01.01)</span></h3>
        <div class="mtitle"><span>디자인 심사기준</span>
        <a class="btn" href="/ko/kpoContFileDown.do?seq=8&amp;fileNum=8" title="PDF 다운로드">PDF</a></div>
        '''
        de = parse_latest_content_edition(sample_design_exam_html, "design_exam")
        self.assertIsNotNone(de)
        assert de is not None
        self.assertTrue(de["download_url"].endswith("seq=8&fileNum=8"))
        self.assertIn("2027.01.01", de["edition"])

        sample_tech_guide_html = '''
        <h3 class="mtit">기술분야별 심사실무가이드<span>(2026.12)</span></h3>
        <div class="mtitle"><span>기술분야별 심사실무가이드</span>
        <a class="btn" href="/ko/kpoContFileDown.do?seq=5&amp;fileNum=1" title="PDF 다운로드">PDF</a></div>
        <ul class="list_01">
          <li>제1부. 인공지능 분야</li>
          <li>제15부. 컴퓨터 소프트웨어 분야</li>
          <li>제18부. 이차전지 분야</li>
        </ul>
        '''
        tg = parse_latest_content_edition(sample_tech_guide_html, "patent_tech_guide")
        self.assertIsNotNone(tg)
        assert tg is not None
        self.assertTrue(tg["download_url"].endswith("seq=5&fileNum=1"))
        self.assertIn("2026.12", tg["edition"])
        self.assertIn("제18부 이차전지", tg["edition"])
        self.assertEqual(tg["filename"], "기술분야별_심사실무가이드_202612.pdf")

    def test_patent_tech_guide_part_header_parser_without_bookmarks(self) -> None:
        pages = [
            {"pdf_page": 1, "text": "기술분야별 심사실무가이드\n목차"},
            {"pdf_page": 2, "text": "제1부\n인공지능 분야"},
            {"pdf_page": 3, "text": "1101\n제1부 인공지능 분야 개요"},
            {"pdf_page": 4, "text": "1201\n2. 기재요건\n인공지능 관련 발명 기재요건"},
            {"pdf_page": 5, "text": "제2부\n사물인터넷 분야"},
            {"pdf_page": 6, "text": "2201\n2. 기재요건\nIoT 기재요건"},
            {"pdf_page": 7, "text": "제3부\n바이오 분야"},
            {"pdf_page": 8, "text": "제4부\n식물 분야"},
            {"pdf_page": 9, "text": "제15부\n컴퓨터 소프트웨어 분야"},
            {"pdf_page": 10, "text": "제15부 컴퓨터 소프트웨어 분야\n15201\n2. 기재요건\n컴퓨터프로그램 제품"},
            {"pdf_page": 11, "text": "기타(구 기술분야별 심사기준)\n목 차"},
            {"pdf_page": 12, "text": "기타(구 기술분야별 심사기준)\n17\n제4장 기능성음용수관련발명"},
        ]
        secs = _build_sections_patent_tech_guide(pages)
        hiers = [s["hierarchy"] for s in secs]
        self.assertIn("제1부 인공지능 분야 > 2. 기재요건", hiers)
        self.assertIn("제15부 컴퓨터 소프트웨어 분야 > 2. 기재요건", hiers)
        self.assertIn("기타(구 기술분야별 심사기준) > 제4장 기능성음용수관련발명", hiers)

    def test_copyright_ai_cases_and_guide_section_parsers(self) -> None:
        spread_units = [
            {"pdf_page": 1, "spread_side": "", "text": "생성형 AI 저작권 상담사례집"},
            {"pdf_page": 3, "spread_side": "L", "text": "생성형 AI 저작권 상담사례집"},
            {"pdf_page": 3, "spread_side": "R", "text": "들어가며01\nPART"},
            {"pdf_page": 4, "spread_side": "L", "text": "일러두기 본문"},
            {"pdf_page": 31, "spread_side": "R", "text": "생성형 AI 저작권 상담사례\n05\nPART"},
            {"pdf_page": 32, "spread_side": "L", "text": "Q\n01\nAI로 작성한 원고, 계약 위반일까?\n질의 본문"},
            {"pdf_page": 32, "spread_side": "R", "text": "A\n01\n답변 본문"},
            {"pdf_page": 52, "spread_side": "L", "text": "Q\n18\n학교 과제물 활용?\nQ18 본문"},
            {"pdf_page": 52, "spread_side": "R", "text": "Q\n19\n협업 과정 AI 활용?\nQ19 본문"},
            {"pdf_page": 57, "spread_side": "R", "text": "저작권법률지원센터\n소개06\nPART"},
        ]
        c_secs = _build_sections_copyright_ai_cases(spread_units)
        by_sid = {s["section_id"]: s for s in c_secs}
        self.assertIn("PART01", by_sid)
        self.assertIn("Q01", by_sid)
        self.assertIn("Q18", by_sid)
        self.assertIn("Q19", by_sid)
        self.assertIn("PART06", by_sid)
        self.assertEqual([u["spread_side"] for u in by_sid["Q18"]["pages"]], ["L"])
        self.assertEqual([u["spread_side"] for u in by_sid["Q19"]["pages"]], ["R"])

        guide_pages = [
            {"pdf_page": 1, "text": "안내서 표지"},
            {"pdf_page": 6, "text": "생성형 인공지능\nⅠ"},
            {"pdf_page": 7, "text": "본문 1"},
            {"pdf_page": 12, "text": "공정이용 해설\nⅡ"},
            {"pdf_page": 13, "text": "본문 2"},
            {"pdf_page": 20, "text": "부록"},
            {"pdf_page": 21, "text": "21\n해외 판결\n부록1\n본문"},
            {"pdf_page": 25, "text": "25\n내용\n공정이용 규정이 현장에서 적용될 수 없다는 의견임\n권리자 및 AI 개발사 의견 수렴 결과\n부록2"},
        ]
        g_secs = _build_sections_copyright_guide(guide_pages)
        g_titles = [s["title"] for s in g_secs]
        self.assertIn("Ⅰ. 생성형 인공지능", g_titles)
        self.assertIn("Ⅱ. 공정이용 해설", g_titles)
        self.assertIn("부록1 해외 판결", g_titles)
        self.assertIn("부록2 권리자 및 AI 개발사 의견 수렴 결과", g_titles)

    def test_missing_data_guides_helpful_error(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            eng = GuidesHubEngine(guides_dir=Path(td))
            with self.assertRaises(FileNotFoundError) as ctx:
                eng.list_docs()
            msg = str(ctx.exception)
            self.assertIn("kipo_guides.py download", msg)
            self.assertIn("kipo_guides.py build", msg)

    def test_engine_and_mcp_stdio_with_synthetic_fixture(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            data_dir = Path(td)
            _build_synthetic_fixture(data_dir)
            eng = GuidesHubEngine(guides_dir=data_dir)

            docs = eng.list_docs()
            self.assertEqual(docs["total_documents"], 1)

            toc = eng.get_toc("sample_doc", filter_keyword="진보성")
            self.assertEqual(toc["section_count"], 1)

            sr = eng.search_guides("진보성 결합 동기", domains=["patent"], limit=5)
            self.assertEqual(sr["count"], 1)
            self.assertEqual(sr["results"][0]["doc_id"], "sample_doc")

            p1 = eng.get_section("sample_doc", "p.1")
            self.assertEqual(p1["pdf_pages"], [1])
            self.assertIn("[WinOCR]", p1["citation"])

            p2 = eng.get_section("sample_doc", "p.2")
            self.assertEqual(p2["pdf_pages"], [2])
            self.assertNotIn("[WinOCR]", p2["citation"])

            da = eng.search_design_articles("아이스크림")
            self.assertTrue(da["exact_match_found"])

            tg = eng.get_tm_group_guide("G390802")
            self.assertTrue(tg["found"])
            self.assertEqual(tg["cross_class_mapping"]["classes"], ["09", "42"])

            tc = eng.get_tm_class_notes("09")
            self.assertEqual(tc["class_no"], "09")

            # Verify 2027 revision notices when 2027 docs are present in meta.json
            meta_obj = json.loads((data_dir / "meta.json").read_text(encoding="utf-8"))
            meta_obj["documents"].extend(
                [
                    {"doc_id": "tm_similar_criteria_2027_rules", "domain": "trademark"},
                    {"doc_id": "design_articles_2027_reason", "domain": "design"},
                ]
            )
            _write_json(data_dir / "meta.json", meta_obj)
            eng2 = GuidesHubEngine(guides_dir=data_dir)
            da2 = eng2.search_design_articles("아이스크림")
            self.assertIn("revision_notice", da2)
            self.assertIn("2026-23호", da2["revision_notice"])
            tg2 = eng2.get_tm_group_guide("G390802")
            self.assertIn("latest_rules_notice", tg2)
            self.assertIn("예규 제9호", tg2["latest_rules_notice"])

            # Verify stdio MCP server against synthetic fixture via KIPO_GUIDES_DATA_DIR
            reqs = [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "kipo_ip_list_docs", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "kipo_ip_search", "arguments": {"query": "결합 동기", "domains": ["patent"]}}},
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "kipo_ip_get_section", "arguments": {"doc_id": "sample_doc", "ref": "p.1"}}},
            ]
            env = dict(os.environ)
            env["KIPO_GUIDES_DATA_DIR"] = str(data_dir)
            proc = subprocess.run(
                [sys.executable, "-B", str(PROJECT_ROOT / "kipo_guides.py"), "mcp"],
                input=("\n".join(json.dumps(r, ensure_ascii=False) for r in reqs) + "\n").encode("utf-8"),
                capture_output=True,
                env=env,
                timeout=20,
                check=True,
            )
            lines = [ln for ln in proc.stdout.decode("utf-8").splitlines() if ln.strip()]
            self.assertEqual(len(lines), len(reqs))
            resps = [json.loads(ln) for ln in lines]
            self.assertEqual(resps[0]["result"]["serverInfo"], {"name": "kipo-guides-mcp", "version": "1.3.0"})
            self.assertEqual(len(resps[1]["result"]["tools"]), 7)
            for r in resps[2:]:
                self.assertFalse(r["result"]["isError"], f"MCP tool call failed: {r}")


if __name__ == "__main__":
    unittest.main()
