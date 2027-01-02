"""Zero-dependency stdio MCP server for unified official KIPO IP regulations hub."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from .engine import VALID_DOMAINS, GuidesHubEngine, resolve_default_guides_dir

SERVER_INFO = {
    "name": "kipo-guides-mcp",
    "version": "1.3.0",
}

SUPPORTED_PROTOCOL_VERSIONS = ("2025-03-26", "2024-11-05")

TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "kipo_ip_list_docs",
        "description": (
            "List all indexed official Korean IP primary regulations, examination guidelines, notices, manuals, "
            "and MCST/KCC generative AI copyright guides across 6 domains (patent, design, trademark, common, "
            "trial, copyright) with editions, source URLs, extraction methods, and counts."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "domain": {
                    "type": "string",
                    "enum": list(VALID_DOMAINS),
                    "description": "Optional domain filter (patent, design, trademark, common, trial, copyright).",
                }
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "kipo_ip_get_toc",
        "description": (
            "Retrieve the structured table of contents (chapters, articles, Q&A cases, page ranges) of any official "
            "document by doc_id (e.g. 'patent_exam', 'patent_tech_guide', 'fee_rules_20270101', 'patent_rules', "
            "'patent_forms', 'design_exam', 'tm_exam', 'registration_manual', 'trial_manual', 'copyright_ai_cases', "
            "'copyright_ai_fairuse', 'copyright_ai_registration', 'copyright_ai_dispute', 'copyright_ai_guide')."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "doc_id": {"type": "string", "description": "Document ID from kipo_ip_list_docs."},
                "filter_keyword": {"type": "string", "description": "Optional Korean/English keyword to filter TOC headings."},
            },
            "required": ["doc_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "kipo_ip_search",
        "description": (
            "Search across official Korean primary IP guidelines, directives, notices, manuals, and MCST/KCC "
            "generative AI copyright guides & Q&A cases (patent, design, trademark, common procedure/registration/fees, "
            "IPTAB trial, copyright). Always use this to cite official provisions with exact section/page citations "
            "instead of third-party blogs."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Korean or English search keywords."},
                "domains": {
                    "type": "array",
                    "items": {"type": "string", "enum": list(VALID_DOMAINS)},
                    "description": "Optional list of domains to search.",
                },
                "doc_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional list of specific doc_ids to search.",
                },
                "limit": {"type": "integer", "default": 12, "minimum": 1, "maximum": 50},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "kipo_ip_get_section",
        "description": (
            "Retrieve verbatim official text and formal citation of a specific chapter/section/article/page "
            "from any official KIPO document."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "doc_id": {"type": "string", "description": "Document ID (e.g. 'patent_exam', 'tm_priority_notice', 'trial_manual', 'copyright_ai_cases')."},
                "ref": {
                    "type": "string",
                    "description": "section_id (from TOC/search, e.g. 'S001', 'Q09', 'PART03'), article ('제6조'), tm_exam page code ('60213'), 'p.123', or heading keyword.",
                },
                "pdf_page": {"type": "integer", "description": "Optional specific PDF page inside a multi-page section."},
                "max_chars": {"type": "integer", "default": 16000, "minimum": 500, "maximum": 100000},
            },
            "required": ["doc_id", "ref"],
            "additionalProperties": False,
        },
    },
    {
        "name": "kipo_ip_design_articles",
        "description": (
            "Search and exact-match validate official MOIP (formerly KIPO) Design Article Names "
            "(디자인 물품류별 물품목록) with class_no, subgroup, Korean/English names, PDF page, and "
            "2027.1.1 Locarno 16th revision notice when applicable."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Korean or English design article name."},
                "class_no": {"type": "string", "description": "Optional design class filter (e.g. '01', '14')."},
                "limit": {"type": "integer", "default": 25, "minimum": 1, "maximum": 100},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "kipo_ip_tm_group_guide",
        "description": (
            "Unified KIPO Trademark similar-group guide (e.g. 'G390802', 'S0201'): combines 유사상품 심사기준 "
            "(니스 13판 별표 1 교차류 + 별표 2 범위·타류경계) and 서비스업 유사군코드 해설서 (정의·거래실정·제공자·수요자·대표업체)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "similar_group": {"type": "string", "description": "Similar group code (e.g. 'G390802', 'S0201')."},
                "class_no": {"type": "string", "description": "Optional NICE class filter (e.g. '09', '36')."},
                "include_examples": {"type": "boolean", "default": False},
                "examples_limit": {"type": "integer", "default": 50, "minimum": 1, "maximum": 500},
            },
            "required": ["similar_group"],
            "additionalProperties": False,
        },
    },
    {
        "name": "kipo_ip_tm_class_notes",
        "description": (
            "Retrieve KIPO Trademark NICE 13th class explanatory notes (류 제목, 특히 포함되는/포함되지 않는 상품, "
            "복수유사군 및 (구)코드 매핑)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "class_no": {"type": "string", "description": "NICE class number ('01'..'45')."}
            },
            "required": ["class_no"],
            "additionalProperties": False,
        },
    },
]


def _dispatch(engine: GuidesHubEngine, name: str, args: dict[str, Any]) -> Any:
    if name == "kipo_ip_list_docs":
        return engine.list_docs(domain=args.get("domain"))
    if name == "kipo_ip_get_toc":
        return engine.get_toc(doc_id=args["doc_id"], filter_keyword=args.get("filter_keyword"))
    if name == "kipo_ip_search":
        return engine.search_guides(
            query=args["query"],
            domains=args.get("domains"),
            doc_ids=args.get("doc_ids"),
            limit=int(args.get("limit", 12)),
        )
    if name == "kipo_ip_get_section":
        return engine.get_section(
            doc_id=args["doc_id"],
            ref=args["ref"],
            pdf_page=int(args["pdf_page"]) if args.get("pdf_page") is not None else None,
            max_chars=int(args.get("max_chars", 16000)),
        )
    if name == "kipo_ip_design_articles":
        return engine.search_design_articles(
            query=args["query"],
            class_no=args.get("class_no"),
            limit=int(args.get("limit", 25)),
        )
    if name == "kipo_ip_tm_group_guide":
        return engine.get_tm_group_guide(
            similar_group=args["similar_group"],
            class_no=args.get("class_no"),
            include_examples=bool(args.get("include_examples", False)),
            examples_limit=int(args.get("examples_limit", 50)),
        )
    if name == "kipo_ip_tm_class_notes":
        return engine.get_tm_class_notes(class_no=args["class_no"])
    raise ValueError(f"Unknown tool: {name}")


def _write_msg(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def handle_request(engine: GuidesHubEngine, msg: dict[str, Any]) -> dict[str, Any] | None:
    method = msg.get("method")
    req_id = msg.get("id")
    params = msg.get("params") or {}
    if req_id is None:
        return None
    if method == "initialize":
        cv = str(params.get("protocolVersion", "2024-11-05"))
        proto = cv if cv in SUPPORTED_PROTOCOL_VERSIONS else "2024-11-05"
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"protocolVersion": proto, "capabilities": {"tools": {}}, "serverInfo": SERVER_INFO},
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOL_DEFINITIONS}}
    if method == "tools/call":
        try:
            data = _dispatch(engine, params.get("name", ""), params.get("arguments") or {})
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False, indent=2)}], "isError": False},
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": f"Error: {exc}"}], "isError": True},
            }
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def run_mcp_stdio(guides_dir: str | Path | None = None) -> None:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            reconf(encoding="utf-8", errors="replace")
    engine = GuidesHubEngine(guides_dir=guides_dir if guides_dir is not None else resolve_default_guides_dir())
    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError as exc:
            _write_msg({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}})
            continue
        resp = handle_request(engine, msg)
        if resp is not None:
            _write_msg(resp)
