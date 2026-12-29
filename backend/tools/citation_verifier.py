"""
学术引用溯源防幻觉核验工具（Citation Grounding Verifier）
交叉核对报告中的 [arXiv:xxxx] 与 [P页码] 标注，计算引用真实率并自动导出标准 BibTeX。
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

from services.paper_service import (
    extract_arxiv_ids,
    generate_bibtex_entry,
    normalize_arxiv_id,
    paper_service,
    strip_arxiv_version,
)

_PAGE_ANCHOR_RE = re.compile(r"\[P\d+(?:\s*[-–]\s*P?\d+)?\]", re.IGNORECASE)


def verify_report_citations(
    report_text: str,
    known_arxiv_ids: Optional[List[str]] = None,
    extra_papers: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    对报告或文献综述执行引用溯源核验：
    1. 提取文中所有 arXiv 引用 ID（[arXiv:xxxx] / URL）与页码锚点 [P1]
    2. 与证据池（已知论文列表 + paper_service 持久化元数据索引）交叉比对
    3. 计算 Citation Grounding Rate，标出未核验疑似幻觉引用，并生成标准 BibTeX
    """
    text = report_text or ""
    cited_ids = extract_arxiv_ids(text)
    page_anchors = _PAGE_ANCHOR_RE.findall(text)

    # 组装已验证证据池
    evidence_map: Dict[str, Dict[str, Any]] = paper_service.get_known_papers_map()
    if extra_papers:
        for k, v in extra_papers.items():
            try:
                base_k = strip_arxiv_version(normalize_arxiv_id(k))
            except ValueError:
                base_k = k
            evidence_map[base_k] = {**evidence_map.get(base_k, {}), **v, "arxiv_id": base_k}

    explicit_known: set[str] = set()
    for raw_id in known_arxiv_ids or []:
        try:
            explicit_known.add(strip_arxiv_version(normalize_arxiv_id(raw_id)))
        except ValueError:
            continue

    verified_ids: List[str] = []
    unverified_ids: List[str] = []
    for aid in cited_ids:
        if aid in evidence_map or aid in explicit_known:
            verified_ids.append(aid)
        else:
            unverified_ids.append(aid)

    # 计算引用溯源真实率
    if cited_ids:
        grounding_rate = round(len(verified_ids) / len(cited_ids), 4)
    elif page_anchors:
        # 本地上传 PDF（无 arXiv ID）但包含页码定位锚点 [P1]
        grounding_rate = 1.0
    else:
        grounding_rate = 0.0

    if not cited_ids and not page_anchors:
        status = "uncited"
    elif unverified_ids:
        status = "warning"
    else:
        status = "verified"

    # 合并所有可导出 BibTeX 的已核验论文（文中引用的已核验论文 + 显式传入的论文篮）
    bib_ids_ordered: List[str] = []
    for aid in list(verified_ids) + sorted(explicit_known):
        if aid not in bib_ids_ordered:
            bib_ids_ordered.append(aid)

    verified_papers: List[Dict[str, Any]] = []
    bibtex_entries: List[str] = []
    for aid in bib_ids_ordered:
        meta = evidence_map.get(aid) or {"arxiv_id": aid, "title": f"arXiv:{aid}", "authors": [], "published": ""}
        bib = meta.get("bibtex") or generate_bibtex_entry(meta)
        bibtex_entries.append(bib)
        verified_papers.append(
            {
                "arxiv_id": aid,
                "title": meta.get("title", f"arXiv:{aid}"),
                "authors": meta.get("authors", []),
                "published": meta.get("published", ""),
                "primary_category": meta.get("primary_category", ""),
                "abs_url": meta.get("abs_url", f"https://arxiv.org/abs/{aid}"),
                "bibtex_key": meta.get("bibtex_key", ""),
            }
        )

    warnings_list: List[str] = []
    if unverified_ids:
        warnings_list.append(
            f"发现 {len(unverified_ids)} 个未在检索/解析证据池中出现过的 arXiv 引用（疑似幻觉引用）: {', '.join(unverified_ids)}"
        )
    if not cited_ids and not page_anchors:
        warnings_list.append("正文中未检测到 [arXiv:ID] 或 [P页码] 溯源标注，建议补充证据来源。")

    return {
        "status": status,
        "grounding_rate": grounding_rate,
        "cited_count": len(cited_ids),
        "verified_count": len(verified_ids),
        "unverified_count": len(unverified_ids),
        "page_anchors_count": len(page_anchors),
        "cited_arxiv_ids": cited_ids,
        "verified_ids": verified_ids,
        "unverified_ids": unverified_ids,
        "verified_papers": verified_papers,
        "warnings": warnings_list,
        "bibtex": "\n\n".join(bibtex_entries),
    }


class VerifyCitationsTool:
    """Agent 工具：核验报告或综述中的学术引用真实性并输出 BibTeX"""

    def __init__(self):
        self.name = "verify_citations"
        self.description = (
            "核验学术报告或文献综述中的所有 [arXiv:ID] 和 [P页码] 引用是否真实存在于已检索/已解析论文证据池中，"
            "识别疑似幻觉引用、计算 Citation Grounding Rate（引用溯源真实率）并自动生成标准 BibTeX。"
            "在输出最终论文精读、对比报告或文献综述前调用此工具自检。"
        )
        self.parameters = {
            "type": "object",
            "properties": {
                "report_text": {
                    "type": "string",
                    "description": "待核验的 Markdown 报告或文献综述正文",
                },
                "known_arxiv_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "可选：本轮显式引入的 arXiv ID 列表",
                },
            },
            "required": ["report_text"],
        }
        self.timeout = 20

    async def execute(
        self,
        report_text: str,
        known_arxiv_ids: Optional[List[str]] = None,
    ) -> str:
        result = verify_report_citations(report_text, known_arxiv_ids=known_arxiv_ids)
        summary = {
            "status": result["status"],
            "grounding_rate_percent": f"{result['grounding_rate'] * 100:.1f}%",
            "cited_count": result["cited_count"],
            "verified_count": result["verified_count"],
            "unverified_ids": result["unverified_ids"],
            "page_anchors_count": result["page_anchors_count"],
            "warnings": result["warnings"],
            "bibtex_entries_count": len(result["verified_papers"]),
        }
        return json.dumps(summary, ensure_ascii=False, indent=2)
