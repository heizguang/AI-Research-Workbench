"""
学术引用溯源防幻觉核验工具（Citation Grounding Verifier）
支持 6 类学术引用真实性核验：
1. 合法溯源（verified）：引用 ID 全部命中证据池，页码与作者/年份一致
2. 伪造 arXiv ID（fabricated_arxiv_id）：不存在或格式/年月越界的虚拟 ID
3. 未检索跨论文污染（cross_paper_unretrieved）：严格作用域下引用了本轮未检索的外部论文
4. 作者/年份张冠李戴（author_year_mismatch）：声明作者姓氏或年份与论文真实元数据冲突
5. 页码锚点越界错配（page_anchor_out_of_bounds）：[P0]、起止倒挂或超过论文实际总页数
6. 无引用空泛断言（uncited）：全文缺失 [arXiv:ID] 与 [P页码] 溯源标注
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any, Dict, List, Optional

from services.paper_service import (
    extract_arxiv_ids,
    generate_bibtex_entry,
    normalize_arxiv_id,
    paper_service,
    strip_arxiv_version,
)

_PAGE_ANCHOR_RE = re.compile(r"\[P(\d+)(?:\s*[-–]\s*P?(\d+))?\]", re.IGNORECASE)
_ARXIV_SPAN_RE = re.compile(
    r"(?:arxiv\.org/(?:abs|pdf)/|\[?arxiv:)\s*(\d{4}\.\d{4,5}(?:v\d+)?)\]?",
    re.IGNORECASE,
)
_AUTHOR_YEAR_CONTEXT_RE = re.compile(
    r"([A-Z][A-Za-z\-]{1,30})(?:\s+et\s+al\.?)?\s*[\(（]\s*((?:19|20)\d{2})\s*[\)）]"
)
_ZH_YEAR_RE = re.compile(r"((?:19|20)\d{2})\s*年")


def _is_plausible_arxiv_yymm(base_id: str) -> bool:
    """检查新版 arXiv ID 的 YYMM 前缀是否在合理范围（0704 至今）"""
    m = re.match(r"^(\d{2})(\d{2})\.\d{4,5}$", base_id)
    if not m:
        return True
    yy, mm = int(m.group(1)), int(m.group(2))
    cur_yy = datetime.now().year % 100
    if not (1 <= mm <= 12):
        return False
    if yy < 7 or yy > cur_yy + 1:
        return False
    return True


def _extract_author_surnames(authors: List[str]) -> set[str]:
    surnames: set[str] = set()
    for name in authors or []:
        parts = re.findall(r"[A-Za-z\-]+", str(name))
        if parts:
            surnames.add(parts[-1].lower())
            surnames.add(parts[0].lower())
    return surnames


def _check_author_year_mismatches(
    text: str,
    evidence_map: Dict[str, Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """检查文中紧邻 [arXiv:ID] 的作者姓氏与年份声明是否与论文真实元数据冲突"""
    mismatches: List[Dict[str, Any]] = []
    seen_keys: set[tuple] = set()
    prev_match_end = 0

    for match in _ARXIV_SPAN_RE.finditer(text):
        aid = strip_arxiv_version(match.group(1).lower())
        meta = evidence_map.get(aid)
        if not meta:
            prev_match_end = match.end()
            continue

        # 仅在上一处引用结束之后、当前引用前 80 字符内查找作者/年份，严防多引用同句串扰
        start = max(prev_match_end, match.start() - 80)
        end = min(len(text), match.end() + 30)
        snippet_before = text[start:match.start()]
        prev_match_end = match.end()
        # 若前方有句号/分号/换行，仅取本句片段防止跨句误判
        last_break = max(snippet_before.rfind("。"), snippet_before.rfind("\n"), snippet_before.rfind(";"), snippet_before.rfind("；"))
        if last_break >= 0:
            snippet_before = snippet_before[last_break + 1:]
        local_ctx = snippet_before + text[match.start():end]

        pub_year = str(meta.get("published") or "")[:4]
        upd_year = str(meta.get("updated") or "")[:4]
        valid_years = {y for y in (pub_year, upd_year) if y.isdigit()}
        # arXiv ID 前两位也可推导出提交年份
        id_year_m = re.match(r"^(\d{2})\d{2}\.", aid)
        if id_year_m:
            valid_years.add(f"20{id_year_m.group(1)}")

        surnames = _extract_author_surnames(meta.get("authors") or [])

        # 1) 检查 Author et al. (YYYY) 结构
        for ay in _AUTHOR_YEAR_CONTEXT_RE.finditer(local_ctx):
            claimed_author = ay.group(1).strip()
            claimed_year = ay.group(2).strip()
            if surnames and claimed_author.lower() not in surnames:
                key = (aid, "author", claimed_author.lower())
                if key not in seen_keys:
                    seen_keys.add(key)
                    mismatches.append({
                        "arxiv_id": aid,
                        "field": "author",
                        "claimed": claimed_author,
                        "expected": (meta.get("authors") or [])[:3],
                    })
            if valid_years and claimed_year not in valid_years:
                key = (aid, "year", claimed_year)
                if key not in seen_keys:
                    seen_keys.add(key)
                    mismatches.append({
                        "arxiv_id": aid,
                        "field": "year",
                        "claimed": claimed_year,
                        "expected": sorted(valid_years),
                    })

        # 2) 检查中文“YYYY年”年份声明
        for zy in _ZH_YEAR_RE.finditer(snippet_before):
            claimed_year = zy.group(1)
            if valid_years and claimed_year not in valid_years:
                key = (aid, "year", claimed_year)
                if key not in seen_keys:
                    seen_keys.add(key)
                    mismatches.append({
                        "arxiv_id": aid,
                        "field": "year",
                        "claimed": claimed_year,
                        "expected": sorted(valid_years),
                    })

    return mismatches


def _check_page_anchors(
    text: str,
    paper_page_counts: Optional[Dict[str, int]] = None,
    max_pages: Optional[int] = None,
) -> tuple[List[str], List[Dict[str, Any]]]:
    """提取所有 [P页码] 锚点，并校验是否 <=0、起止倒挂或超过已知论文总页数"""
    anchors: List[str] = []
    invalid: List[Dict[str, Any]] = []

    known_max = max_pages
    if known_max is None and paper_page_counts:
        valid_counts = [int(v) for v in paper_page_counts.values() if isinstance(v, (int, float)) and v > 0]
        if valid_counts:
            known_max = max(valid_counts)

    for m in _PAGE_ANCHOR_RE.finditer(text):
        raw_anchor = m.group(0)
        anchors.append(raw_anchor)
        p_start = int(m.group(1))
        p_end = int(m.group(2)) if m.group(2) else p_start

        if p_start <= 0 or p_end <= 0:
            invalid.append({"anchor": raw_anchor, "reason": "页码不能小于 1"})
            continue
        if p_end < p_start:
            invalid.append({"anchor": raw_anchor, "reason": "页码范围起止倒挂"})
            continue

        # 尝试匹配同句中关联的论文总页数，否则使用整体上限
        limit = known_max
        if paper_page_counts:
            ctx = text[max(0, m.start() - 100):min(len(text), m.end() + 60)]
            near_ids = extract_arxiv_ids(ctx)
            for nid in near_ids:
                if nid in paper_page_counts and paper_page_counts[nid] > 0:
                    limit = int(paper_page_counts[nid])
                    break

        if limit is not None and p_end > limit:
            invalid.append({
                "anchor": raw_anchor,
                "reason": f"页码 P{p_end} 超过论文实际总页数 ({limit})",
                "max_pages": limit,
            })

    return anchors, invalid


def verify_report_citations(
    report_text: str,
    known_arxiv_ids: Optional[List[str]] = None,
    extra_papers: Optional[Dict[str, Dict[str, Any]]] = None,
    paper_page_counts: Optional[Dict[str, int]] = None,
    max_pages: Optional[int] = None,
    strict_scope: bool = False,
) -> Dict[str, Any]:
    """
    对报告或文献综述执行 6 类引用溯源防幻觉核验：
    1. 提取文中所有 arXiv 引用 ID（[arXiv:xxxx] / URL）与页码锚点 [P1]
    2. 与证据池交叉比对，区分伪造 ID 与严格作用域下的未检索跨论文污染
    3. 核验作者/年份元数据一致性与页码锚点范围合法性
    4. 计算 Citation Grounding Rate 并生成标准 BibTeX
    """
    text = report_text or ""
    cited_ids = extract_arxiv_ids(text)

    # 组装元数据索引与允许作用域
    global_map: Dict[str, Dict[str, Any]] = paper_service.get_known_papers_map()
    evidence_map: Dict[str, Dict[str, Any]] = dict(global_map)
    page_counts: Dict[str, int] = dict(paper_page_counts or {})

    if extra_papers:
        for k, v in extra_papers.items():
            try:
                base_k = strip_arxiv_version(normalize_arxiv_id(k))
            except ValueError:
                base_k = k
            evidence_map[base_k] = {**evidence_map.get(base_k, {}), **v, "arxiv_id": base_k}
            if isinstance(v.get("page_count"), int) and v["page_count"] > 0:
                page_counts.setdefault(base_k, v["page_count"])

    explicit_known: set[str] = set()
    for raw_id in known_arxiv_ids or []:
        try:
            explicit_known.add(strip_arxiv_version(normalize_arxiv_id(raw_id)))
        except ValueError:
            continue

    verified_ids: List[str] = []
    unverified_ids: List[str] = []
    fabricated_ids: List[str] = []
    cross_paper_ids: List[str] = []

    for aid in cited_ids:
        in_explicit = aid in explicit_known
        in_global = aid in evidence_map
        if strict_scope:
            if in_explicit:
                verified_ids.append(aid)
            else:
                unverified_ids.append(aid)
                if in_global or _is_plausible_arxiv_yymm(aid):
                    cross_paper_ids.append(aid)
                else:
                    fabricated_ids.append(aid)
        else:
            if in_global or in_explicit:
                verified_ids.append(aid)
            else:
                unverified_ids.append(aid)
                if not _is_plausible_arxiv_yymm(aid):
                    fabricated_ids.append(aid)
                else:
                    fabricated_ids.append(aid)

    # 校验页码锚点越界与作者/年份张冠李戴
    page_anchors, invalid_page_anchors = _check_page_anchors(
        text, paper_page_counts=page_counts or None, max_pages=max_pages
    )
    metadata_mismatches = _check_author_year_mismatches(text, evidence_map)

    # 汇总异常类别
    issue_types: List[str] = []
    if fabricated_ids:
        issue_types.append("fabricated_arxiv_id")
    if cross_paper_ids:
        issue_types.append("cross_paper_unretrieved")
    if metadata_mismatches:
        issue_types.append("author_year_mismatch")
    if invalid_page_anchors:
        issue_types.append("page_anchor_out_of_bounds")
    if not cited_ids and not page_anchors:
        issue_types.append("uncited")

    # 计算引用溯源真实率（综合 ID 命中、元数据一致与页码合法性）
    mismatch_ids = {m["arxiv_id"] for m in metadata_mismatches}
    clean_verified_ids = [aid for aid in verified_ids if aid not in mismatch_ids]

    if cited_ids:
        id_score = len(clean_verified_ids) / len(cited_ids)
        if page_anchors and invalid_page_anchors:
            valid_anchor_ratio = max(0.0, (len(page_anchors) - len(invalid_page_anchors)) / len(page_anchors))
            grounding_rate = round(id_score * valid_anchor_ratio, 4)
        else:
            grounding_rate = round(id_score, 4)
    elif page_anchors:
        valid_anchors = max(0, len(page_anchors) - len(invalid_page_anchors))
        grounding_rate = round(valid_anchors / len(page_anchors), 4)
    else:
        grounding_rate = 0.0

    if not cited_ids and not page_anchors:
        status = "uncited"
    elif unverified_ids or metadata_mismatches or invalid_page_anchors:
        status = "warning"
    else:
        status = "verified"

    # 合并可导出 BibTeX 的已核验论文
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
    if fabricated_ids:
        warnings_list.append(
            f"发现 {len(fabricated_ids)} 个未在证据池中出现过的疑似伪造 arXiv 引用: {', '.join(fabricated_ids)}"
        )
    if cross_paper_ids:
        warnings_list.append(
            f"发现 {len(cross_paper_ids)} 个超出当前任务检索范围的跨论文引用: {', '.join(cross_paper_ids)}"
        )
    if metadata_mismatches:
        details = "; ".join(f"{m['arxiv_id']}({m['field']}声明={m['claimed']})" for m in metadata_mismatches[:4])
        warnings_list.append(f"发现 {len(metadata_mismatches)} 处作者/年份张冠李戴冲突: {details}")
    if invalid_page_anchors:
        details = "; ".join(f"{a['anchor']}({a['reason']})" for a in invalid_page_anchors[:4])
        warnings_list.append(f"发现 {len(invalid_page_anchors)} 处页码锚点越界或非法: {details}")
    if not cited_ids and not page_anchors:
        warnings_list.append("正文中未检测到 [arXiv:ID] 或 [P页码] 溯源标注，建议补充证据来源。")

    return {
        "status": status,
        "grounding_rate": grounding_rate,
        "cited_count": len(cited_ids),
        "verified_count": len(verified_ids),
        "unverified_count": len(unverified_ids),
        "page_anchors_count": len(page_anchors),
        "invalid_page_anchors_count": len(invalid_page_anchors),
        "metadata_mismatches_count": len(metadata_mismatches),
        "cited_arxiv_ids": cited_ids,
        "verified_ids": verified_ids,
        "unverified_ids": unverified_ids,
        "fabricated_ids": fabricated_ids,
        "cross_paper_ids": cross_paper_ids,
        "invalid_page_anchors": invalid_page_anchors,
        "metadata_mismatches": metadata_mismatches,
        "issue_types": issue_types,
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
            "识别伪造引用、跨论文未检索引用、作者/年份张冠李戴与页码越界错配，计算引用溯源真实率并自动生成 BibTeX。"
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
            "issue_types": result["issue_types"],
            "page_anchors_count": result["page_anchors_count"],
            "invalid_page_anchors_count": result["invalid_page_anchors_count"],
            "metadata_mismatches_count": result["metadata_mismatches_count"],
            "warnings": result["warnings"],
            "bibtex_entries_count": len(result["verified_papers"]),
        }
        return json.dumps(summary, ensure_ascii=False, indent=2)
