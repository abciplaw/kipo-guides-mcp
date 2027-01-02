"""Official MOIP (formerly KIPO) IP regulations raw-source collector and provenance manifest builder.

Downloads official PDF/HWPX/HWP/DOCX primary guidelines, notices, manuals, and classification
lists from https://www.moip.go.kr into `raw_sources/<domain>/`, dynamically resolves newer
editions on MOIP content pages when available, copies optional local trademark primary PDFs
read-only from `~/Downloads/`, verifies file magic bytes (rejecting HTML error responses),
and writes `data_guides/sources_manifest.json`.
"""

from __future__ import annotations

import hashlib
import html as html_lib
import json
import re
import shutil
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_RAW_DIR = PROJECT_ROOT / "raw_sources"
DEFAULT_GUIDES_DIR = PROJECT_ROOT / "data_guides"
KST = timezone(timedelta(hours=9))

BASE_URL = "https://www.moip.go.kr"
COPYRIGHT_BASE_URL = "https://www.copyright.or.kr"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


@dataclass(frozen=True)
class SourceSpec:
    doc_id: str
    domain: str  # patent | design | trademark | common | trial | copyright
    title: str
    edition: str
    filename: str
    expected_format: str  # pdf | hwpx | hwp | docx | zip
    source_page_url: str
    download_url: str | None = None
    local_downloads_name: str | None = None
    parser_hint: str = "auto"
    # Optional law.go.kr statutory bundle parameters (본문 HWPX + 별표/별지서식 HWP)
    law_lsi_seq: str | None = None
    law_ef_yd: str | None = None
    law_nw_jo_yn: str = "N"
    law_parts: tuple[str, ...] = ()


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
        edition="지식재산처 예규 제6호 (2026.01.06. 시행 / 2026.03. 발행 책자 PDF)",
        filename="유사상품_심사기준_니스제13판_2026.pdf",
        expected_format="pdf",
        source_page_url=f"{BASE_URL}/ko/kpoContentView.do?menuCd=SCD0201119",
        download_url=f"{BASE_URL}/ko/kpoContFileDown.do?seq=30&fileNum=25",
        local_downloads_name="유사상품 심사기준(니스 제13판 기준).pdf",
        parser_hint="tm_similar_criteria",
    ),
    SourceSpec(
        doc_id="tm_similar_criteria_2027_rules",
        domain="trademark",
        title="유사상품 심사기준 (총칙 · 2027.1.1 시행 개정)",
        edition="지식재산처 예규 제9호 (2026.12.24. 일부개정, 2027.01.01. 시행)",
        filename="유사상품_심사기준_총칙_예규제9호_20270101.hwpx",
        expected_format="hwpx",
        source_page_url=f"{BASE_URL}/ko/kpoBultnDetail.do?aprchId=BUT0000047&menuCd=SCD0200639&ntatcSeq=19780&sysCd=SCD02",
        download_url=f"{BASE_URL}/ko/kpoBultnFileDown.do?ntatcSeq=19780&ntatcAtflSeq=1&sysCd=SCD02&aprchId=BUT0000047",
        parser_hint="hwpx_statutory",
    ),
    SourceSpec(
        doc_id="tm_goods_notice_2027",
        domain="trademark",
        title="상품의 명칭과 류 구분에 관한 고시 (2027.1.1 시행)",
        edition="지식재산처고시 제2026-27호 (2026.12.24. 개정, 2027.01.01. 시행)",
        filename="상품의_명칭과_류구분에_관한_고시_제2026-27호_20270101.hwpx",
        expected_format="hwpx",
        source_page_url=f"{BASE_URL}/ko/kpoBultnDetail.do?aprchId=BUT0000047&menuCd=SCD0200639&ntatcSeq=19779&sysCd=SCD02",
        download_url=f"{BASE_URL}/ko/kpoBultnFileDown.do?ntatcSeq=19779&ntatcAtflSeq=3&sysCd=SCD02&aprchId=BUT0000047",
        parser_hint="hwpx_statutory",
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
        edition="2026.12. 기준 (제1부 인공지능 ~ 제18부 이차전지)",
        filename="기술분야별_심사실무가이드_202612.pdf",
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
        doc_id="design_articles_2027_reason",
        domain="design",
        title="물품류별 물품목록 (2027.1.1 시행 · 로카르노 제16판) 조문별 제·개정이유서",
        edition="지식재산처고시 제2026-23호 (2026.12.09. 개정, 2027.01.01. 시행)",
        filename="물품류별_물품목록_제2026-23호_제개정이유서_20270101.pdf",
        expected_format="pdf",
        source_page_url=f"{BASE_URL}/ko/kpoBultnDetail.do?aprchId=BUT0000047&menuCd=SCD0200639&ntatcSeq=19771&sysCd=SCD02",
        download_url=f"{BASE_URL}/ko/kpoBultnFileDown.do?ntatcSeq=19771&ntatcAtflSeq=2&sysCd=SCD02&aprchId=BUT0000047",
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
    # --- F. National Law Information Center (law.go.kr) Primary Statutory Rules & Forms ---
    SourceSpec(
        doc_id="fee_rules_20261228",
        domain="common",
        title="특허료 등의 징수규칙 (2026.12.28. 시행)",
        edition="총리령 제2182호 (2026.12.22. 일부개정, 2026.12.28. 시행)",
        filename="특허료_등의_징수규칙_총리령제2182호_20261228시행.zip",
        expected_format="zip",
        source_page_url="https://www.law.go.kr/LSW/lsInfoP.do?lsiSeq=293007&ancYd=20261222&ancNo=02182&efYd=20261228&nwJoYnInfo=Y&efGubun=Y&chrClsCd=010202&ancYnChk=0",
        download_url="https://www.law.go.kr/LSW/lsHwpxSave.do?trSeq=293007&efYd=20261228&ancYnChk=0",
        parser_hint="hwpx_statutory",
        law_lsi_seq="293007",
        law_ef_yd="20261228",
        law_nw_jo_yn="Y",
        law_parts=("body", "tables", "forms"),
    ),
    SourceSpec(
        doc_id="fee_rules_20270101",
        domain="common",
        title="특허료 등의 징수규칙 (2027.01.01. 시행)",
        edition="총리령 제2182호 (2026.12.22. 일부개정, 2027.01.01. 시행)",
        filename="특허료_등의_징수규칙_총리령제2182호_20270101시행.zip",
        expected_format="zip",
        source_page_url="https://www.law.go.kr/LSW/lsInfoP.do?lsiSeq=293007&ancYd=20261222&ancNo=02182&efYd=20270101&nwJoYnInfo=N&efGubun=Y&chrClsCd=010202&ancYnChk=0",
        download_url="https://www.law.go.kr/LSW/lsHwpxSave.do?trSeq=293007&efYd=20270101&ancYnChk=0",
        parser_hint="hwpx_statutory",
        law_lsi_seq="293007",
        law_ef_yd="20270101",
        law_nw_jo_yn="N",
        law_parts=("body", "tables", "forms"),
    ),
    SourceSpec(
        doc_id="fee_rules_20270316",
        domain="common",
        title="특허료 등의 징수규칙 (2027.03.16. 시행)",
        edition="총리령 제2182호 (2026.12.22. 일부개정, 2027.03.16. 시행)",
        filename="특허료_등의_징수규칙_총리령제2182호_20270316시행.zip",
        expected_format="zip",
        source_page_url="https://www.law.go.kr/LSW/lsInfoP.do?lsiSeq=293007&ancYd=20261222&ancNo=02182&efYd=20270316&nwJoYnInfo=N&efGubun=Y&chrClsCd=010202&ancYnChk=0",
        download_url="https://www.law.go.kr/LSW/lsHwpxSave.do?trSeq=293007&efYd=20270316&ancYnChk=0",
        parser_hint="hwpx_statutory",
        law_lsi_seq="293007",
        law_ef_yd="20270316",
        law_nw_jo_yn="N",
        law_parts=("body", "tables", "forms"),
    ),
    SourceSpec(
        doc_id="patent_rules",
        domain="patent",
        title="특허법 시행규칙 (2026.05.14. 시행)",
        edition="총리령 제2115호 (2026.05.14. 일부개정, 2026.05.14. 시행)",
        filename="특허법_시행규칙_총리령제2115호_20260514시행.zip",
        expected_format="zip",
        source_page_url="https://www.law.go.kr/LSW/lsInfoP.do?lsiSeq=286191&ancYd=20260514&ancNo=02115&efYd=20260514&nwJoYnInfo=Y&efGubun=Y&chrClsCd=010202&ancYnChk=0",
        download_url="https://www.law.go.kr/LSW/lsHwpxSave.do?trSeq=286191&efYd=20260514&ancYnChk=0",
        parser_hint="hwpx_statutory",
        law_lsi_seq="286191",
        law_ef_yd="20260514",
        law_nw_jo_yn="Y",
        law_parts=("body", "tables"),
    ),
    SourceSpec(
        doc_id="patent_forms",
        domain="patent",
        title="특허법 시행규칙 별지 서식 (2026.05.14. 시행 기준)",
        edition="총리령 제2115호 (2026.05.14. 일부개정, 2026.05.14. 시행 기준 · 별지 제1호~제61호서식)",
        filename="특허법_시행규칙_별지서식_총리령제2115호_20260514시행.zip",
        expected_format="zip",
        source_page_url="https://www.law.go.kr/LSW/lsInfoP.do?lsiSeq=286191&ancYd=20260514&ancNo=02115&efYd=20260514&nwJoYnInfo=Y&efGubun=Y&chrClsCd=010202&ancYnChk=0",
        download_url="https://www.law.go.kr/LSW/lsInfoR.do?lsiSeq=286191&efYd=20260514&ancYnChk=0",
        parser_hint="hwp_statutory",
        law_lsi_seq="286191",
        law_ef_yd="20260514",
        law_nw_jo_yn="Y",
        law_parts=("forms",),
    ),
    # --- G. Copyright (MCST & Korea Copyright Commission — copyright.or.kr) ---
    SourceSpec(
        doc_id="copyright_ai_cases",
        domain="copyright",
        title="생성형 AI 저작권 상담사례집",
        edition="2026.12. 발행 (문화체육관광부 · 한국저작권위원회 저작권법률지원센터, 저작권관계자료 2026-04)",
        filename="생성형_AI_저작권_상담사례집_202612.pdf",
        expected_format="pdf",
        source_page_url=f"{COPYRIGHT_BASE_URL}/information-materials/publication/research-report/view.do?brdctsno=56352",
        download_url=f"{COPYRIGHT_BASE_URL}/information-materials/publication/research-report/download.do?brdctsno=56352&brdctsfileno=28780",
        parser_hint="copyright_ai_cases",
    ),
    SourceSpec(
        doc_id="copyright_ai_fairuse",
        domain="copyright",
        title="생성형 인공지능의 저작물 학습에 대한 저작권법상 공정이용 안내서",
        edition="2026.02.26. 발행 (문화체육관광부 · 한국저작권위원회)",
        filename="생성형_AI_저작물_학습_공정이용_안내서_202602.pdf",
        expected_format="pdf",
        source_page_url=f"{COPYRIGHT_BASE_URL}/information-materials/publication/research-report/view.do?brdctsno=55211",
        download_url=f"{COPYRIGHT_BASE_URL}/information-materials/publication/research-report/download.do?brdctsno=55211&brdctsfileno=27067",
        parser_hint="copyright_guide",
    ),
    SourceSpec(
        doc_id="copyright_ai_registration",
        domain="copyright",
        title="생성형 인공지능 활용 저작물의 저작권 등록 안내서",
        edition="2025.06.30. 발행 (문화체육관광부 · 한국저작권위원회, 저작권관계자료 2025-02)",
        filename="생성형_AI_활용_저작물_저작권_등록_안내서_202506.pdf",
        expected_format="pdf",
        source_page_url=f"{COPYRIGHT_BASE_URL}/information-materials/publication/research-report/view.do?brdctsno=54253",
        download_url=f"{COPYRIGHT_BASE_URL}/information-materials/publication/research-report/download.do?brdctsno=54253&brdctsfileno=25590",
        parser_hint="copyright_guide",
    ),
    SourceSpec(
        doc_id="copyright_ai_dispute",
        domain="copyright",
        title="생성형 인공지능 결과물에 의한 저작권 분쟁 예방 안내서",
        edition="2025.06.30. 발행 (문화체육관광부 · 한국저작권위원회, 저작권관계자료 2025-03)",
        filename="생성형_AI_결과물_저작권_분쟁_예방_안내서_202506.pdf",
        expected_format="pdf",
        source_page_url=f"{COPYRIGHT_BASE_URL}/information-materials/publication/research-report/view.do?brdctsno=54252",
        download_url=f"{COPYRIGHT_BASE_URL}/information-materials/publication/research-report/download.do?brdctsno=54252&brdctsfileno=25589",
        parser_hint="copyright_guide",
    ),
    SourceSpec(
        doc_id="copyright_ai_guide",
        domain="copyright",
        title="생성형 AI 저작권 안내서",
        edition="2023.12.27. 발행 (문화체육관광부 · 한국저작권위원회, 저작권관계자료 2023-10)",
        filename="생성형_AI_저작권_안내서_202312.pdf",
        expected_format="pdf",
        source_page_url=f"{COPYRIGHT_BASE_URL}/information-materials/publication/research-report/view.do?brdctsno=52591",
        download_url=f"{COPYRIGHT_BASE_URL}/information-materials/publication/research-report/download.do?brdctsno=52591&brdctsfileno=22636",
        parser_hint="copyright_guide",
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
    if data is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded; charset=UTF-8"
    req = urllib.request.Request(url, data=data, headers=headers)
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        body = resp.read()
        resp_headers = {k.lower(): v for k, v in resp.headers.items()}
        return body, resp_headers


def _origin_method_for_url(url: str) -> str:
    host = urllib.parse.urlparse(url).netloc.lower()
    if "law.go.kr" in host:
        return "downloaded_law_go_kr"
    if "copyright.or.kr" in host:
        return "downloaded_copyright_or_kr"
    return "downloaded_moip_go_kr"


def _detect_magic_bytes(raw: bytes) -> str:
    head = raw[:16]
    if head.startswith(b"%PDF"):
        return "pdf"
    if head.startswith(b"PK\x03\x04"):
        return "zip_or_hwpx"
    if head.startswith(b"\xd0\xcf\x11\xe0"):
        return "ole_hwp"
    if b"<html" in head.lower() or b"<!doc" in head.lower():
        return "html_error"
    return "unknown"


def _parse_law_go_kr_byl_items(ls_info_r_html: str) -> list[dict[str, Any]]:
    """Parse active (effective-date-specific) annex/form entries from law.go.kr lsInfoR.do HTML.

    Explicitly excludes `<span class="pcf_cover on">` entries, which are future-effective-date
    previews shown alongside the active edition on law.go.kr.
    """
    items: list[dict[str, Any]] = []
    for m in re.finditer(r"<li[^>]*>(.*?)</li>", ls_info_r_html, re.S):
        blk = m.group(1)
        m_byl = re.search(r'id=["\']byl(\d+)["\']', blk)
        if not m_byl:
            continue
        byl_seq = m_byl.group(1)
        m_cov = re.search(r'<span\s+class=["\']([^"\']*pcf_cover[^"\']*)["\']', blk)
        cov_cls = m_cov.group(1).strip() if m_cov else ""
        if "on" in cov_cls.split():
            continue
        m_span = re.search(r'<span\s+class=["\'][^"\']*pcf_cover[^"\']*["\'][^>]*>(.*?)</span>', blk, re.S)
        span_txt = re.sub(r"<[^>]+>", " ", m_span.group(1)) if m_span else ""
        title = html_lib.unescape(re.sub(r"\s+", " ", span_txt)).strip()
        kind = "table" if "[별표" in title else ("form" if "[별지" in title else "other")

        fls = re.findall(
            r'href=["\']([^"\']*flDownload\.do\?[^"\']+)["\'][^>]*>\s*<img[^>]*alt=["\']([^"\']*)["\']',
            blk,
            re.S,
        )
        hwp_url: str | None = None
        pdf_url: str | None = None
        for href, alt in fls:
            u = html_lib.unescape(href)
            if not u.startswith("http"):
                u = "https://www.law.go.kr" + (u if u.startswith("/") else "/" + u)
            if "한글" in alt or "HWP" in alt.upper():
                hwp_url = u
            elif "PDF" in alt.upper():
                pdf_url = u

        inline_del = ""
        if not hwp_url and not pdf_url:
            m_sv = re.search(r'id=["\']svByl' + byl_seq + r'["\'][^>]*>(.*?)</div>', blk, re.S)
            if m_sv:
                inline_del = html_lib.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", m_sv.group(1)))).strip()
            if not inline_del:
                inline_del = title

        items.append(
            {
                "byl_seq": byl_seq,
                "title": title,
                "kind": kind,
                "hwp_url": hwp_url,
                "pdf_url": pdf_url,
                "inline_del": inline_del,
            }
        )
    return items


def _fetch_with_retry(
    url: str,
    referer: str,
    data: bytes | None = None,
    timeout: int = 120,
    retries: int = 3,
) -> tuple[bytes, dict[str, str]]:
    last_exc: Exception | None = None
    for attempt in range(retries):
        try:
            return _http_fetch(url, referer=referer, data=data, timeout=timeout)
        except Exception as exc:
            last_exc = exc
            if attempt + 1 < retries:
                time.sleep(1.0 * (attempt + 1))
    assert last_exc is not None
    raise last_exc


def _download_law_go_kr_bundle(spec: SourceSpec, dest: Path) -> dict[str, Any]:
    """Download official law.go.kr HWPX main text and/or HWP/PDF annexes & forms into a deterministic ZIP bundle."""
    assert spec.law_lsi_seq and spec.law_ef_yd
    lsi_seq = spec.law_lsi_seq
    ef_yd = spec.law_ef_yd
    nw_jo = spec.law_nw_jo_yn or "N"
    parts = set(spec.law_parts or ("body", "tables", "forms"))
    referer = spec.source_page_url or f"https://www.law.go.kr/LSW/lsInfoP.do?lsiSeq={lsi_seq}&efYd={ef_yd}&ancYnChk=0"

    ls_info_url = (
        f"https://www.law.go.kr/LSW/lsInfoR.do?lsiSeq={lsi_seq}&chrClsCd=010202"
        f"&urlMode=lsInfoR&viewCls=lsInfoR&efYd={ef_yd}&ancYnChk=0"
    )
    info_bytes, _ = _fetch_with_retry(ls_info_url, referer=referer, timeout=90)
    info_html = info_bytes.decode("utf-8", errors="replace")

    m_law_nm = re.search(r"<h2[^>]*>(.*?)</h2>", info_html, re.S)
    law_name = html_lib.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", m_law_nm.group(1)))).strip() if m_law_nm else spec.title.split("(")[0].strip()

    members: list[dict[str, Any]] = []
    file_payloads: dict[str, bytes] = {}

    if "body" in parts:
        save_url = (
            f"https://www.law.go.kr/LSW/lsHwpxSave.do?trSeq={lsi_seq}"
            f"&efDvPop=&nwJoYnInfo={nw_jo}&lastCheck=Y&efGubun=&ancYnChk=0"
        )
        form_data = urllib.parse.urlencode(
            {
                "lsiSeq": lsi_seq,
                "chrClsCd": "010202",
                "joAllCheck": "Y",
                "efYd": ef_yd,
                "efGubun": "Y",
                "efDvPop": "",
                "nwJoYnInfo": nw_jo,
                "mokChaChk": "N",
                "bylChaChk": "N",
                "coverDpYn": "1",
                "spaceCls": "2",
            }
        ).encode("utf-8")
        body_bytes, _ = _fetch_with_retry(save_url, referer=referer, data=form_data, timeout=180)
        magic = _detect_magic_bytes(body_bytes)
        if magic != "zip_or_hwpx":
            raise RuntimeError(f"law.go.kr HWPX save returned invalid magic '{magic}' for {spec.doc_id}")
        arcname = "000_body.hwpx"
        file_payloads[arcname] = body_bytes
        members.append(
            {
                "arcname": arcname,
                "kind": "body",
                "title": law_name,
                "download_url": save_url,
                "magic": magic,
                "size_bytes": len(body_bytes),
                "sha256": hashlib.sha256(body_bytes).hexdigest(),
            }
        )

    byl_items = _parse_law_go_kr_byl_items(info_html)
    selected_byl: list[dict[str, Any]] = []
    for it in byl_items:
        if it["kind"] == "table" and "tables" in parts:
            selected_byl.append(it)
        elif it["kind"] == "form" and "forms" in parts:
            selected_byl.append(it)

    def _fetch_one_byl(idx_b: int, item: dict[str, Any]) -> tuple[int, dict[str, Any], bytes]:
        dl_url = item["hwp_url"] or item["pdf_url"]
        if not dl_url:
            del_line = item["inline_del"] or item["title"]
            if not del_line.startswith("■"):
                del_line = f"■ {law_name} {del_line}"
            raw_del = (del_line + "\n").encode("utf-8")
            arc = f"{idx_b:03d}_{item['byl_seq']}.deleted.txt"
            meta_entry = {
                "arcname": arc,
                "kind": item["kind"],
                "byl_seq": item["byl_seq"],
                "title": item["title"],
                "download_url": None,
                "magic": "deleted_notice",
                "size_bytes": len(raw_del),
                "sha256": hashlib.sha256(raw_del).hexdigest(),
            }
            return idx_b, meta_entry, raw_del

        raw_b, _ = _fetch_with_retry(dl_url, referer=referer, timeout=120)
        mg = _detect_magic_bytes(raw_b)
        if mg not in ("ole_hwp", "zip_or_hwpx", "pdf") and item["pdf_url"] and dl_url != item["pdf_url"]:
            dl_url = item["pdf_url"]
            raw_b, _ = _fetch_with_retry(dl_url, referer=referer, timeout=120)
            mg = _detect_magic_bytes(raw_b)
        if mg not in ("ole_hwp", "zip_or_hwpx", "pdf"):
            raise RuntimeError(
                f"law.go.kr flDownload returned invalid magic '{mg}' for {spec.doc_id} {item['title']} ({dl_url})"
            )
        ext = "hwp" if mg == "ole_hwp" else ("hwpx" if mg == "zip_or_hwpx" else "pdf")
        arc = f"{idx_b:03d}_{item['byl_seq']}.{ext}"
        meta_entry = {
            "arcname": arc,
            "kind": item["kind"],
            "byl_seq": item["byl_seq"],
            "title": item["title"],
            "download_url": dl_url,
            "magic": mg,
            "size_bytes": len(raw_b),
            "sha256": hashlib.sha256(raw_b).hexdigest(),
        }
        return idx_b, meta_entry, raw_b

    fetched_byl: list[tuple[int, dict[str, Any], bytes]] = []
    if selected_byl:
        with ThreadPoolExecutor(max_workers=6) as pool:
            futs = [pool.submit(_fetch_one_byl, idx_b, it) for idx_b, it in enumerate(selected_byl, 1)]
            for fut in as_completed(futs):
                fetched_byl.append(fut.result())
        fetched_byl.sort(key=lambda x: x[0])
        for _, m_ent, raw_b in fetched_byl:
            members.append(m_ent)
            file_payloads[m_ent["arcname"]] = raw_b

    bundle_meta = {
        "bundle_format": "law_go_kr_statutory_bundle_v1",
        "doc_id": spec.doc_id,
        "law_name": law_name,
        "lsi_seq": lsi_seq,
        "ef_yd": ef_yd,
        "source_page_url": referer,
        "ls_info_r_url": ls_info_url,
        "parts": sorted(parts),
        "member_count": len(members),
        "members": members,
    }
    meta_bytes = json.dumps(bundle_meta, ensure_ascii=False, indent=2).encode("utf-8")

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    fixed_dt = (2026, 12, 29, 0, 0, 0)
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zi_meta = zipfile.ZipInfo("_law_bundle.json", date_time=fixed_dt)
        zf.writestr(zi_meta, meta_bytes)
        for m_ent in members:
            arc = m_ent["arcname"]
            zi = zipfile.ZipInfo(arc, date_time=fixed_dt)
            zf.writestr(zi, file_payloads[arc])
    tmp.replace(dest)
    return {
        "magic": "zip_or_hwpx",
        "member_count": len(members),
    }


def _download_file(url: str, dest: Path, referer: str, expected_format: str) -> dict[str, Any]:
    dest.parent.mkdir(parents=True, exist_ok=True)
    body, hdrs = _http_fetch(url, referer=referer, timeout=180)
    tmp = dest.with_suffix(dest.suffix + ".part")
    tmp.write_bytes(body)
    magic = _detect_magic(tmp)
    ok = (
        (expected_format == "pdf" and magic == "pdf")
        or (expected_format in ("hwpx", "docx", "zip") and magic == "zip_or_hwpx")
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


DYNAMIC_CONTENT_DOC_IDS = frozenset(
    {
        "design_articles_2026",
        "tm_similar_criteria",
        "design_exam",
        "tm_exam",
        "patent_exam",
        "patent_tech_guide",
    }
)


def parse_latest_content_edition(html: str, doc_id: str) -> dict[str, str] | None:
    """Parse live MOIP content page HTML to detect the latest PDF edition & download URL.

    Pure function (no network I/O) so it can be unit-tested offline. Returns a dict with
    keys among `download_url`, `edition`, `title`, `filename`, or None if no match.
    """
    if doc_id == "design_articles_2026":
        matches = re.findall(
            r'href="(/ko/kpoContFileDown\.do\?seq=30&(?:amp;)?fileNum=(\d+))"[^>]*'
            r'title="[^"]*물품류별\s*물품목록\s*\((\d{4})년\)[^"]*"',
            html,
        )
        if not matches:
            return None
        best_href, _fnum, best_year = max(matches, key=lambda m: (int(m[2]), int(m[1])))
        href_clean = best_href.replace("&amp;", "&")
        return {
            "download_url": f"{BASE_URL}{href_clean}",
            "title": f"디자인 물품류별 물품목록 ({best_year}년)",
            "edition": f"{best_year}년 기준 (지식재산처 간행물 공식 클린 PDF)",
            "filename": f"디자인_물품류별_물품목록_{best_year}_공식본.pdf",
            "year": best_year,
        }

    if doc_id == "tm_similar_criteria":
        m_block = re.search(
            r"<h3[^>]*>\s*유사상품\s*심사기준([^<]*)<span>\(([^)]+)\)</span>\s*</h3>(.*?)(?=<h3|\Z)",
            html,
            re.S,
        )
        if not m_block:
            return None
        heading_extra = re.sub(r"\s+", " ", m_block.group(1)).strip()
        date_tag = m_block.group(2).strip()
        block_html = m_block.group(3)
        m_link = re.search(
            r'href="(/ko/kpoContFileDown\.do\?seq=30&(?:amp;)?fileNum=(\d+))"[^>]*title="([^"]*유사상품[^"]*)"',
            block_html,
        )
        if not m_link:
            return None
        href_clean = m_link.group(1).replace("&amp;", "&")
        year_m = re.search(r"(20\d{2})", date_tag) or re.search(r"(20\d{2})", heading_extra)
        yr = year_m.group(1) if year_m else "2026"
        return {
            "download_url": f"{BASE_URL}{href_clean}",
            "edition": f"유사상품 심사기준{heading_extra} ({date_tag} 발행 책자 PDF)",
            "filename": f"유사상품_심사기준_{yr}.pdf",
            "year": yr,
        }

    if doc_id == "patent_tech_guide":
        m_date = re.search(
            r"기술분야별\s*심사실무가이드\s*(?:<span>)?\s*\((\d{4}\.\d{2}(?:\.\d{2})?)\)",
            html,
        )
        m_link = re.search(
            r'href="(/ko/kpoContFileDown\.do\?seq=5&(?:amp;)?fileNum=(\d+))"',
            html,
        )
        if not m_link:
            return None
        href_clean = m_link.group(1).replace("&amp;", "&")
        parts = re.findall(r"<li>\s*(제\d+부\.\s*[^<]+?)\s*</li>", html)
        out_tg: dict[str, str] = {"download_url": f"{BASE_URL}{href_clean}"}
        if m_date:
            dstr = m_date.group(1)
            compact = dstr.replace(".", "")
            if len(parts) >= 2:
                first_p = re.sub(r"\.\s*", " ", parts[0]).replace(" 분야", "").replace("분야", "").strip()
                last_p = re.sub(r"\.\s*", " ", parts[-1]).replace(" 분야", "").replace("분야", "").strip()
                out_tg["edition"] = f"{dstr}. 기준 ({first_p} ~ {last_p})"
            else:
                out_tg["edition"] = f"{dstr}. 기준 (지식재산처)"
            out_tg["filename"] = f"기술분야별_심사실무가이드_{compact}.pdf"
        return out_tg

    single_doc_patterns = {
        "design_exam": (r"디자인\s*심사기준", "8", "디자인_심사기준"),
        "tm_exam": (r"상표심사기준", "7", "상표심사기준"),
        "patent_exam": (r"특허[ㆍ·\.]실용신안\s*심사기준", "4", "특허_실용신안_심사기준"),
    }
    if doc_id in single_doc_patterns:
        label_pat, seq_no, fname_prefix = single_doc_patterns[doc_id]
        m_date = re.search(rf"{label_pat}\s*(?:<span>)?\s*\((\d{{4}}\.\d{{2}}\.\d{{2}})\)", html)
        m_link = re.search(
            rf'<div\s+class="mtitle">\s*<span>\s*{label_pat}\s*</span>\s*'
            rf'<a[^>]+href="(/ko/kpoContFileDown\.do\?seq={seq_no}&(?:amp;)?fileNum=(\d+))"',
            html,
            re.S,
        )
        if not m_link:
            return None
        href_clean = m_link.group(1).replace("&amp;", "&")
        out: dict[str, str] = {"download_url": f"{BASE_URL}{href_clean}"}
        if m_date:
            dstr = m_date.group(1)
            compact = dstr.replace(".", "")
            out["edition"] = f"{dstr}. 현행 (지식재산처)"
            out["filename"] = f"{fname_prefix}_{compact}.pdf"
        return out

    return None


def _resolve_live_content_spec(spec: SourceSpec, page_cache: dict[str, str]) -> SourceSpec:
    """Resolve the latest published PDF URL/edition from MOIP's live content page (with safe fallback)."""
    if spec.doc_id not in DYNAMIC_CONTENT_DOC_IDS:
        return spec
    page_url = spec.source_page_url
    html = page_cache.get(page_url)
    if html is None:
        try:
            body, _ = _http_fetch(page_url, referer=f"{BASE_URL}/ko/", timeout=30)
            html = body.decode("utf-8", errors="replace")
            page_cache[page_url] = html
        except Exception as exc:
            print(f"[WARN] Live edition check skipped for {spec.doc_id} ({exc}); using static spec.")
            return spec

    resolved = parse_latest_content_edition(html, spec.doc_id)
    if not resolved:
        return spec

    updates: dict[str, Any] = {}
    new_url = resolved.get("download_url")
    if new_url and new_url != spec.download_url:
        updates["download_url"] = new_url
        if resolved.get("title"):
            updates["title"] = resolved["title"]
        if resolved.get("edition"):
            updates["edition"] = resolved["edition"]
        if resolved.get("filename"):
            updates["filename"] = resolved["filename"]
        print(
            f"[DISCOVERED] {spec.doc_id}: upgraded edition -> {resolved.get('edition', new_url)} ({new_url})"
        )
    elif resolved.get("edition") and spec.doc_id in ("design_exam", "tm_exam", "patent_exam", "patent_tech_guide"):
        # Same download URL, keep static filename/edition unless date changed
        m_old = re.search(r"(\d{4}\.\d{2}(?:\.\d{2})?)", spec.edition)
        m_new = re.search(r"(\d{4}\.\d{2}(?:\.\d{2})?)", resolved["edition"])
        if m_old and m_new and m_new.group(1) > m_old.group(1):
            updates["edition"] = resolved["edition"]
            if resolved.get("filename"):
                updates["filename"] = resolved["filename"]
            print(f"[DISCOVERED] {spec.doc_id}: edition date updated -> {resolved['edition']}")

    return replace(spec, **updates) if updates else spec


def collect_all_sources(
    raw_dir: Path = DEFAULT_RAW_DIR,
    guides_dir: Path = DEFAULT_GUIDES_DIR,
    downloads_dir: Path | None = None,
    force: bool = False,
    only_doc_ids: list[str] | None = None,
    resolve_latest: bool = True,
) -> dict[str, Any]:
    import pymupdf
    import zipfile

    dl_dir = downloads_dir or (Path.home() / "Downloads")
    raw_dir.mkdir(parents=True, exist_ok=True)
    guides_dir.mkdir(parents=True, exist_ok=True)

    target_set = {x.strip() for x in only_doc_ids if x.strip()} if only_doc_ids else None
    specs: list[SourceSpec] = list(STATIC_SOURCES)

    # Dynamic discoveries from moip.go.kr
    if target_set is None or "trial_manual" in target_set:
        try:
            trial_spec = _discover_ipt_trial_manual()
            specs.append(trial_spec)
        except Exception as exc:
            print(f"[WARN] Could not inspect IPT trial manual page: {exc}")

    if target_set is None or "design_priority_notice" in target_set:
        try:
            dp_spec = _discover_design_priority_notice()
            if dp_spec is not None:
                specs.append(dp_spec)
            else:
                print("[INFO] design_priority_notice not found via SCD0200639 search.")
        except Exception as exc:
            print(f"[WARN] Could not search SCD0200639 for design_priority_notice: {exc}")

    if target_set is not None:
        specs = [s for s in specs if s.doc_id in target_set]

    page_cache: dict[str, str] = {}
    if resolve_latest:
        specs = [_resolve_live_content_spec(s, page_cache) for s in specs]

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
            elif spec.law_lsi_seq:
                dl_meta = _download_law_go_kr_bundle(spec, dest)
                origin_method = "downloaded_law_go_kr"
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
                origin_method = _origin_method_for_url(spec.download_url)
            else:
                try:
                    parent_disp = dest.parent.relative_to(PROJECT_ROOT).as_posix()
                except ValueError:
                    parent_disp = dest.parent.relative_to(raw_dir).as_posix()
                reason = (
                    f"Optional local-only source ({spec.local_downloads_name or spec.filename}); "
                    f"obtain official PDF from {spec.source_page_url} or law.go.kr and place in "
                    f"{parent_disp}/ or ~/Downloads/"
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
                    names = zf.namelist()
                    if "_law_bundle.json" in names:
                        bmeta = json.loads(zf.read("_law_bundle.json").decode("utf-8"))
                        hwpx_sections = int(bmeta.get("member_count", len(names) - 1))
                    else:
                        hwpx_sections = sum(
                            1 for n in names if re.match(r"^Contents/section\d+\.xml$", n, re.I)
                        )

            domain_rel = dest.relative_to(raw_dir).as_posix()
            try:
                rel_path = dest.relative_to(PROJECT_ROOT).as_posix()
            except ValueError:
                rel_path = domain_rel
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
                "raw_domain_relpath": domain_rel,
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

    manifest_path = guides_dir / "sources_manifest.json"
    if target_set is not None and manifest_path.exists():
        old_m = json.loads(manifest_path.read_text(encoding="utf-8"))
        by_id = {r["doc_id"]: r for r in old_m.get("sources", [])}
        for r in records:
            by_id[r["doc_id"]] = r
        # Preserve original order and append newly added doc_ids
        ordered_ids = [r["doc_id"] for r in old_m.get("sources", []) if r["doc_id"] in by_id]
        for r in records:
            if r["doc_id"] not in ordered_ids:
                ordered_ids.append(r["doc_id"])
        records = [by_id[did] for did in ordered_ids]

    manifest = {
        "generated_at_kst": datetime.now(KST).isoformat(timespec="seconds"),
        "project": "kipo-official-guides",
        "total_sources": len(records),
        "total_errors": len(errors),
        "total_raw_size_mb": round(sum(r["file_size_bytes"] for r in records) / (1024 * 1024), 2),
        "by_domain": {
            dom: sum(1 for r in records if r["domain"] == dom)
            for dom in ("patent", "design", "trademark", "common", "trial", "copyright")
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
