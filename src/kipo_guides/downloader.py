"""Official KIPO IP regulations raw-source collector and provenance manifest builder.

Downloads official PDF/HWPX primary guidelines, notices, manuals, and classification
lists from https://www.kipo.go.kr into `raw_sources/<domain>/`, copies existing local
trademark primary PDFs read-only from `~/Downloads/`, verifies file magic bytes
(rejecting HTML error responses), and writes `data_guides/sources_manifest.json`.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import ssl
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_RAW_DIR = PROJECT_ROOT / "raw_sources"
DEFAULT_GUIDES_DIR = PROJECT_ROOT / "data_guides"
KST = timezone(timedelta(hours=9))

BASE_URL = "https://www.kipo.go.kr"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


@dataclass(frozen=True)
class SourceSpec:
    doc_id: str
    domain: str  # patent | design | trademark | common | trial
    title: str
    edition: str
    filename: str
    expected_format: str  # pdf | hwpx
    source_page_url: str
    download_url: str | None = None
    local_downloads_name: str | None = None
    parser_hint: str = "auto"


STATIC_SOURCES: list[SourceSpec] = [
    # --- A. Existing Trademark 4 primary PDFs (copied read-only from ~/Downloads) ---
    SourceSpec(
        doc_id="tm_exam",
        domain="trademark",
        title="상표심사기준",
        edition="2025.12.10. 기준 (지식재산처 상표심사정책과)",
        filename="상표심사기준_20251210.pdf",
        expected_format="pdf",
        source_page_url=f"{BASE_URL}/ko/kpoContentView.do?menuCd=SCD0200155",
        download_url=f"{BASE_URL}/ko/kpoContFileDown.do?seq=7&fileNum=1",
        local_downloads_name="상표심사기준.pdf",
        parser_hint="tm_exam",
    ),
    SourceSpec(
        doc_id="tm_priority_notice",
        domain="trademark",
        title="상표등록출원의 우선심사신청에 관한 고시",
        edition="지식재산처고시 제2025-4호 (2025.10.30. 시행)",
        filename="상표등록출원의_우선심사신청에_관한_고시_제2025-4호.pdf",
        expected_format="pdf",
        source_page_url=f"{BASE_URL}/ko/kpoContentView.do?menuCd=SCD0200243",
        download_url=None,
        local_downloads_name="상표등록출원의 우선심사신청에 관한 고시(지식재산처고시)(제2025-4호)(20251030).pdf",
        parser_hint="statutory_pdf",
    ),
    SourceSpec(
        doc_id="tm_similar_criteria",
        domain="trademark",
        title="유사상품 심사기준 (니스 제13판 기준)",
        edition="지식재산처 예규 제6호 (2026.01.06. 시행 / 2026.03. 발행)",
        filename="유사상품_심사기준_니스제13판_2026.pdf",
        expected_format="pdf",
        source_page_url=f"{BASE_URL}/ko/kpoContentView.do?menuCd=SCD0201119",
        download_url=f"{BASE_URL}/ko/kpoContFileDown.do?seq=30&fileNum=25",
        local_downloads_name="유사상품 심사기준(니스 제13판 기준).pdf",
        parser_hint="tm_similar_criteria",
    ),
    SourceSpec(
        doc_id="tm_service_guide",
        domain="trademark",
        title="서비스업 유사군코드 해설서 [35류~45류]",
        edition="2026.03.03. 대민용",
        filename="서비스업_유사군코드_해설서_20260303.pdf",
        expected_format="pdf",
        source_page_url=f"{BASE_URL}/ko/kpoContentView.do?menuCd=SCD0201119",
        download_url=None,
        local_downloads_name="서비스업 유사군코드 해설서.pdf",
        parser_hint="tm_service_guide",
    ),
    # --- D. Trademark International (Madrid) ---
    SourceSpec(
        doc_id="madrid_rules",
        domain="trademark",
        title="마드리드 국제출원 및 국제상표등록출원 사무취급규정",
        edition="특허청훈령 제1207호",
        filename="마드리드_국제출원_사무취급규정_훈령제1207호.hwpx",
        expected_format="hwpx",
        source_page_url=f"{BASE_URL}/ko/kpoBultnMgmt.do?menuCd=SCD0200628&sysCd=SCD02&pgmId=BUT0000037",
        download_url=f"{BASE_URL}/ko/kpoBultnFileDown.do?ntatcSeq=298&ntatcAtflSeq=1&sysCd=SCD02&aprchId=BUT0000037",
        parser_hint="hwpx_statutory",
    ),
    SourceSpec(
        doc_id="madrid_guide_desc",
        domain="trademark",
        title="마드리드 국제출원 길라잡이 (설명편)",
        edition="지식재산처",
        filename="마드리드_국제출원_길라잡이_설명편.pdf",
        expected_format="pdf",
        source_page_url=f"{BASE_URL}/ko/kpoBultnMgmt.do?menuCd=SCD0200628&sysCd=SCD02&pgmId=BUT0000037",
        download_url=f"{BASE_URL}/ko/kpoBultnFileDown.do?ntatcSeq=297&ntatcAtflSeq=1&sysCd=SCD02&aprchId=BUT0000037",
    ),
    SourceSpec(
        doc_id="madrid_guide_forms",
        domain="trademark",
        title="마드리드 국제출원 길라잡이 (서식편)",
        edition="지식재산처",
        filename="마드리드_국제출원_길라잡이_서식편.pdf",
        expected_format="pdf",
        source_page_url=f"{BASE_URL}/ko/kpoBultnMgmt.do?menuCd=SCD0200628&sysCd=SCD02&pgmId=BUT0000037",
        download_url=f"{BASE_URL}/ko/kpoBultnFileDown.do?ntatcSeq=297&ntatcAtflSeq=2&sysCd=SCD02&aprchId=BUT0000037",
    ),
    SourceSpec(
        doc_id="madrid_goods_guide",
        domain="trademark",
        title="마드리드 시스템에 따른 국제출원의 상품 및 서비스 분류에 대한 심사지침서",
        edition="지식재산처",
        filename="마드리드_국제출원_상품서비스분류_심사지침서.pdf",
        expected_format="pdf",
        source_page_url=f"{BASE_URL}/ko/kpoBultnMgmt.do?menuCd=SCD0200628&sysCd=SCD02&pgmId=BUT0000037",
        download_url=f"{BASE_URL}/ko/kpoBultnFileDown.do?ntatcSeq=296&ntatcAtflSeq=1&sysCd=SCD02&aprchId=BUT0000037",
    ),
    # --- B. Patent & Utility Model ---
    SourceSpec(
        doc_id="patent_exam",
        domain="patent",
        title="특허ㆍ실용신안 심사기준",
        edition="2026.03.12. 기준 (지식재산처)",
        filename="특허_실용신안_심사기준_20260312.pdf",
        expected_format="pdf",
        source_page_url=f"{BASE_URL}/ko/kpoContentView.do?menuCd=SCD0200146",
        download_url=f"{BASE_URL}/ko/kpoContFileDown.do?seq=4&fileNum=1",
    ),
    SourceSpec(
        doc_id="patent_tech_guide",
        domain="patent",
        title="기술분야별 심사실무가이드",
        edition="2026.03. 기준 (제1부 인공지능 ~ 제12부 반도체)",
        filename="기술분야별_심사실무가이드_202603.pdf",
        expected_format="pdf",
        source_page_url=f"{BASE_URL}/ko/kpoContentView.do?menuCd=SCD0200147",
        download_url=f"{BASE_URL}/ko/kpoContFileDown.do?seq=5&fileNum=1",
    ),
    SourceSpec(
        doc_id="patent_priority_notice",
        domain="patent",
        title="특허·실용신안 우선심사의 신청에 관한 고시",
        edition="지식재산처 고시 제2026-20호 전문",
        filename="특허_실용신안_우선심사의_신청에_관한_고시_제2026-20호.hwpx",
        expected_format="hwpx",
        source_page_url=f"{BASE_URL}/ko/kpoBultnMgmt.do?menuCd=SCD0200639&parntMenuCd2=SCD0200280",
        download_url=f"{BASE_URL}/ko/kpoBultnFileDown.do?ntatcSeq=19765&ntatcAtflSeq=1&sysCd=SCD02&aprchId=BUT0000047",
        parser_hint="hwpx_statutory",
    ),
    SourceSpec(
        doc_id="patent_priority_guide",
        domain="patent",
        title="특허 우선심사 신청 가이드",
        edition="지식재산처",
        filename="특허_우선심사_신청_가이드.pdf",
        expected_format="pdf",
        source_page_url=f"{BASE_URL}/ko/kpoContentView.do?menuCd=SCD0200225",
        download_url=f"{BASE_URL}/ko/kpoContFileDown.do?seq=17&fileNum=10",
    ),
    SourceSpec(
        doc_id="patent_priority_green",
        domain="patent",
        title="우선심사 대상 탄소중립 녹색기술 특허분류",
        edition="2025.02.19. 게시",
        filename="우선심사_탄소중립_녹색기술_특허분류.hwpx",
        expected_format="hwpx",
        source_page_url=f"{BASE_URL}/ko/kpoContentView.do?menuCd=SCD0200225",
        download_url=f"{BASE_URL}/ko/kpoContFileDown.do?seq=17&fileNum=2",
        parser_hint="hwpx_general",
    ),
    SourceSpec(
        doc_id="patent_priority_zone",
        domain="patent",
        title="우선심사 특례 적용 특구 지정현황",
        edition="지식재산처",
        filename="우선심사_특례_적용_특구_지정현황.pdf",
        expected_format="pdf",
        source_page_url=f"{BASE_URL}/ko/kpoContentView.do?menuCd=SCD0200225",
        download_url=f"{BASE_URL}/ko/kpoContFileDown.do?seq=17&fileNum=1",
    ),
    SourceSpec(
        doc_id="patent_priority_semi",
        domain="patent",
        title="첨단기술 우선심사 공고문 — 반도체",
        edition="지식재산처 공고",
        filename="첨단기술_우선심사_공고문_반도체.pdf",
        expected_format="pdf",
        source_page_url=f"{BASE_URL}/ko/kpoContentView.do?menuCd=SCD0200225",
        download_url=f"{BASE_URL}/ko/kpoContFileDown.do?seq=17&fileNum=3",
    ),
    SourceSpec(
        doc_id="patent_priority_display",
        domain="patent",
        title="첨단기술 우선심사 공고문 — 디스플레이",
        edition="지식재산처 공고",
        filename="첨단기술_우선심사_공고문_디스플레이.pdf",
        expected_format="pdf",
        source_page_url=f"{BASE_URL}/ko/kpoContentView.do?menuCd=SCD0200225",
        download_url=f"{BASE_URL}/ko/kpoContFileDown.do?seq=17&fileNum=4",
    ),
    SourceSpec(
        doc_id="patent_priority_battery",
        domain="patent",
        title="첨단기술 우선심사 공고문 — 이차전지",
        edition="지식재산처 공고",
        filename="첨단기술_우선심사_공고문_이차전지.pdf",
        expected_format="pdf",
        source_page_url=f"{BASE_URL}/ko/kpoContentView.do?menuCd=SCD0200225",
        download_url=f"{BASE_URL}/ko/kpoContFileDown.do?seq=17&fileNum=5",
    ),
    SourceSpec(
        doc_id="patent_priority_biotech",
        domain="patent",
        title="첨단기술 우선심사 공고문 — 바이오(생명공학)",
        edition="지식재산처 공고",
        filename="첨단기술_우선심사_공고문_바이오생명공학.pdf",
        expected_format="pdf",
        source_page_url=f"{BASE_URL}/ko/kpoContentView.do?menuCd=SCD0200225",
        download_url=f"{BASE_URL}/ko/kpoContFileDown.do?seq=17&fileNum=6",
    ),
    SourceSpec(
        doc_id="patent_priority_healthcare",
        domain="patent",
        title="첨단기술 우선심사 공고문 — 바이오(헬스케어)",
        edition="지식재산처 공고",
        filename="첨단기술_우선심사_공고문_바이오헬스케어.pdf",
        expected_format="pdf",
        source_page_url=f"{BASE_URL}/ko/kpoContentView.do?menuCd=SCD0200225",
        download_url=f"{BASE_URL}/ko/kpoContFileDown.do?seq=17&fileNum=7",
    ),
    SourceSpec(
        doc_id="patent_priority_robot",
        domain="patent",
        title="첨단기술 우선심사 공고문 — 첨단로봇",
        edition="지식재산처 공고",
        filename="첨단기술_우선심사_공고문_첨단로봇.pdf",
        expected_format="pdf",
        source_page_url=f"{BASE_URL}/ko/kpoContentView.do?menuCd=SCD0200225",
        download_url=f"{BASE_URL}/ko/kpoContFileDown.do?seq=17&fileNum=8",
    ),
    SourceSpec(
        doc_id="patent_priority_ai",
        domain="patent",
        title="첨단기술 우선심사 공고문 — 인공지능",
        edition="지식재산처 공고",
        filename="첨단기술_우선심사_공고문_인공지능.pdf",
        expected_format="pdf",
        source_page_url=f"{BASE_URL}/ko/kpoContentView.do?menuCd=SCD0200225",
        download_url=f"{BASE_URL}/ko/kpoContFileDown.do?seq=17&fileNum=9",
    ),
    SourceSpec(
        doc_id="patent_exam_rules",
        domain="patent",
        title="특허·실용신안 심사사무취급규정",
        edition="지식재산처훈령 제54호 (별지포함)",
        filename="특허_실용신안_심사사무취급규정_훈령제54호.hwpx",
        expected_format="hwpx",
        source_page_url=f"{BASE_URL}/ko/kpoBultnMgmt.do?menuCd=SCD0200639&parntMenuCd2=SCD0200280",
        download_url=f"{BASE_URL}/ko/kpoBultnFileDown.do?ntatcSeq=19762&ntatcAtflSeq=1&sysCd=SCD02&aprchId=BUT0000047",
        parser_hint="hwpx_statutory",
    ),
    SourceSpec(
        doc_id="batch_exam_notice",
        domain="common",
        title="특허ㆍ실용신안ㆍ상표ㆍ디자인 일괄심사의 신청에 관한 고시",
        edition="지식재산처고시 제2026-15호",
        filename="일괄심사의_신청에_관한_고시_제2026-15호.pdf",
        expected_format="pdf",
        source_page_url=f"{BASE_URL}/ko/kpoBultnMgmt.do?menuCd=SCD0200639&parntMenuCd2=SCD0200280",
        download_url=f"{BASE_URL}/ko/kpoBultnFileDown.do?ntatcSeq=19742&ntatcAtflSeq=1&sysCd=SCD02&aprchId=BUT0000047",
        parser_hint="statutory_pdf",
    ),
    SourceSpec(
        doc_id="tm_exam_rules",
        domain="trademark",
        title="상표심사사무취급규정",
        edition="지식재산처 훈령 제39호 전문",
        filename="상표심사사무취급규정_훈령제39호.hwpx",
        expected_format="hwpx",
        source_page_url=f"{BASE_URL}/ko/kpoBultnMgmt.do?menuCd=SCD0200639&parntMenuCd2=SCD0200280",
        download_url=f"{BASE_URL}/ko/kpoBultnFileDown.do?ntatcSeq=19743&ntatcAtflSeq=1&sysCd=SCD02&aprchId=BUT0000047",
        parser_hint="hwpx_statutory",
    ),
    SourceSpec(
        doc_id="tm_intl_exam_rules",
        domain="trademark",
        title="국제상표등록출원 심사사무취급규정",
        edition="지식재산처 훈령 제40호 전문",
        filename="국제상표등록출원_심사사무취급규정_훈령제40호.hwpx",
        expected_format="hwpx",
        source_page_url=f"{BASE_URL}/ko/kpoBultnMgmt.do?menuCd=SCD0200639&parntMenuCd2=SCD0200280",
        download_url=f"{BASE_URL}/ko/kpoBultnFileDown.do?ntatcSeq=19743&ntatcAtflSeq=2&sysCd=SCD02&aprchId=BUT0000047",
        parser_hint="hwpx_statutory",
    ),
    SourceSpec(
        doc_id="design_exam_rules",
        domain="design",
        title="디자인심사사무취급규정",
        edition="지식재산처훈령 제42호",
        filename="디자인심사사무취급규정_훈령제42호.hwpx",
        expected_format="hwpx",
        source_page_url=f"{BASE_URL}/ko/kpoBultnMgmt.do?menuCd=SCD0200639&parntMenuCd2=SCD0200280",
        download_url=f"{BASE_URL}/ko/kpoBultnFileDown.do?ntatcSeq=19745&ntatcAtflSeq=1&sysCd=SCD02&aprchId=BUT0000047",
        parser_hint="hwpx_statutory",
    ),
    SourceSpec(
        doc_id="design_intl_exam_rules",
        domain="design",
        title="국제디자인등록출원 심사사무취급규정",
        edition="지식재산처훈령 제43호",
        filename="국제디자인등록출원_심사사무취급규정_훈령제43호.hwpx",
        expected_format="hwpx",
        source_page_url=f"{BASE_URL}/ko/kpoBultnMgmt.do?menuCd=SCD0200639&parntMenuCd2=SCD0200280",
        download_url=f"{BASE_URL}/ko/kpoBultnFileDown.do?ntatcSeq=19745&ntatcAtflSeq=2&sysCd=SCD02&aprchId=BUT0000047",
        parser_hint="hwpx_statutory",
    ),
    SourceSpec(
        doc_id="hague_formality_rules",
        domain="design",
        title="헤이그 국제출원 및 국제디자인등록출원 방식심사사무취급규정",
        edition="지식재산처 훈령 제10호 (2025.12.09. 전문)",
        filename="헤이그_방식심사사무취급규정_훈령제10호.pdf",
        expected_format="pdf",
        source_page_url=f"{BASE_URL}/ko/kpoBultnMgmt.do?menuCd=SCD0200639&parntMenuCd2=SCD0200280",
        download_url=f"{BASE_URL}/ko/kpoBultnFileDown.do?ntatcSeq=19574&ntatcAtflSeq=1&sysCd=SCD02&aprchId=BUT0000047",
        parser_hint="statutory_pdf",
    ),
    SourceSpec(
        doc_id="registration_rules",
        domain="common",
        title="등록사무취급규정",
        edition="지식재산처훈령 제2호 전문",
        filename="등록사무취급규정_훈령제2호.hwp",
        expected_format="hwp",
        source_page_url=f"{BASE_URL}/ko/kpoBultnMgmt.do?menuCd=SCD0200639&parntMenuCd2=SCD0200280",
        download_url=f"{BASE_URL}/ko/kpoBultnFileDown.do?ntatcSeq=19601&ntatcAtflSeq=1&sysCd=SCD02&aprchId=BUT0000047",
        parser_hint="hwp_statutory",
    ),
    SourceSpec(
        doc_id="patent_amend_review",
        domain="patent",
        title="특허·실용신안 심사기준 — 보정안 리뷰",
        edition="특허심사 3.0",
        filename="특허_실용신안_심사기준_보정안리뷰.pdf",
        expected_format="pdf",
        source_page_url=f"{BASE_URL}/ko/kpoContentView.do?menuCd=SCD0200117",
        download_url=f"{BASE_URL}/ko/kpoContFileDown.do?seq=3&fileNum=1",
    ),
    SourceSpec(
        doc_id="patent_ip5_ai",
        domain="patent",
        title="IP5의 인공지능 분야 심사실무 가이드",
        edition="지식재산처",
        filename="IP5_인공지능_분야_심사실무_가이드.pdf",
        expected_format="pdf",
        source_page_url=f"{BASE_URL}/ko/kpoContentView.do?menuCd=SCD0201244",
        download_url=f"{BASE_URL}/ko/kpoContFileDown.do?seq=57&fileNum=1",
    ),
    SourceSpec(
        doc_id="pct_guide",
        domain="patent",
        title="PCT 국제출원 가이드",
        edition="2026.06. 발행",
        filename="PCT_국제출원_가이드_202606.pdf",
        expected_format="pdf",
        source_page_url=f"{BASE_URL}/ko/kpoBultnMgmt.do?menuCd=SCD0200625",
        download_url=f"{BASE_URL}/ko/kpoBultnFileDown.do?ntatcSeq=282&ntatcAtflSeq=1&sysCd=SCD02&aprchId=BUT0000034",
    ),
    SourceSpec(
        doc_id="pct_isa_ipea",
        domain="patent",
        title="PCT 국제조사 및 국제예비심사 가이드라인",
        edition="2026.01. 발행",
        filename="PCT_국제조사_국제예비심사_가이드라인_202601.pdf",
        expected_format="pdf",
        source_page_url=f"{BASE_URL}/ko/kpoBultnMgmt.do?menuCd=SCD0200625",
        download_url=f"{BASE_URL}/ko/kpoBultnFileDown.do?ntatcSeq=281&ntatcAtflSeq=1&sysCd=SCD02&aprchId=BUT0000034",
    ),
    # --- C. Design ---
    SourceSpec(
        doc_id="design_exam",
        domain="design",
        title="디자인 심사기준",
        edition="2025.11.28. 현행 (지식재산처)",
        filename="디자인_심사기준_20251128.pdf",
        expected_format="pdf",
        source_page_url=f"{BASE_URL}/ko/kpoContentView.do?menuCd=SCD0200157",
        download_url=f"{BASE_URL}/ko/kpoContFileDown.do?seq=8&fileNum=7",
    ),
    SourceSpec(
        doc_id="design_articles_2026",
        domain="design",
        title="디자인 물품류별 물품목록 (2026년)",
        edition="2026년 기준 (지식재산처 간행물 공식 클린 PDF)",
        filename="디자인_물품류별_물품목록_2026_공식본.pdf",
        expected_format="pdf",
        source_page_url=f"{BASE_URL}/ko/kpoContentView.do?menuCd=SCD0201119",
        download_url=f"{BASE_URL}/ko/kpoContFileDown.do?seq=30&fileNum=24",
        parser_hint="design_articles",
    ),
    SourceSpec(
        doc_id="design_drawing_guide",
        domain="design",
        title="디자이너를 위한 디자인출원도면 작성 가이드북",
        edition="2026.05. 발행",
        filename="디자인출원도면_작성_가이드북_202605.pdf",
        expected_format="pdf",
        source_page_url=f"{BASE_URL}/ko/kpoContentView.do?menuCd=SCD0201119",
        download_url=f"{BASE_URL}/ko/kpoContFileDown.do?seq=30&fileNum=19",
    ),
    SourceSpec(
        doc_id="design_fast_exam",
        domain="design",
        title="디자인 신속심사 등록제도 신청 안내문",
        edition="지식재산처",
        filename="디자인_신속심사_등록제도_신청안내문.docx",
        expected_format="docx",
        source_page_url=f"{BASE_URL}/ko/kpoContentView.do?menuCd=SCD0200257",
        download_url=f"{BASE_URL}/ko/kpoContFileDown.do?seq=22&fileNum=1",
        parser_hint="docx_general",
    ),
    SourceSpec(
        doc_id="hague_agreement",
        domain="design",
        title="헤이그협정(제네바 개정협정)·시행규칙·행정지침",
        edition="2025년 기준",
        filename="헤이그협정_시행규칙_행정지침_2025.pdf",
        expected_format="pdf",
        source_page_url=f"{BASE_URL}/ko/kpoBultnMgmt.do?menuCd=SCD0200631&sysCd=SCD02&pgmId=BUT0000040",
        download_url=f"{BASE_URL}/ko/kpoBultnFileDown.do?ntatcSeq=43&ntatcAtflSeq=1&sysCd=SCD02&aprchId=BUT0000040",
    ),
    SourceSpec(
        doc_id="hague_user_guide",
        domain="design",
        title="헤이그 사용자 가이드",
        edition="2025년 기준",
        filename="헤이그_사용자_가이드_2025.pdf",
        expected_format="pdf",
        source_page_url=f"{BASE_URL}/ko/kpoBultnMgmt.do?menuCd=SCD0200631&sysCd=SCD02&pgmId=BUT0000040",
        download_url=f"{BASE_URL}/ko/kpoBultnFileDown.do?ntatcSeq=42&ntatcAtflSeq=1&sysCd=SCD02&aprchId=BUT0000040",
    ),
    # --- E. Common Procedure & Registration ---
    SourceSpec(
        doc_id="formality_exam",
        domain="common",
        title="출원방식심사기준",
        edition="2022.08. 기준 (지식재산처)",
        filename="출원방식심사기준_202208.pdf",
        expected_format="pdf",
        source_page_url=f"{BASE_URL}/ko/kpoContentView.do?menuCd=SCD0201119",
        download_url=f"{BASE_URL}/ko/kpoContFileDown.do?seq=30&fileNum=12",
    ),
    SourceSpec(
        doc_id="registration_manual",
        domain="common",
        title="2024년도 등록업무 편람",
        edition="2024년 발행",
        filename="등록업무_편람_2024.pdf",
        expected_format="pdf",
        source_page_url=f"{BASE_URL}/ko/kpoBultnMgmt.do?menuCd=SCD0200635&sysCd=SCD02&pgmId=BUT0000043",
        download_url=f"{BASE_URL}/ko/kpoBultnFileDown.do?ntatcSeq=1414&ntatcAtflSeq=1&sysCd=SCD02&aprchId=BUT0000043",
    ),
    SourceSpec(
        doc_id="registration_practice",
        domain="common",
        title="2024년도 지식재산권 등록실무지침",
        edition="2024.07.01. 부분개정",
        filename="지식재산권_등록실무지침_20240701.pdf",
        expected_format="pdf",
        source_page_url=f"{BASE_URL}/ko/kpoBultnMgmt.do?menuCd=SCD0200635&sysCd=SCD02&pgmId=BUT0000043",
        download_url=f"{BASE_URL}/ko/kpoBultnFileDown.do?ntatcSeq=1413&ntatcAtflSeq=1&sysCd=SCD02&aprchId=BUT0000043",
    ),
    SourceSpec(
        doc_id="rights_restoration",
        domain="common",
        title="지식재산권 권리회복 심사 가이드라인",
        edition="2022.04.20. 기준",
        filename="지식재산권_권리회복_심사_가이드라인_20220420.pdf",
        expected_format="pdf",
        source_page_url=f"{BASE_URL}/ko/kpoContentView.do?menuCd=SCD0201119",
        download_url=f"{BASE_URL}/ko/kpoContFileDown.do?seq=30&fileNum=20",
    ),
]


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _detect_magic(path: Path) -> str:
    with path.open("rb") as f:
        head = f.read(16)
    if head.startswith(b"%PDF"):
        return "pdf"
    if head.startswith(b"PK\x03\x04"):
        return "zip_or_hwpx"
    if head.startswith(b"\xd0\xcf\x11\xe0"):
        return "ole_hwp"
    if b"<html" in head.lower() or b"<!doc" in head.lower():
        return "html_error"
    return "unknown"


def _http_fetch(
    url: str,
    referer: str | None = None,
    data: bytes | None = None,
    timeout: int = 90,
) -> tuple[bytes, dict[str, str]]:
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "*/*",
        "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8",
    }
    if referer:
        headers["Referer"] = referer
    req = urllib.request.Request(url, data=data, headers=headers)
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        body = resp.read()
        resp_headers = {k.lower(): v for k, v in resp.headers.items()}
        return body, resp_headers


def _download_file(url: str, dest: Path, referer: str, expected_format: str) -> dict[str, Any]:
    dest.parent.mkdir(parents=True, exist_ok=True)
    body, hdrs = _http_fetch(url, referer=referer, timeout=180)
    tmp = dest.with_suffix(dest.suffix + ".part")
    tmp.write_bytes(body)
    magic = _detect_magic(tmp)
    ok = (
        (expected_format == "pdf" and magic == "pdf")
        or (expected_format in ("hwpx", "docx") and magic == "zip_or_hwpx")
        or (expected_format == "hwp" and magic in ("ole_hwp", "zip_or_hwpx"))
    )
    if not ok:
        snippet = body[:300].decode("utf-8", errors="replace")
        tmp.unlink(missing_ok=True)
        raise RuntimeError(
            f"Invalid file magic '{magic}' (expected {expected_format}) from {url} "
            f"(content-type={hdrs.get('content-type')}, len={len(body)}, head={snippet!r})"
        )
    tmp.replace(dest)
    cd = hdrs.get("content-disposition", "")
    if cd:
        try:
            cd_fixed = cd.encode("latin-1").decode("utf-8")
            cd = cd_fixed
        except Exception:
            pass
    return {
        "content_disposition": cd,
        "magic": magic,
    }


def _discover_ipt_trial_manual() -> SourceSpec:
    """Inspect /ipt/iptBultnMgmt.do?menuCd=SCD0400490 HTML to resolve fileDown('4014','1','BUT0000012')."""
    page_url = f"{BASE_URL}/ipt/iptBultnMgmt.do?menuCd=SCD0400490&parntMenuCd2=SCD0400489"
    body, _ = _http_fetch(page_url, referer=f"{BASE_URL}/ipt/", timeout=60)
    html = body.decode("utf-8", errors="replace")

    # Look for fileDown function definition or download action URL in page HTML
    m_fn = re.search(r"function\s+fileDown\s*\([^)]*\)\s*\{([^}]{1,1200})\}", html, re.S)
    action_url = f"{BASE_URL}/ipt/iptBultnFileDown.do?ntatcSeq=4014&ntatcAtflSeq=1&sysCd=SCD04&aprchId=BUT0000012"
    if m_fn:
        fn_body = m_fn.group(1)
        m_act = re.search(r"['\"](/ipt/[^'\"]*FileDown[^'\"]*)['\"]", fn_body)
        if m_act:
            base_ep = m_act.group(1)
            action_url = f"{BASE_URL}{base_ep}?ntatcSeq=4014&ntatcAtflSeq=1&sysCd=SCD04&aprchId=BUT0000012"
    return SourceSpec(
        doc_id="trial_manual",
        domain="trial",
        title="심판편람 제14판",
        edition="2024.02.13. 발행 (특허심판원)",
        filename="심판편람_제14판_2024.pdf",
        expected_format="pdf",
        source_page_url=page_url,
        download_url=action_url,
    )


def _discover_design_priority_notice() -> SourceSpec | None:
    """Search SCD0200639 (최근 개정 훈령/예규/고시) for the latest 디자인 우선심사 고시."""
    board_url = f"{BASE_URL}/ko/kpoBultnMgmt.do?menuCd=SCD0200639&parntMenuCd2=SCD0200280"
    for keyword in ("디자인등록출원의 우선심사", "디자인 우선심사", "디자인보호법"):
        qs = urllib.parse.urlencode(
            {
                "menuCd": "SCD0200639",
                "parntMenuCd2": "SCD0200280",
                "sysCd": "SCD02",
                "aprchId": "BUT0000047",
                "searchCondition": "1",
                "keyword": keyword,
            }
        )
        try:
            body, _ = _http_fetch(f"{BASE_URL}/ko/kpoBultnMgmt.do?{qs}", referer=board_url, timeout=60)
            html = body.decode("utf-8", errors="replace")
        except Exception:
            continue

        links = re.findall(
            r'href="(/ko/kpoBultnFileDown\.do\?ntatcSeq=(\d+)&(?:amp;)?ntatcAtflSeq=(\d+)[^"]*)"[^>]*title="([^"]*)"',
            html,
        )
        candidates = []
        for href, seq, atfl, title in links:
            if "우선심사" in title and "디자인" in title:
                href_clean = href.replace("&amp;", "&")
                t_low = title.lower()
                ext = "hwpx" if t_low.endswith(".hwpx") else ("pdf" if t_low.endswith(".pdf") else "hwp")
                score = 0
                if "전문" in title:
                    score += 10
                if "개정령" in title or "개정이유" in title or "신구" in title:
                    score -= 5
                if ext in ("pdf", "hwpx"):
                    score += 8
                candidates.append((int(seq), score, href_clean, title, ext))
        if candidates:
            candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)
            seq, _sc, href_clean, title, ext = candidates[0]
            return SourceSpec(
                doc_id="design_priority_notice",
                domain="design",
                title="디자인등록출원의 우선심사신청에 관한 고시",
                edition=f"지식재산처 게시판 최신고시 (ntatcSeq={seq}, {title})",
                filename=f"디자인_우선심사_고시_ntatc{seq}.{ext}",
                expected_format=ext,
                source_page_url=f"{BASE_URL}/ko/kpoBultnMgmt.do?{qs}",
                download_url=f"{BASE_URL}{href_clean}",
                parser_hint="hwpx_statutory" if ext == "hwpx" else "statutory_pdf",
            )
    return None


def collect_all_sources(
    raw_dir: Path = DEFAULT_RAW_DIR,
    guides_dir: Path = DEFAULT_GUIDES_DIR,
    downloads_dir: Path | None = None,
    force: bool = False,
) -> dict[str, Any]:
    import pymupdf
    import zipfile

    dl_dir = downloads_dir or (Path.home() / "Downloads")
    raw_dir.mkdir(parents=True, exist_ok=True)
    guides_dir.mkdir(parents=True, exist_ok=True)

    specs: list[SourceSpec] = list(STATIC_SOURCES)

    # Dynamic discoveries from kipo.go.kr
    try:
        trial_spec = _discover_ipt_trial_manual()
        specs.append(trial_spec)
    except Exception as exc:
        print(f"[WARN] Could not inspect IPT trial manual page: {exc}")

    try:
        dp_spec = _discover_design_priority_notice()
        if dp_spec is not None:
            specs.append(dp_spec)
        else:
            print("[INFO] design_priority_notice not found via SCD0200639 search.")
    except Exception as exc:
        print(f"[WARN] Could not search SCD0200639 for design_priority_notice: {exc}")

    records: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    skipped_optional: list[dict[str, str]] = []

    for spec in specs:
        dest = raw_dir / spec.domain / spec.filename
        dest.parent.mkdir(parents=True, exist_ok=True)
        origin_method = ""
        dl_meta: dict[str, Any] = {}

        try:
            if dest.exists() and not force and _detect_magic(dest) in ("pdf", "zip_or_hwpx", "ole_hwp"):
                origin_method = "cached_local"
            elif spec.local_downloads_name and (dl_dir / spec.local_downloads_name).exists():
                src_local = dl_dir / spec.local_downloads_name
                shutil.copy2(src_local, dest)
                origin_method = "copied_from_existing_local"
            elif spec.download_url:
                dl_meta = _download_file(
                    url=spec.download_url,
                    dest=dest,
                    referer=spec.source_page_url,
                    expected_format=spec.expected_format,
                )
                origin_method = "downloaded_kipo_go_kr"
            else:
                reason = (
                    f"Optional local-only source ({spec.local_downloads_name or spec.filename}); "
                    f"obtain official PDF from {spec.source_page_url} or law.go.kr and place in "
                    f"{dest.parent.relative_to(PROJECT_ROOT).as_posix()}/ or ~/Downloads/"
                )
                skipped_optional.append({"doc_id": spec.doc_id, "domain": spec.domain, "reason": reason})
                print(f"[SKIP-OPTIONAL] {spec.doc_id}: {reason}")
                continue

            magic = _detect_magic(dest)
            page_count = 0
            hwpx_sections = 0
            if magic == "pdf":
                with pymupdf.open(str(dest)) as d:
                    page_count = len(d)
            elif magic == "zip_or_hwpx":
                with zipfile.ZipFile(dest, "r") as zf:
                    hwpx_sections = sum(
                        1 for n in zf.namelist() if re.match(r"^Contents/section\d+\.xml$", n, re.I)
                    )

            rel_path = dest.relative_to(PROJECT_ROOT).as_posix()
            rec = {
                "doc_id": spec.doc_id,
                "domain": spec.domain,
                "title": spec.title,
                "edition": spec.edition,
                "format": spec.expected_format,
                "parser_hint": spec.parser_hint,
                "source_page_url": spec.source_page_url,
                "download_url": spec.download_url,
                "origin_method": origin_method,
                "raw_relpath": rel_path,
                "file_size_bytes": dest.stat().st_size,
                "file_size_mb": round(dest.stat().st_size / (1024 * 1024), 2),
                "sha256": _sha256_file(dest),
                "magic": magic,
                "pages": page_count,
                "hwpx_sections": hwpx_sections,
                "collected_at_kst": datetime.now(KST).isoformat(timespec="seconds"),
            }
            if dl_meta.get("content_disposition"):
                rec["server_content_disposition"] = dl_meta["content_disposition"]
            records.append(rec)
            print(
                f"[OK] {spec.domain:9s} | {spec.doc_id:26s} | {rec['file_size_mb']:6.2f} MB | "
                f"pages={page_count or hwpx_sections:<4d} | {origin_method}"
            )
        except Exception as exc:
            errors.append({"doc_id": spec.doc_id, "domain": spec.domain, "error": str(exc)})
            print(f"[ERR] {spec.doc_id}: {exc}")

    manifest = {
        "generated_at_kst": datetime.now(KST).isoformat(timespec="seconds"),
        "project": "kipo-official-guides",
        "total_sources": len(records),
        "total_errors": len(errors),
        "total_raw_size_mb": round(sum(r["file_size_bytes"] for r in records) / (1024 * 1024), 2),
        "by_domain": {
            dom: sum(1 for r in records if r["domain"] == dom)
            for dom in ("patent", "design", "trademark", "common", "trial")
        },
        "sources": records,
        "skipped_optional": skipped_optional,
        "errors": errors,
    }
    (guides_dir / "sources_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return manifest


if __name__ == "__main__":
    res = collect_all_sources()
    print(
        f"\nSUMMARY: total_sources={res['total_sources']} errors={res['total_errors']} "
        f"total_raw_mb={res['total_raw_size_mb']}"
    )
