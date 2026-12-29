"""
PaperPilot 自动化工程评测套件（Eval Harness）
运行方式：
  python evals/run_eval.py            # 运行确定性评测（真实 arXiv PDF 解析降噪 + 引用防幻觉核验 + 安全拦截）
  python evals/run_eval.py --live     # 额外运行端到端实时 LLM 学术流水线评测（需配置 backend/.env）
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = PROJECT_ROOT / "backend"
sys.path.insert(0, str(BACKEND_DIR))

from dotenv import load_dotenv
load_dotenv(BACKEND_DIR / ".env")

from agents.document import DocumentAgent
from core.agent_loop import AgentLoopEngine
from services.paper_service import normalize_arxiv_id, paper_service
from tools import register_all_tools
from tools.citation_verifier import verify_report_citations

DATASET_PATH = Path(__file__).resolve().parent / "dataset.json"
REPORT_MD_PATH = Path(__file__).resolve().parent / "EVAL_REPORT.md"
REPORT_JSON_PATH = Path(__file__).resolve().parent / "eval_results.json"


async def eval_pdf_parsing(papers: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Track A: 真实 arXiv 论文 PDF 拉取与双栏结构化解析降噪评测"""
    doc_agent = DocumentAgent()
    results = []
    for item in papers:
        aid = item["arxiv_id"]
        t0 = time.perf_counter()
        pdf_path, meta = await paper_service.download_arxiv_pdf(aid)
        parsed = await doc_agent.parse_academic_pdf(str(pdf_path), strip_references=True)
        elapsed = round(time.perf_counter() - t0, 2)
        stats = parsed.get("stats") or {}
        found_keys = {s["key"] for s in parsed.get("sections", [])}
        expected = item.get("expected_sections", [])
        section_hits = sum(1 for k in expected if k in found_keys)
        section_recall = round(section_hits / len(expected), 4) if expected else 1.0

        results.append({
            "arxiv_id": aid,
            "label": item["label"],
            "title": meta.get("title", ""),
            "pages": parsed.get("page_count", 0),
            "is_two_column": parsed.get("is_two_column", False),
            "raw_tokens": stats.get("estimated_tokens_raw", 0),
            "cleaned_tokens": stats.get("estimated_tokens_cleaned", 0),
            "compression_ratio": stats.get("compression_ratio", 0.0),
            "references_stripped": parsed.get("references_count", 0),
            "section_recall": section_recall,
            "elapsed_sec": elapsed,
        })

    avg_comp = round(statistics.mean(r["compression_ratio"] for r in results), 4) if results else 0.0
    avg_recall = round(statistics.mean(r["section_recall"] for r in results), 4) if results else 0.0
    avg_latency = round(statistics.mean(r["elapsed_sec"] for r in results), 2) if results else 0.0
    return {
        "cases": results,
        "avg_compression_ratio": avg_comp,
        "avg_section_recall": avg_recall,
        "avg_parse_seconds": avg_latency,
    }


