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

from kipo_guides.downloader import STATIC_SOURCES, parse_latest_content_edition  # noqa: E402
from kipo_guides.engine import GuidesHubEngine  # noqa: E402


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
        self.assertGreaterEqual(len(STATIC_SOURCES), 46)
        doc_ids = {s.doc_id for s in STATIC_SOURCES}
        for required_2027 in (
            "tm_similar_criteria_2027_rules",
            "tm_goods_notice_2027",
            "design_articles_2027_reason",
        ):
            self.assertIn(required_2027, doc_ids)
        domains = {s.domain for s in STATIC_SOURCES}
        for dom in ("patent", "design", "trademark", "common"):
            self.assertIn(dom, domains)
        for s in STATIC_SOURCES:
            self.assertTrue(
                s.source_page_url.startswith("https://www.moip.go.kr/"),
                f"Invalid source_page_url for {s.doc_id}: {s.source_page_url}",
            )
            if s.download_url is not None:
                self.assertTrue(
                    s.download_url.startswith("https://www.moip.go.kr/"),
                    f"Invalid download_url for {s.doc_id}: {s.download_url}",
                )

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
            self.assertEqual(len(resps[1]["result"]["tools"]), 7)
            for r in resps[2:]:
                self.assertFalse(r["result"]["isError"], f"MCP tool call failed: {r}")


if __name__ == "__main__":
    unittest.main()
