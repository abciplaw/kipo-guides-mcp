"""CLI entrypoint for unified KIPO official IP regulations hub."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .downloader import DEFAULT_RAW_DIR, collect_all_sources
from .engine import VALID_DOMAINS, GuidesHubEngine, resolve_default_guides_dir
from .mcp_server import run_mcp_stdio
from .parsers import build_all_documents


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            reconf(encoding="utf-8", errors="replace")


def _print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def _csv(raw: str | None) -> list[str] | None:
    if not raw:
        return None
    items = [s.strip() for s in raw.split(",") if s.strip()]
    return items or None


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="kipo_guides",
        description="Unified Official Korean IP Regulations & Guidelines CLI (Patent, Design, Trademark, Common, Trial, Copyright)",
    )
    sub = p.add_subparsers(dest="command", required=True)

    p_dl = sub.add_parser("download", help="Download official MOIP (formerly KIPO) PDFs/HWPXs into raw_sources/")
    p_dl.add_argument("--raw-dir", type=Path, default=DEFAULT_RAW_DIR)
    p_dl.add_argument("--guides-dir", type=Path, default=None)
    p_dl.add_argument("--doc", help="Optional comma-separated doc_ids to download incrementally")
    p_dl.add_argument("--no-resolve-latest", action="store_true", help="Disable live MOIP page edition discovery")
    p_dl.add_argument("--force", action="store_true")

    p_b = sub.add_parser("build", help="Parse all raw_sources/ files into structured data_guides/")
    p_b.add_argument("--raw-dir", type=Path, default=DEFAULT_RAW_DIR)
    p_b.add_argument("--guides-dir", type=Path, default=None)
    p_b.add_argument("--doc", help="Optional comma-separated doc_ids to rebuild incrementally")

    p_ls = sub.add_parser("list", help="List indexed official KIPO documents")
    p_ls.add_argument("--domain", choices=list(VALID_DOMAINS), default=None)
    p_ls.add_argument("--guides-dir", type=Path, default=None)
    p_ls.add_argument("--json", action="store_true", dest="as_json")

    p_toc = sub.add_parser("toc", help="Show structured table of contents of a document")
    p_toc.add_argument("doc_id")
    p_toc.add_argument("--filter", default=None)
    p_toc.add_argument("--guides-dir", type=Path, default=None)
    p_toc.add_argument("--json", action="store_true", dest="as_json")

    p_s = sub.add_parser("search", help="Search across all 6 Korean IP domains")
    p_s.add_argument("query")
    p_s.add_argument("--domains", help="Comma-separated domains (patent,design,trademark,common,trial,copyright)")
    p_s.add_argument("--docs", help="Comma-separated doc_ids")
    p_s.add_argument("--limit", type=int, default=12)
    p_s.add_argument("--guides-dir", type=Path, default=None)
    p_s.add_argument("--json", action="store_true", dest="as_json")

    p_sec = sub.add_parser("section", help="Read verbatim section/article/page from an official KIPO doc")
    p_sec.add_argument("doc_id")
    p_sec.add_argument("ref")
    p_sec.add_argument("--page", type=int, default=None)
    p_sec.add_argument("--max-chars", type=int, default=16000)
    p_sec.add_argument("--guides-dir", type=Path, default=None)
    p_sec.add_argument("--json", action="store_true", dest="as_json")

    p_da = sub.add_parser("design-articles", help="Search MOIP Design Articles List (디자인 물품류별 물품목록)")
    p_da.add_argument("query")
    p_da.add_argument("--class-no", default=None)
    p_da.add_argument("--limit", type=int, default=25)
    p_da.add_argument("--guides-dir", type=Path, default=None)
    p_da.add_argument("--json", action="store_true", dest="as_json")

    p_tg = sub.add_parser("tm-group", help="Trademark unified similar-group guide")
    p_tg.add_argument("similar_group")
    p_tg.add_argument("--class-no", default=None)
    p_tg.add_argument("--include-examples", action="store_true")
    p_tg.add_argument("--guides-dir", type=Path, default=None)
    p_tg.add_argument("--json", action="store_true", dest="as_json")

    p_tc = sub.add_parser("tm-class", help="Trademark NICE 13th class notes")
    p_tc.add_argument("class_no")
    p_tc.add_argument("--guides-dir", type=Path, default=None)
    p_tc.add_argument("--json", action="store_true", dest="as_json")

    p_mcp = sub.add_parser("mcp", help="Run stdio MCP server")
    p_mcp.add_argument("--guides-dir", type=Path, default=None)

    return p


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    args = build_parser().parse_args(argv)
    guides_dir = args.guides_dir if args.guides_dir is not None else resolve_default_guides_dir()

    if args.command == "download":
        res = collect_all_sources(
            raw_dir=args.raw_dir,
            guides_dir=guides_dir,
            force=args.force,
            only_doc_ids=_csv(args.doc),
            resolve_latest=not args.no_resolve_latest,
        )
        _print_json({k: res[k] for k in ("total_sources", "total_errors", "total_raw_size_mb", "by_domain")})
        return 0 if res["total_errors"] == 0 else 2

    if args.command == "build":
        res = build_all_documents(raw_dir=args.raw_dir, guides_dir=guides_dir, only_doc_ids=_csv(args.doc))
        _print_json({k: res[k] for k in ("total_documents", "total_chunks", "data_guides_size_mb", "largest_file", "validation_checks", "all_checks_passed")})
        return 0 if res["all_checks_passed"] else 2

    if args.command == "mcp":
        run_mcp_stdio(guides_dir=guides_dir)
        return 0

    eng = GuidesHubEngine(guides_dir=args.guides_dir)
    if args.command == "list":
        res = eng.list_docs(domain=args.domain)
        if args.as_json:
            _print_json(res)
        else:
            print(f"=== 공식 IP 규정·안내서 통합 허브 ({res['total_documents']}종) ===")
            for d in res["documents"]:
                print(f"  [{d['domain']:9s}] {d['doc_id']:26s} | {d['title']} ({d['edition']}) | {d['section_count']}섹션 | {d['extraction_method']}")
        return 0

    if args.command == "toc":
        res = eng.get_toc(args.doc_id, filter_keyword=args.filter)
        if args.as_json:
            _print_json(res)
        else:
            print(f"=== {res['title']} ({res['edition']}) [{res['section_count']}섹션] ===")
            for s in res["sections"]:
                print(f"  [{s['section_id']}] {s['hierarchy']} (p.{s['pdf_page_start']}~{s['pdf_page_end']})")
        return 0

    if args.command == "search":
        res = eng.search_guides(args.query, domains=_csv(args.domains), doc_ids=_csv(args.docs), limit=args.limit)
        if args.as_json:
            _print_json(res)
        else:
            print(f"검색 '{res['query']}' -> {res['count']}/{res['total_matches']}건 ({res['elapsed_ms']} ms)")
            for i, r in enumerate(res["results"], 1):
                print(f"\n[{i}] ({r['domain']}|{r['doc_id']}:{r['section_id']} | score={r['score']}) {r['citation']}")
                print(f"    {r['snippet']}")
                print(f"    -> {r['followup_hint']}")
        return 0

    if args.command == "section":
        res = eng.get_section(args.doc_id, args.ref, pdf_page=args.page, max_chars=args.max_chars)
        if args.as_json:
            _print_json(res)
        else:
            print(f"=== {res['citation']} ===")
            print(res["text"])
        return 0

    if args.command == "design-articles":
        res = eng.search_design_articles(args.query, class_no=args.class_no, limit=args.limit)
        if args.as_json:
            _print_json(res)
        else:
            print(f"디자인 물품목록 검색 '{res['query']}' -> {res['count']}/{res['total_matches']}건 (exact={res['exact_match_found']})")
            for a in res["results"]:
                print(f"  [{a['code']}|{a['class_name']}] {a['ko_name']} ({a['en_name']}) [p.{a['pdf_page']}]")
        return 0

    if args.command == "tm-group":
        res = eng.get_tm_group_guide(args.similar_group, class_no=args.class_no, include_examples=args.include_examples)
        _print_json(res)
        return 0

    if args.command == "tm-class":
        _print_json(eng.get_tm_class_notes(args.class_no))
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