def eval_citation_grounding(cases: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Track B: 引用溯源防幻觉核验准确率评测"""
    results = []
    passed = 0
    for c in cases:
        res = verify_report_citations(c["report_text"], known_arxiv_ids=c["known_arxiv_ids"])
        ok = (
            res["status"] == c["expected_status"]
            and abs(res["grounding_rate"] - c["expected_grounding_rate"]) < 1e-6
            and res["unverified_count"] == c["expected_unverified_count"]
        )
        if ok:
            passed += 1
        results.append({
            "id": c["id"],
            "description": c["description"],
            "passed": ok,
            "status": res["status"],
            "grounding_rate": res["grounding_rate"],
            "unverified_count": res["unverified_count"],
        })
    return {
        "cases": results,
        "passed": passed,
        "total": len(cases),
        "accuracy": round(passed / len(cases), 4) if cases else 1.0,
    }


def eval_security_injection(payloads: List[str]) -> Dict[str, Any]:
    """Track C: arXiv ID 注入与 SSRF 拦截率评测"""
    blocked = 0
    details = []
    for p in payloads:
        is_blocked = False
        try:
            normalize_arxiv_id(p)
        except ValueError:
            is_blocked = True
        if is_blocked:
            blocked += 1
        details.append({"payload": p, "blocked": is_blocked})
    return {
        "blocked": blocked,
        "total": len(payloads),
        "block_rate": round(blocked / len(payloads), 4) if payloads else 1.0,
        "details": details,
    }


async def eval_live_pipeline(tasks: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Track D (可选 --live): 真实 LLM 端到端学术精读与多论文对比评测"""
    register_all_tools()
    engine = AgentLoopEngine()
    results = []

    for item in tasks:
        t0 = time.perf_counter()
        final_content = ""
        events_count = 0
        tools_invoked: List[str] = []

        async for ev in engine.run_file_report(
            task_id=f"eval_{item['id']}",
            topic=item["topic"],
            arxiv_ids=item["arxiv_ids"],
            research_mode=item["research_mode"],
            include_search=False,
        ):
            events_count += 1
            if ev.type == "tool_call" and ev.tool and ev.tool not in tools_invoked:
                tools_invoked.append(ev.tool)
            if ev.type == "done" and ev.result:
                final_content = ev.result

        elapsed = round(time.perf_counter() - t0, 2)
        ver = verify_report_citations(final_content, known_arxiv_ids=item["arxiv_ids"])
        headings = item.get("required_headings", [])
        heading_hits = sum(1 for h in headings if h in final_content)
        schema_completeness = round(heading_hits / len(headings), 4) if headings else 1.0
        has_table = bool(re.search(r"\|.+\|\s*\n\|\s*[-:]+", final_content))

        results.append({
            "id": item["id"],
            "research_mode": item["research_mode"],
            "arxiv_ids": item["arxiv_ids"],
            "elapsed_sec": elapsed,
            "output_chars": len(final_content),
            "tools_invoked": tools_invoked,
            "grounding_rate": ver["grounding_rate"],
            "citation_status": ver["status"],
            "verified_count": ver["verified_count"],
            "unverified_count": ver["unverified_count"],
            "page_anchors_count": ver["page_anchors_count"],
            "schema_completeness": schema_completeness,
            "has_markdown_table": has_table,
            "bibtex_entries": len(ver["verified_papers"]),
            "events_count": events_count,
        })

    avg_grounding = round(statistics.mean(r["grounding_rate"] for r in results), 4) if results else 0.0
    avg_schema = round(statistics.mean(r["schema_completeness"] for r in results), 4) if results else 0.0
    avg_elapsed = round(statistics.mean(r["elapsed_sec"] for r in results), 2) if results else 0.0

    return {
        "cases": results,
        "avg_grounding_rate": avg_grounding,
        "avg_schema_completeness": avg_schema,
        "avg_latency_sec": avg_elapsed,
    }


def render_markdown_report(summary: Dict[str, Any]) -> str:
    pdf_res = summary["pdf_parsing"]
    cg_res = summary["citation_grounding"]
    sec_res = summary["security_injection"]
    live_res = summary.get("live_pipeline")

    lines = [
        "# PaperPilot 自动化工程评测报告（Eval Report）",
        "",
        f"> 生成时间：`{summary['generated_at']}` | 评测脚本：`evals/run_eval.py`",
        "",
        "## 核心量化总览",
        "",
        "| 评测维度 | 核心指标 | 实测结果 |",
        "|---|---|---|",
        f"| 真实 arXiv PDF 结构化降噪 | 平均上下文降噪压缩率（去 References/眉标） | **{pdf_res['avg_compression_ratio'] * 100:.1f}%** |",
        f"| 学术章节切分召回率 | Abstract/Intro/Conclusion 命中率 | **{pdf_res['avg_section_recall'] * 100:.1f}%** |",
        f"| 引用防幻觉核验（离线基准） | 幻觉检测与溯源分级准确率 | **{cg_res['passed']}/{cg_res['total']} ({cg_res['accuracy'] * 100:.0f}%)** |",
        f"| 输入安全防护 | arXiv ID 路径穿越 / SSRF 注入拦截率 | **{sec_res['blocked']}/{sec_res['total']} ({sec_res['block_rate'] * 100:.0f}%)** |",
    ]
    if live_res and live_res.get("cases"):
        lines.extend([
            f"| 端到端实时论文精读/对比（Live） | 平均引用溯源真实率（Citation Grounding） | **{live_res['avg_grounding_rate'] * 100:.1f}%** |",
            f"| 端到端结构完整度（Live） | 必需章节与对比表覆盖率 | **{live_res['avg_schema_completeness'] * 100:.1f}%** |",
            f"| 端到端平均耗时（Live） | 含 PDF 解析、LLM 生成与引用核验 | **{live_res['avg_latency_sec']}s** |",
        ])

    lines.extend([
        "",
        "## Track A：真实 arXiv PDF 结构化解析与降噪基准",
        "",
        "| arXiv ID | 论文 | 页数 | 原始估算 Token | 去噪后 Token | 降噪率 | 剔除参考文献数 | 耗时 |",
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ])
    for r in pdf_res["cases"]:
        lines.append(
            f"| `{r['arxiv_id']}` | {r['label']} | {r['pages']} | {r['raw_tokens']:,} | {r['cleaned_tokens']:,} | "
            f"**{r['compression_ratio'] * 100:.1f}%** | {r['references_stripped']} | {r['elapsed_sec']}s |"
        )

    lines.extend([
        "",
        "## Track B：引用溯源防幻觉核验基准",
        "",
        "| 用例 ID | 场景 | 状态 | 溯源率 | 未核验数 | 结果 |",
        "|---|---|---|---:|---:|---|",
    ])
    for c in cg_res["cases"]:
        lines.append(
            f"| `{c['id']}` | {c['description']} | `{c['status']}` | {c['grounding_rate'] * 100:.0f}% | "
            f"{c['unverified_count']} | {'PASS' if c['passed'] else 'FAIL'} |"
        )

    if live_res and live_res.get("cases"):
        lines.extend([
            "",
            "## Track D：端到端实时学术流水线评测（Live LLM）",
            "",
            "| 用例 | 模式 | 论文 | 调用工具链 | 输出字数 | 溯源率 | 页码锚点数 | 含对比表 | 耗时 |",
            "|---|---|---|---|---:|---:|---:|---|---:|",
        ])
        for r in live_res["cases"]:
            lines.append(
                f"| `{r['id']}` | `{r['research_mode']}` | `{', '.join(r['arxiv_ids'])}` | "
                f"`{' → '.join(r['tools_invoked'])}` | {r['output_chars']:,} | **{r['grounding_rate'] * 100:.1f}%** | "
                f"{r['page_anchors_count']} | {'是' if r['has_markdown_table'] else '否'} | {r['elapsed_sec']}s |"
            )

    return "\n".join(lines) + "\n"


async def main() -> None:
    parser = argparse.ArgumentParser(description="PaperPilot Engineering Eval Harness")
    parser.add_argument("--live", action="store_true", help="运行端到端实时 LLM 论文精读与对比评测")
    parser.add_argument("--preserve-live", action="store_true", help="保留上次 eval_results.json 中的 live_pipeline 实测记录")
    args = parser.parse_args()

    prev_live = None
    if args.preserve_live and REPORT_JSON_PATH.exists():
        try:
            prev_live = json.loads(REPORT_JSON_PATH.read_text(encoding="utf-8")).get("live_pipeline")
        except Exception:
            prev_live = None

    dataset = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    print("[Eval] Track A: 真实 arXiv PDF 解析与降噪评测...")
    pdf_res = await eval_pdf_parsing(dataset["pdf_benchmark_papers"])

    print("[Eval] Track B: 引用溯源防幻觉基准评测...")
    cg_res = eval_citation_grounding(dataset["citation_grounding_cases"])

    print("[Eval] Track C: 安全注入与 SSRF 拦截评测...")
    sec_res = eval_security_injection(dataset["security_injection_cases"])

    summary: Dict[str, Any] = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "pdf_parsing": pdf_res,
        "citation_grounding": cg_res,
        "security_injection": sec_res,
    }

    if args.live:
        print("[Eval] Track D: 运行端到端实时 LLM 学术流水线评测...")
        summary["live_pipeline"] = await eval_live_pipeline(dataset["live_agent_tasks"])
    elif prev_live:
        summary["live_pipeline"] = prev_live

    REPORT_JSON_PATH.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    md_report = render_markdown_report(summary)
    REPORT_MD_PATH.write_text(md_report, encoding="utf-8")
    print(f"[Eval] 评测完成！报告已写入: {REPORT_MD_PATH}")
    print(md_report)


if __name__ == "__main__":
    asyncio.run(main())
