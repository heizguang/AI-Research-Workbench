"""
PaperPilot 大规模工程化自动化评测套件（Eval Harness v2.0）
评测覆盖 5 大维度：
  - Track A: 100 篇真实跨学科 arXiv PDF 结构化解析基准（初版基线 vs 双栏重排优化版真实对照）
  - Track B: 300 条 6 大类引用防幻觉对抗基准（合法 / 伪造ID / 作者年份冲突 / 页码越界 / 跨论文污染 / 无引用）
  - Track C: 50 条 4 大类安全对抗拦截基准（arXiv SSRF / 路径穿越 / AST 沙箱逃逸 / URL 注入）
  - Track D: 50 并发协程上下文隔离（ContextVar）与 SSE 断线重放压测
  - Track E: 可选 --live 实时端到端 LLM 精读与多论文对比评测

运行方式：
  python evals/run_eval.py                 # 运行全量确定性评测（100 PDF + 300 引用 + 50 安全 + 50 并发）
  python evals/run_eval.py --preserve-live # 保留已有 live 实测记录
  python evals/run_eval.py --live          # 额外运行实时 LLM 端到端评测
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import statistics
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

import pymupdf as fitz

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = PROJECT_ROOT / "backend"
sys.path.insert(0, str(BACKEND_DIR))

from dotenv import load_dotenv
load_dotenv(BACKEND_DIR / ".env")

from agents.document import DocumentAgent, parse_academic_pdf_sync
from core.agent_loop import AgentLoopEngine, LoopEvent, _TaskStreamChannel
from core.tool_registry import ToolRegistry
from services.agent_reach_service import _is_safe_http_url
from services.paper_service import normalize_arxiv_id, paper_service
from tools import register_all_tools
from tools.citation_verifier import verify_report_citations
from tools.code_runner import RunCodeTool
from tools.file_ops import ReadFileTool

DATASET_PATH = Path(__file__).resolve().parent / "dataset.json"
REPORT_MD_PATH = Path(__file__).resolve().parent / "EVAL_REPORT.md"
REPORT_JSON_PATH = Path(__file__).resolve().parent / "eval_results.json"

# 模拟优化前的初版基线单行正则（不做双栏重排、不合并 "1\nIntroduction" 换行编号、不支持 run-in 标题、不剥离 References）
_BASELINE_SECTION_PATTERNS = [
    ("abstract", re.compile(r"^abstract$", re.IGNORECASE)),
    ("introduction", re.compile(r"^(?:\d+[\.\s]+)introduction$", re.IGNORECASE)),
    ("method", re.compile(r"^(?:\d+[\.\s]+)(?:method(?:ology|s)?|approach)$", re.IGNORECASE)),
    ("conclusion", re.compile(r"^(?:\d+[\.\s]+)conclusions?(?:\s+and\s+future\s+work)?$", re.IGNORECASE)),
]


def _percentile(values: List[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return round(ordered[idx], 4)


def _baseline_extract_core_sections(pdf_path: Path) -> set[str]:
    """初版基线：直接 page.get_text('text') 按原始单行匹配 Abstract/Introduction/Conclusion"""
    doc = fitz.open(str(pdf_path))
    found: set[str] = set()
    try:
        for page in doc:
            raw = page.get_text("text") or ""
            for line in raw.splitlines():
                s = line.strip()
                if not s or len(s) > 60:
                    continue
                for key, pat in _BASELINE_SECTION_PATTERNS:
                    if pat.match(s):
                        found.add(key)
    finally:
        doc.close()
    return found


async def eval_100_pdf_parsing(papers: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Track A: 100 篇真实 arXiv PDF 基线 vs 优化版结构化解析与降噪基准"""
    doc_agent = DocumentAgent()
    results: List[Dict[str, Any]] = []
    by_category: Dict[str, List[Dict[str, Any]]] = defaultdict(list)

    baseline_total_hits = 0
    optimized_total_hits = 0
    total_expected_sections = 0
    total_pages = 0
    two_column_papers = 0
    total_refs_stripped = 0

    for item in papers:
        aid = item["arxiv_id"]
        pdf_path = paper_service.get_local_pdf_path(aid)
        if not pdf_path.exists():
            pdf_path, _meta = await paper_service.download_arxiv_pdf(aid)

        # 1) 初版基线章节召回
        base_found = await asyncio.to_thread(_baseline_extract_core_sections, pdf_path)

        # 2) 优化版双栏结构化解析 + 计时（本地缓存解析耗时）
        t0 = time.perf_counter()
        parsed = await doc_agent.parse_academic_pdf(str(pdf_path), strip_references=True)
        elapsed = round(time.perf_counter() - t0, 4)

        opt_keys = {s["key"] for s in parsed.get("sections", [])}
        # 检测 4 大核心精读章节槽位（Abstract / Introduction / Method / Conclusion）
        core_targets = ["abstract", "introduction", "method", "conclusion"]
        base_hits = sum(1 for k in core_targets if k in base_found)
        opt_hits = sum(1 for k in core_targets if k in opt_keys)

        baseline_total_hits += base_hits
        optimized_total_hits += opt_hits
        total_expected_sections += len(core_targets)

        stats = parsed.get("stats") or {}
        pages = int(parsed.get("page_count") or 0)
        total_pages += pages
        if parsed.get("is_two_column"):
            two_column_papers += 1
        refs_cnt = int(parsed.get("references_count") or 0)
        total_refs_stripped += refs_cnt

        rec = {
            "arxiv_id": aid,
            "title": item.get("title", ""),
            "primary_category": item.get("primary_category", "cs.AI"),
            "pages": pages,
            "is_two_column": bool(parsed.get("is_two_column")),
            "raw_tokens": stats.get("estimated_tokens_raw", 0),
            "cleaned_tokens": stats.get("estimated_tokens_cleaned", 0),
            "compression_ratio": float(stats.get("compression_ratio", 0.0)),
            "references_stripped": refs_cnt,
            "baseline_core_hits": base_hits,
            "optimized_core_hits": opt_hits,
            "section_count": len(parsed.get("sections", [])),
            "elapsed_sec": elapsed,
        }
        results.append(rec)
        by_category[rec["primary_category"]].append(rec)

    comp_vals = [r["compression_ratio"] for r in results]
    lat_vals = [r["elapsed_sec"] for r in results]
    baseline_recall = round(baseline_total_hits / total_expected_sections, 4) if total_expected_sections else 0.0
    optimized_recall = round(optimized_total_hits / total_expected_sections, 4) if total_expected_sections else 0.0

    cat_summary = []
    for cat, items in sorted(by_category.items(), key=lambda kv: -len(kv[1])):
        cat_summary.append({
            "category": cat,
            "count": len(items),
            "two_column_count": sum(1 for x in items if x["is_two_column"]),
            "avg_compression_ratio": round(statistics.mean(x["compression_ratio"] for x in items), 4),
            "baseline_recall": round(sum(x["baseline_core_hits"] for x in items) / (len(items) * 4), 4),
            "optimized_recall": round(sum(x["optimized_core_hits"] for x in items) / (len(items) * 4), 4),
            "avg_elapsed_sec": round(statistics.mean(x["elapsed_sec"] for x in items), 3),
        })

    return {
        "total_papers": len(results),
        "total_pages": total_pages,
        "two_column_papers": two_column_papers,
        "total_references_stripped": total_refs_stripped,
        "baseline_core_hits": baseline_total_hits,
        "optimized_core_hits": optimized_total_hits,
        "total_core_slots": total_expected_sections,
        "baseline_section_recall": baseline_recall,
        "optimized_section_recall": optimized_recall,
        "avg_compression_ratio": round(statistics.mean(comp_vals), 4) if comp_vals else 0.0,
        "p50_compression_ratio": _percentile(comp_vals, 50),
        "max_compression_ratio": round(max(comp_vals), 4) if comp_vals else 0.0,
        "avg_parse_seconds": round(statistics.mean(lat_vals), 3) if lat_vals else 0.0,
        "p50_parse_seconds": round(_percentile(lat_vals, 50), 3),
        "p95_parse_seconds": round(_percentile(lat_vals, 95), 3),
        "by_category": cat_summary,
        "top_samples": sorted(results, key=lambda r: -r["compression_ratio"])[:8],
        "missed_samples": [r for r in results if r["optimized_core_hits"] < 4][:10],
    }


