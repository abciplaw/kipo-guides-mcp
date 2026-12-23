---
name: kipo-official-guides
description: 대한민국 지식재산처(구 특허청)·특허심판원 5대 IP 영역(특허·실용신안 / 디자인 / 상표 / 공통 절차·등록 / 심판) 공식 1차 원전 45종을 로컬 MCP 서버(kipo_ip_* 7종 도구)로 조회하는 스킬. 특허심사기준, 기술분야별 심사실무가이드, 특허·디자인·상표 우선심사 고시, 심사사무취급규정, 진보성·신규성·기재불비·보정·분할·단일성, 부분디자인·창작성·2026 로카르노 15판 디자인 물품목록·도면작성 가이드, 상표심사기준·유사상품 심사기준(니스 13판)·서비스업 유사군코드 해설서, PCT·마드리드·헤이그 국제출원, 일괄심사·출원방식심사기준·등록업무 편람·등록실무지침·권리회복 가이드라인, 특허심판원 심판편람 제14판 근거 확인 시 활성화한다.
---

# KIPO Guides MCP (`지식재산처 공식 규정·심사기준 로컬 MCP`)

> **사전 준비**: 본 오픈소스 저장소는 저작권·공공누리(KOGL) 준수를 위해 공식 문서 텍스트(`data_guides/`)를 포함하지 않습니다. 처음 사용 전 로컬에서 `pip install pymupdf olefile` → `python -B kipo_guides.py download` → `python -B kipo_guides.py build`를 한 번 실행해 로컬 색인을 생성하세요.

## 절대 규칙 (Mandatory Rules)

1. **사설 블로그·기억 의존 금지 & 1차 공식 원전 우선 조회**
   - 한국 특허·실용신안·디자인·상표 심사기준, 우선심사 요건, 기재불비·진보성·보정·유사판단, 출원방식, 등록, 권리회복, 심판 절차를 설명하거나 서면·메일에 쓸 때 사설 블로그나 기억에 의존하지 말고 반드시 `kipo_ip_*` MCP 도구(또는 `python -B kipo_guides.py ...`)로 공식 원문을 먼저 조회한다.
2. **공식 출처(`citation`) 필수 기재 및 `[WinOCR]` 투명 표기**
   - 도구 응답의 **문서명 · 판수/고시번호 · 장/조문/기준쪽/유사군코드 · PDF 페이지**를 정확히 기재한다.
   - 출처에 `[WinOCR]`이 붙은 결과는 원본 PDF의 깨진 폰트 인코딩(Broken CMap) 또는 윤곽선화를 Windows 내장 한국어 OCR로 복구한 텍스트이므로 표기를 유지하고, 핵심 숫자·조문은 필요 시 로컬 원본(`raw_sources/`)과 대조한다.
3. **공식 원전 미확인 실무 관행 분리 보고**
   - 공식 원전에서 확인되지 않는 실무 관행은 단정하지 말고 **「공식 심사기준 미확인 — 전문가 확인 필요」**로 분리 보고한다.

## 제공 도구 7종 (MCP ↔ CLI)

| MCP 도구 | 용도 | CLI (`python -B kipo_guides.py ...`) |
|---|---|---|
| `kipo_ip_list_docs` | 5개 영역 공식 원전 목록·판수 조회 | `list [--domain patent\|design\|trademark\|common\|trial]` |
| `kipo_ip_get_toc` | 문서별 부/장/조문/페이지 목차 조회 | `toc <doc_id> [--filter <키워드>]` |
| `kipo_ip_search` | 5개 영역 통합·도메인별·문서별 키워드 검색 | `search "<질의>" [--domains ...] [--docs ...] [--limit 8]` |
| `kipo_ip_get_section` | 특정 섹션·조문·기준쪽·단면(`p.N`) 원문 조회 | `section <doc_id> <ref> [--page N]` |
| `kipo_ip_design_articles` | 2026 디자인 물품류별 물품목록(로카르노 15판) 검색·Exact-Match 검증 | `design-articles "<물품명>" [--class-no 01]` |
| `kipo_ip_tm_group_guide` | 상표 유사군코드 통합 해설(교차류·기준·서비스업) | `tm-group <유사군코드>` |
| `kipo_ip_tm_class_notes` | 상표 NICE 13판 류 주해 및 복수유사군 매핑 | `tm-class <류번호>` |
