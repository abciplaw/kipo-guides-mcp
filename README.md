# KIPO Guides MCP (`kipo-guides-mcp`)

[![KIPO Guides MCP server](https://glama.ai/mcp/servers/abciplaw/kipo-guides-mcp/badges/score.svg)](https://glama.ai/mcp/servers/abciplaw/kipo-guides-mcp)

> **AI 에이전트가 사설 블로그 대신 지식재산처(MOIP, 구 특허청 KIPO)·국가법령정보센터·특허심판원 및 문화체육관광부·한국저작권위원회 6대 영역 58종 공식 1차 원전(생성형 AI 저작권 상담사례집 및 안내서 4종 · 「특허료 등의 징수규칙」 시행일별 3판 · 「특허법 시행규칙」 본문/별지서식 · 2027.1.1 시행 개정 포함)을 직접 조회하는 오픈소스 로컬 MCP 서버**  
> Open-source local builder, CLI, and zero-dependency stdio MCP server for 58 official Korean IP regulations & guides (including MCST/KCC Generative AI Copyright Q&A Casebook & 4 Guides, Patent Fee Rules split by effective date, Patent Act Enforcement Rules & official forms, and 2027.1.1 effective revisions) by **MOIP (Ministry of Intellectual Property, formerly KIPO)**, Korea National Law Information Center (`law.go.kr`), IPTAB, and **MCST / Korea Copyright Commission (`copyright.or.kr`)** — built and released by **[ABC특허법률사무소 (ABC IP LAW)](https://abcip.co.kr/?utm_source=github&utm_medium=readme&utm_campaign=kipo_guides_mcp)**. [English](#english)

> **Glama MCP Directory**: [glama.ai/mcp/servers/abciplaw/kipo-guides-mcp](https://glama.ai/mcp/servers/abciplaw/kipo-guides-mcp) — 도구 목록·품질 점수(Grade A) 확인 및 MCP Inspector 참고 페이지

---

## 왜 만들었는가?

실무에서 AI 에이전트에게 *"상표 우선심사 시 같은 유사군코드 지정상품 사용증빙 기준"*, *"재심사청구료 감면 여부와 2027.1.1 시행 징수규칙 별표 5 한도"*, *"특허법 시행규칙 별지 제9호서식(보정서) 수수료 기재요령"*, *"생성형 AI 학습의 저작권법상 공정이용 4요소 판단 및 AI 활용 저작물 등록 기준"*, *"2026년 로카르노 15판 디자인 정식 물품명칭"* 등을 물으면, 일반 웹검색에 의존한 에이전트는 **오래된 사설 블로그 글이나 불확실한 기억**을 출처로 삼아 잘못된 실무 안내를 하는 경우가 잦습니다.

**`abciplaw/kipo-guides-mcp`**는 지식재산처·국가법령정보센터·특허심판원 및 문화체육관광부·한국저작권위원회가 대국민 공개한 **6개 IP 영역 58종 공식 원전(PDF · HWPX · OLE HWP · DOCX · `law.go.kr` 법령/별표/서식 번들)**을 사용자 PC에서 직접 수집·구조화하여, Claude Code · Codex · Cursor · Antigravity · Claude Desktop 등 모든 MCP 호환 에이전트가 **정확한 문서명·판수/시행일·조항/별표/서식/사례번호·기준쪽·PDF 페이지 출처**와 함께 1차 원문을 즉시 조회할 수 있게 해줍니다.

---

## 저작권 및 공공누리(KOGL) 준수 설계

> **본 공개 저장소에는 지식재산처·한국저작권위원회 등 공공기관 공식 문서 원문이나 추출 텍스트(`raw_sources/`, `data_guides/`)가 1바이트도 포함되어 있지 않습니다.**

공식 원전을 전수 점검한 결과, 고시·훈령·공고문(저작권법 제7조 제2호)과 달리 **심판편람·디자인 심사기준·등록업무 편람·출원방식심사기준 및 한국저작권위원회 생성형 AI 저작권 안내서·상담사례집 등 간행물**에는 **공공누리 제3유형(변경금지)** 또는 **제4유형(상업적 이용금지 + 변경금지)** 및 무단복제·전재 금지 문구가 명시되어 있습니다.

따라서 본 프로젝트는 공공저작물 이용조건과 저작권법을 철저히 준수하기 위해 **다운로더·파서·검색 엔진·MCP 서버 소프트웨어만 오픈소스(Apache-2.0)로 공개**하며, `.gitignore`와 CI 테스트로 `raw_sources/`와 `data_guides/` 혼입을 차단합니다. 사용자는 본인 PC에서 지식재산처(`www.moip.go.kr`, 구 `www.kipo.go.kr`) · 국가법령정보센터(`www.law.go.kr`) · 한국저작권위원회(`www.copyright.or.kr`)로부터 직접 파일을 내려받아 로컬 색인을 생성해 참고 용도로 활용하며, 생성된 `data_guides/`를 외부에 재배포해서는 안 됩니다.

---

## 지원 공식 원전 (6대 IP 영역 · 총 58종)

| 영역 (`domain`) | 종수 | 주요 수록 원전 | 자동 수집 |
|---|---:|---|---|
| **특허·실용신안 (`patent`)** | **20종** | 특허·실용신안 심사기준*(문자 좌표 재정렬 적용)*, 기술분야별 심사실무가이드(2026.12, 제1부 인공지능~제18부 이차전지), **특허법 시행규칙(본문·부칙·별표 + 별지 제1~61호서식 기재요령 전문)**, 심사사무취급규정(훈령 제54호), 우선심사 고시(제2026-20호)·가이드·녹색기술·특구·첨단기술 공고 7종, 보정안 리뷰, IP5 AI 가이드, PCT 가이드·ISA/IPEA 가이드라인 | 20종 자동 |
| **디자인 (`design`)** | **11종** | 디자인 심사기준, 국내·국제 디자인 심사사무취급규정(훈령 제42·43호), 디자인 우선심사 고시, **디자인 물품류별 물품목록 (공식 클린 PDF 자동 판본 탐지 + 2027.1.1 시행 고시 제2026-23호 로카르노 제16판 조문별 제·개정이유서)**, 도면작성 가이드북, 신속심사 안내, 헤이그협정·방식심사규정·사용자 가이드 | 11종 자동 |
| **상표 (`trademark`)** | **12종** | 상표심사기준, 국내·국제 상표 심사사무취급규정(훈령 제39·40호), **유사상품 심사기준 (니스 13판 책자 PDF 자동 판본 탐지 + 2027.1.1 시행 예규 제9호 총칙 전문 `.hwpx`)**, **2027.1.1 시행 상품의 명칭과 류 구분에 관한 고시 (고시 제2026-27호 전문 `.hwpx`)**, 마드리드 사무취급규정·길라잡이(설명/서식)·분류 심사지침서 + *(선택 로컬 배치 2종: 상표 우선심사 고시 제2025-4호, 서비스업 유사군코드 해설서)* | 10종 자동 + 2종 선택 |
| **공통 절차·등록·수수료 (`common`)** | **9종** | **특허료 등의 징수규칙 시행일별 3판(2026.12.28. · 2027.01.01. · 2027.03.16. 시행 — 본문·부칙·별표 1~7·별지서식)**, 일괄심사 고시(제2026-15호), 출원방식심사기준, 등록업무 편람, 등록사무취급규정(훈령 제2호), 등록실무지침, 권리회복 심사 가이드라인 | 9종 자동 |
| **심판 (`trial`)** | **1종** | 특허심판원 심판편람 제14판 | 1종 자동 |
| **저작권 (`copyright`)** | **5종** | 문화체육관광부·한국저작권위원회 **생성형 AI 저작권 상담사례집(2026.12, PART 01~06 · `Q.01`~`Q.22` · 표준계약서)** *(2단 펼침 좌→우 자동 분리)* + 선행 안내서 4종: **저작물 학습 공정이용 안내서(2026.02)**, **저작권 등록 안내서(2025.06)**, **분쟁 예방 안내서(2025.06)**, **생성형 AI 저작권 안내서(2023.12)** | 5종 자동 |

> **선택 로컬 배치 2종, 시행일별 법령 분리 및 2027.1.1 판본 자동 탐지 안내**:
> - `상표등록출원의 우선심사신청에 관한 고시(제2025-4호)`(국가법령정보센터 `law.go.kr`)와 `서비스업 유사군코드 해설서`(지식재산처 상표분류 안내)는 고정 첨부 URL이 별도 제공되지 않아, `~/Downloads/` 또는 `raw_sources/trademark/`에 해당 공식 PDF를 두면 자동 인식되며, 없더라도 나머지 **56종이 오류 없이 정상 다운로드·빌드**됩니다.
> - 「특허료 등의 징수규칙」(총리령 제2182호)은 개정 규정의 시행일이 다르므로 `fee_rules_20261228`, `fee_rules_20270101`, `fee_rules_20270316` 3판으로 분리 색인하여 시행일 혼동을 방지합니다. HWP5 이진 표의 병합셀(`rowSpan`/`colSpan`)을 자동 전개해 별표·서식 기재요령을 단행 가독성으로 추출합니다.
> - `kipo_guides.py download`는 지식재산처(`www.moip.go.kr`) 간행물·심사기준 페이지의 최신 판본을 실행 시 동적으로 확인합니다. 2027.1.1 시행 개정 원전 중 클린 원문이 게시된 `예규 제9호(유사상품 심사기준 총칙)`, `고시 제2026-27호(상품의 명칭과 류 구분에 관한 고시)`, `고시 제2026-23호(물품류별 물품목록 로카르노 제16판 제·개정이유서)`는 즉시 수집·색인되며, 추후 간행물 페이지(`SCD0201119`)에 2027 클린 책자 PDF가 게시되면 코드 수정 없이 최신판으로 자동 전환됩니다.

---

## 빠른 시작 (Quick Start)

### 1단계: 저장소 클론 및 빌드 의존성 설치 (최초 1회)

런타임 조회와 MCP 서버 실행은 **Python 3.10+ 표준 라이브러리만** 사용합니다. 최초 1회 PDF/HWP 파싱 빌드 시에만 사용자가 `pymupdf`(AGPL-3.0, 본 저장소 미번들)와 `olefile`을 직접 설치해 사용합니다.

```bash
git clone https://github.com/abciplaw/kipo-guides-mcp.git
cd kipo-guides-mcp
pip install pymupdf olefile
```

### 2단계: 공식 원전 로컬 다운로드 및 구조화 색인 빌드

```bash
python -B kipo_guides.py download
python -B kipo_guides.py build
```

- **Windows 10/11 환경 (권장)**: 커스텀 폰트 인코딩(Broken CMap) 또는 윤곽선화 PDF(출원방식심사기준·등록실무지침·마드리드 길라잡이·헤이그 사용자 가이드·도면 가이드북 등)를 **Windows 내장 한국어 OCR(`Windows.Media.Ocr`)**로 추가 설치 없이 자동 복구하며, 모든 출처에 `[WinOCR]`을 투명하게 표기합니다.
- **macOS / Linux 환경**: 네이티브 텍스트 PDF · HWPX · OLE HWP · DOCX 원전은 정상 빌드되며, Broken CMap 전용 PDF 복구만 Windows 내장 OCR이 필요합니다.
- **한글-인쇄 PDF 글자 좌표 재정렬**: `Microsoft: Print To PDF`로 생성된 심사기준 PDF(`patent_exam` · `patent_amend_review`)에서 한글과 숫자·괄호 스트림이 분리돼 조항번호(`제79조` 등)가 줄바꿈 탈락하는 현상을 문자 단위 `rawdict` 시각 좌표 정렬로 자동 복구합니다.
- **데이터 경로 커스터마이징**: 환경변수 `KIPO_GUIDES_DATA_DIR`로 별도 `data_guides/` 경로를 지정할 수 있습니다.

### 3단계: CLI 빠른 조회 예시

```bash
python -B kipo_guides.py list --domain patent
python -B kipo_guides.py toc patent_exam --filter 진보성
python -B kipo_guides.py search "진보성 판단 선행발명 결합" --domains patent
python -B kipo_guides.py section fee_rules_20270101 별표5
python -B kipo_guides.py section patent_forms 별지제9호서식
python -B kipo_guides.py search "부분디자인 유사판단" --domains design
python -B kipo_guides.py design-articles "아이스크림"
python -B kipo_guides.py tm-group G390802
python -B kipo_guides.py tm-class 09
python -B kipo_guides.py search "AI 학습 공정이용 4요소" --domains copyright
python -B kipo_guides.py section copyright_ai_cases Q09
```

---

## AI 에이전트 MCP 서버 연동

### Claude Code
```bash
claude mcp add -s user kipo-guides-mcp -- python -B "/path/to/kipo-guides-mcp/kipo_guides.py" mcp
```
*(플러그인 매니페스트 `.claude-plugin/plugin.json`, `.mcp.json`, 공용 스킬 `skills/kipo-official-guides/SKILL.md`가 함께 포함되어 있습니다.)*

### Codex (`~/.codex/config.toml`)
```toml
[mcp_servers.kipo-guides-mcp]
command = "python"
args = ["-B", "/path/to/kipo-guides-mcp/kipo_guides.py", "mcp"]
```

### Antigravity / Cursor / Claude Desktop (`mcpServers` JSON)
```json
{
  "mcpServers": {
    "kipo-guides-mcp": {
      "command": "python",
      "args": ["-B", "/path/to/kipo-guides-mcp/kipo_guides.py", "mcp"],
      "env": {
        "PYTHONIOENCODING": "utf-8"
      }
    }
  }
}
```

---

## 제공 MCP 도구 7종

| 도구 이름 | 기능 |
|---|---|
| `kipo_ip_list_docs` | 6개 영역 공식 원전 목록·판수·출처 URL 조회 |
| `kipo_ip_get_toc` | 문서별 부/장/조문/사례/페이지 목차 검색 |
| `kipo_ip_search` | 6개 영역 통합·도메인별·문서별 키워드 검색 및 공식 출처 반환 |
| `kipo_ip_get_section` | 특정 섹션·조문(`제2조`·`제6조`)·사례(`Q09`)·별표(`별표5`)·별지서식(`별지제9호서식`)·기준쪽(`60213`)·단면(`p.50`) 원문 전문 조회 |
| `kipo_ip_design_articles` | 2026 디자인 물품류별 물품목록(로카르노 15판) 검색 및 Exact-Match 검증 |
| `kipo_ip_tm_group_guide` | 상표 유사군코드 통합 해설(교차류 매핑 + 범위·타류경계 + 서비스업 해설서) |
| `kipo_ip_tm_class_notes` | 상표 NICE 13판 류 주해(`특히 포함/미포함`, 복수유사군, `(구)` 코드) |

---

## 테스트 및 정기 점검

```bash
python -B -m unittest discover -s tests -v
```
*(네트워크나 사전 다운로드 없이 합성 픽스처 기반으로 엔진·다운로더 스펙·MCP 7종 프로토콜 및 공공누리 무원문 준수를 검증하며, GitHub Actions CI가 변경 시 및 매월 자동 점검을 수행합니다.)*

---

## ABC IP LAW 오픈소스 IP 툴킷 & 원격 커넥터

| 저장소 / 서비스 | 대상 | 핵심 기능 |
|---|---|---|
| **[abciplaw/startup-ip-skills](https://github.com/abciplaw/startup-ip-skills)** | 스타트업·개발팀 | 실행 코드 0줄·네트워크 0 보안 보증 특허 포트폴리오 발굴 + 선행상표 검색(키프리스 검색식) 스킬 |
| **[abciplaw/kipo-guides-mcp](https://github.com/abciplaw/kipo-guides-mcp)** *(현재 저장소)* | 변리사·IP팀·개발자 | 지식재산처·국가법령정보센터·특허심판원·문화체육관광부/한국저작권위원회 6대 영역 58종 공식 심사기준·징수규칙(시행일별 3판)·특허법 시행규칙/별지서식·2027.1.1 개정·생성형 AI 저작권 상담사례집/안내서 4종 로컬 MCP 서버 & CLI |
| **[abciplaw/korean-ip-skills](https://github.com/abciplaw/korean-ip-skills)** | IP 실무자·연구자 | 근거 검증(`source-verification`)·수정 범위 통제(`change-control`) 등 한국 IP 실무 워크플로 |
| **[abcip.co.kr AI 커넥터 (원격 MCP)](https://abcip.co.kr/ai-connector?utm_source=github&utm_medium=readme&utm_campaign=kipo_guides_mcp)** | Claude·ChatGPT·Codex 사용자 | 설치 없이 `https://abcip.co.kr/mcp` 연결로 사무소 정보·비용 원칙 확인 및 변리사 상담 접수 |

## 문의 및 신규성 보호 안내

- **공개 Issues·PR 제한 안내**: 출원 전 발명이나 사건 정보가 공개 게시판에 실수로 올라가면 공지로 간주되어 **특허 신규성을 상실할 위험**이 있습니다. 이용자 보호를 위해 공개 Issues·PR 작성은 제한하며, 모든 버그 제보·개선 의견·원전 URL 변경 알림·상담 문의는 비공개 메일로 받습니다.
- **비공개 메일**: `abcip@abcip.co.kr`
- **홈페이지**: [abcip.co.kr](https://abcip.co.kr/?utm_source=github&utm_medium=readme&utm_campaign=kipo_guides_mcp) · AI 에이전트 안내: [abcip.co.kr/llms.txt](https://abcip.co.kr/llms.txt)

---

## English

**KIPO Guides MCP** (`abciplaw/kipo-guides-mcp`) is an open-source local builder, CLI, and zero-dependency stdio MCP server for **58 official Korean intellectual property examination guidelines, statutory rules, official forms, notices, directives, manuals, and generative AI copyright guides** (including the MCST/KCC Generative AI Copyright Q&A Casebook & 4 Guides, Patent Fee Rules split by effective date, Patent Act Enforcement Rules with all official forms & filing instructions, and 2027.1.1-effective MOIP revisions) published by **MOIP (Ministry of Intellectual Property, formerly KIPO)**, Korea National Law Information Center (`law.go.kr`), IPTAB, and **MCST / Korea Copyright Commission (`copyright.or.kr`)** across six domains: Patent/Utility Model (20), Design including Locarno 15th/16th notices (11), Trademark including NICE 13th similar-group guidelines & 2027.1.1 Rule No. 9 / Notice 2026-27 (12), Common Procedure, Registration & Fees (9), IPTAB Trial Manual (1), and Generative AI Copyright (5).

- **MOIP / KIPO Naming Note**: Korea's patent office transitioned from KIPO to **MOIP (Ministry of Intellectual Property, `www.moip.go.kr`)** in October 2025. The repository keeps `kipo-guides-mcp` for search continuity while indexing the latest MOIP/law.go.kr/IPTAB/KCC official publications.
- **KOGL & Copyright Compliance**: No official MOIP/KIPO/law.go.kr/KCC documents or extracted databases are redistributed in this repository. Users download official files directly from `www.moip.go.kr` (formerly `www.kipo.go.kr`), `www.law.go.kr`, and `www.copyright.or.kr` and build their local index (`data_guides/`).
- **Zero Runtime Dependencies**: The search engine and 7-tool stdio MCP server run on Python 3.10+ standard library only (`pymupdf` and `olefile` are optional build-time dependencies installed by the user).
- **Confidentiality & Novelty Protection**: To prevent accidental public disclosure of unpublished inventions, public GitHub issues/PRs are restricted. Please send bug reports or inquiries privately to `abcip@abcip.co.kr`.

---

## 라이선스 및 제작

- **라이선스**: [Apache License 2.0](LICENSE) (재배포 시 [`NOTICE`](NOTICE) 보존 필요; `ABC특허법률사무소`·`ABC IP LAW`·`abciplaw` 명칭과 로고 제외)
- **개발 및 공개**: **[ABC특허법률사무소 (ABC IP LAW)](https://abcip.co.kr/?utm_source=github&utm_medium=readme&utm_campaign=kipo_guides_mcp)**  
  본 도구는 공식 1차 원전 검색 보조 소프트웨어이며, 개별 사건의 법적 판단·등록 가능성·침해 여부 판단은 반드시 변리사의 전문 검토를 거쳐야 합니다.