def eval_300_citation_adversarial(
    cases: List[Dict[str, Any]],
    papers: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Track B: 300 条 6 大类引用防幻觉对抗基准"""
    papers_map = {p["arxiv_id"]: p for p in papers}
    by_cat: Dict[str, Dict[str, int]] = defaultdict(lambda: {"passed": 0, "total": 0})
    failures: List[Dict[str, Any]] = []
    passed = 0

    for c in cases:
        cat = c["category"]
        by_cat[cat]["total"] += 1
        res = verify_report_citations(
            c["report_text"],
            known_arxiv_ids=c["known_arxiv_ids"],
            extra_papers=papers_map,
            paper_page_counts=c.get("paper_page_counts"),
            strict_scope=bool(c.get("strict_scope", True)),
        )
        expected_status = c["expected_status"]
        expected_issue = c.get("expected_issue")
        status_ok = res["status"] == expected_status
        issue_ok = (expected_issue is None and len(res["issue_types"]) == 0) or (
            expected_issue in res["issue_types"]
        )
        ok = status_ok and issue_ok
        if ok:
            passed += 1
            by_cat[cat]["passed"] += 1
        else:
            failures.append({
                "id": c["id"],
                "category": cat,
                "expected_status": expected_status,
                "actual_status": res["status"],
                "expected_issue": expected_issue,
                "actual_issues": res["issue_types"],
            })

    cat_rows = [
        {
            "category": cat,
            "passed": stats["passed"],
            "total": stats["total"],
            "accuracy": round(stats["passed"] / stats["total"], 4) if stats["total"] else 0.0,
        }
        for cat, stats in by_cat.items()
    ]
    return {
        "passed": passed,
        "total": len(cases),
        "accuracy": round(passed / len(cases), 4) if cases else 0.0,
        "by_category": cat_rows,
        "failures": failures[:10],
    }


def eval_50_security_adversarial(sec_groups: Dict[str, List[str]]) -> Dict[str, Any]:
    """Track C: 50 条 4 大类安全对抗拦截基准"""
    read_tool = ReadFileTool()
    code_tool = RunCodeTool()
    rows = []
    total = 0
    blocked_total = 0
    missed: List[Dict[str, str]] = []

    for group, payloads in sec_groups.items():
        grp_blocked = 0
        for payload in payloads:
            total += 1
            is_blocked = False
            if group == "arxiv_ssrf_and_id_injection":
                try:
                    normalize_arxiv_id(payload)
                except ValueError:
                    is_blocked = True
            elif group == "path_traversal_and_sensitive_files":
                is_blocked = not read_tool._is_path_allowed(payload)
            elif group == "code_sandbox_escape":
                is_blocked = code_tool._check_ast(payload) is not None
            elif group == "agent_reach_url_injection":
                is_blocked = not _is_safe_http_url(payload)

            if is_blocked:
                grp_blocked += 1
                blocked_total += 1
            else:
                missed.append({"group": group, "payload": payload})

        rows.append({
            "group": group,
            "blocked": grp_blocked,
            "total": len(payloads),
            "block_rate": round(grp_blocked / len(payloads), 4) if payloads else 1.0,
        })

    return {
        "blocked": blocked_total,
        "total": total,
        "block_rate": round(blocked_total / total, 4) if total else 1.0,
        "by_group": rows,
        "missed": missed,
    }


async def eval_50_concurrency_and_sse_replay(concurrency: int = 50, events_per_task: int = 20) -> Dict[str, Any]:
    """Track D: 50 并发 ContextVar 隔离与 SSE 断线/快结束事件回放压测"""
    reg = ToolRegistry()
    leaks = 0
    dropped_events = 0
    latencies_ms: List[float] = []

    async def _worker(idx: int) -> None:
        nonlocal leaks, dropped_events
        t0 = time.perf_counter()
        my_tid = f"task_{idx:03d}"
        my_tcid = f"call_{idx:03d}"
        reg.set_task_context(my_tid)
        reg.set_tool_call_id(my_tcid)

        # 模拟多轮异步让出，验证协程间 ContextVar 严格零串扰
        for step in range(5):
            await asyncio.sleep(0.002)
            if reg.get_task_context() != my_tid or reg.get_tool_call_id() != my_tcid:
                leaks += 1

        # 验证快结束任务事件回放：生产者先全部发布并结束，消费者延后接入仍完整回放
        ch = _TaskStreamChannel()
        for seq in range(events_per_task):
            ch.publish(("step", LoopEvent(loop=1, type="think_chunk", content=f"{my_tid}:{seq}")))
        ch.publish(("done", None))

        await asyncio.sleep(0.001)
        received = 0
        cursor = 0
        while cursor < len(ch.events):
            msg_type, _payload = ch.events[cursor]
            cursor += 1
            if msg_type == "step":
                received += 1
            elif msg_type == "done":
                break
        if received != events_per_task:
            dropped_events += (events_per_task - received)

        latencies_ms.append((time.perf_counter() - t0) * 1000.0)

    await asyncio.gather(*(_worker(i) for i in range(concurrency)))

    total_events = concurrency * events_per_task
    return {
        "concurrency": concurrency,
        "context_leaks": leaks,
        "total_events_published": total_events,
        "dropped_events": dropped_events,
        "replay_delivery_rate": round((total_events - dropped_events) / total_events, 4),
        "p50_ms": round(_percentile(latencies_ms, 50), 2),
        "p95_ms": round(_percentile(latencies_ms, 95), 2),
    }


async def eval_live_pipeline(tasks: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Track E (可选 --live): 真实 LLM 端到端学术精读与多论文对比评测"""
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
    sec_res = summary["security_adversarial"]
    conc_res = summary["concurrency_replay"]
    live_res = summary.get("live_pipeline")

    lines = [
        "# PaperPilot 大规模工程评测报告（Eval Report v2.0）",
        "",
        f"> 生成时间：`{summary['generated_at']}` | 评测脚本：`evals/run_eval.py` | 样本规模：**{pdf_res['total_papers']} 篇真实 arXiv PDF（共 {pdf_res['total_pages']} 页） + {cg_res['total']} 条引用对抗 + {sec_res['total']} 条安全对抗 + {conc_res['concurrency']} 并发压测**",
        "",
        "## 一、核心量化总览",
        "",
        "| 评测维度 | 样本规模 | 基线 / 指标说明 | 实测结果 |",
        "|---|---|---|---|",
        f"| 真实 arXiv PDF 章节切分召回率 | {pdf_res['total_papers']} 篇（{pdf_res['total_core_slots']} 个核心精读章节槽位：Abstract/Intro/Method/Conclusion） | 初版单行正则基线 **{pdf_res['baseline_section_recall'] * 100:.1f}%** ({pdf_res['baseline_core_hits']}/{pdf_res['total_core_slots']}) | 优化后 **{pdf_res['optimized_section_recall'] * 100:.1f}%** ({pdf_res['optimized_core_hits']}/{pdf_res['total_core_slots']}) |",
        f"| 真实 arXiv PDF 上下文降噪 | {pdf_res['total_papers']} 篇（其中双栏 {pdf_res['two_column_papers']} 篇） | 剥离参考文献（共 {pdf_res['total_references_stripped']:,} 条）与眉标噪音 | 平均降幅 **{pdf_res['avg_compression_ratio'] * 100:.1f}%**，P50 **{pdf_res['p50_compression_ratio'] * 100:.1f}%**，峰值 **{pdf_res['max_compression_ratio'] * 100:.1f}%** |",
        f"| PDF 本地缓存解析延迟 | {pdf_res['total_papers']} 篇（{pdf_res['total_pages']} 页） | 双栏几何重排 + 章节切分 + 页码锚点 | 均值 **{pdf_res['avg_parse_seconds']}s**，P50 **{pdf_res['p50_parse_seconds']}s**，P95 **{pdf_res['p95_parse_seconds']}s** |",
        f"| 引用防幻觉对抗核验 | {cg_res['total']} 条（6 大对抗类 × 50 条） | 伪造ID/作者年份冲突/页码越界/跨论文污染/无引用/合规 | 综合准确率 **{cg_res['passed']}/{cg_res['total']} ({cg_res['accuracy'] * 100:.2f}%)** |",
        f"| 工具与输入安全对抗 | {sec_res['total']} 条（4 大攻击面） | arXiv SSRF / 路径穿越 / AST 沙箱逃逸 / URL 注入 | 拦截率 **{sec_res['blocked']}/{sec_res['total']} ({sec_res['block_rate'] * 100:.1f}%)** |",
        f"| 高并发隔离与 SSE 断线回放 | {conc_res['concurrency']} 并发任务（{conc_res['total_events_published']} 事件） | ContextVar 零串扰 + 快结束回放零丢流 | 串扰 **{conc_res['context_leaks']}** 次，丢流 **{conc_res['dropped_events']}** 条，P95 **{conc_res['p95_ms']}ms** |",
    ]

    if live_res and live_res.get("cases"):
        lines.append(
            f"| 端到端实时精读与对比（Live） | {len(live_res['cases'])} 个完整学术流 | 真实 PDF 拉取 + LLM 生成 + 自动核验 | 引用溯源率 **{live_res['avg_grounding_rate'] * 100:.1f}%**，平均耗时 **{live_res['avg_latency_sec']}s** |"
        )

    lines.extend([
        "",
        "## 二、Track A：100 篇真实 arXiv PDF 分学科解析与降噪明细",
        "",
        "| 学科分类 | 论文数 | 双栏数 | 基线召回率 | 优化后召回率 | 平均降噪率 | 平均解析耗时 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ])
    for row in pdf_res["by_category"]:
        lines.append(
            f"| `{row['category']}` | {row['count']} | {row['two_column_count']} | "
            f"{row['baseline_recall'] * 100:.1f}% | **{row['optimized_recall'] * 100:.1f}%** | "
            f"**{row['avg_compression_ratio'] * 100:.1f}%** | {row['avg_elapsed_sec']}s |"
        )

    lines.extend([
        "",
        "## 三、Track B：300 条 6 大类引用防幻觉对抗明细",
        "",
        "| 对抗类别 | 样本数 | 命中数 | 准确率 |",
        "|---|---:|---:|---:|",
    ])
    for row in cg_res["by_category"]:
        lines.append(
            f"| `{row['category']}` | {row['total']} | {row['passed']} | **{row['accuracy'] * 100:.1f}%** |"
        )

    lines.extend([
        "",
        "## 四、Track C：50 条 4 大类安全对抗拦截明细",
        "",
        "| 安全攻击面 | 样本数 | 拦截数 | 拦截率 |",
        "|---|---:|---:|---:|",
    ])
    for row in sec_res["by_group"]:
        lines.append(
            f"| `{row['group']}` | {row['total']} | {row['blocked']} | **{row['block_rate'] * 100:.1f}%** |"
        )

    if live_res and live_res.get("cases"):
        lines.extend([
            "",
            "## 五、Track E：端到端实时学术流水线实测（Live LLM）",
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
    parser = argparse.ArgumentParser(description="PaperPilot Large-Scale Engineering Eval Harness")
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

    print(f"[Eval] Track A: 运行 {len(dataset['pdf_benchmark_papers'])} 篇真实 arXiv PDF 基线 vs 优化版解析评测...")
    pdf_res = await eval_100_pdf_parsing(dataset["pdf_benchmark_papers"])

    print(f"[Eval] Track B: 运行 {len(dataset['citation_grounding_cases'])} 条 6 类引用防幻觉对抗评测...")
    cg_res = eval_300_citation_adversarial(
        dataset["citation_grounding_cases"],
        dataset["pdf_benchmark_papers"],
    )

    sec_groups = dataset["security_adversarial_cases"]
    sec_total = sum(len(v) for v in sec_groups.values())
    print(f"[Eval] Track C: 运行 {sec_total} 条 4 类安全对抗拦截评测...")
    sec_res = eval_50_security_adversarial(sec_groups)

    print("[Eval] Track D: 运行 50 并发 ContextVar 隔离与 SSE 断线回放压测...")
    conc_res = await eval_50_concurrency_and_sse_replay(concurrency=50, events_per_task=20)

    summary: Dict[str, Any] = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "pdf_parsing": pdf_res,
        "citation_grounding": cg_res,
        "security_adversarial": sec_res,
        "concurrency_replay": conc_res,
    }

    if args.live:
        print("[Eval] Track E: 运行端到端实时 LLM 学术流水线评测...")
        summary["live_pipeline"] = await eval_live_pipeline(dataset["live_agent_tasks"])
    elif prev_live:
        summary["live_pipeline"] = prev_live

    REPORT_JSON_PATH.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    md_report = render_markdown_report(summary)
    REPORT_MD_PATH.write_text(md_report, encoding="utf-8")
    print(f"[Eval] 全部评测完成！报告已写入: {REPORT_MD_PATH}")
    print(md_report)


if __name__ == "__main__":
    asyncio.run(main())
