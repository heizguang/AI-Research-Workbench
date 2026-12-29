"""
学术论文专用 Agent 工具 — arXiv 检索与论文 PDF 结构化拉取
"""
from __future__ import annotations

import logging
from typing import List, Optional

from agents.document import DocumentAgent
from services.paper_service import (
    normalize_arxiv_id,
    paper_service,
    strip_arxiv_version,
)

logger = logging.getLogger(__name__)


class ArxivSearchTool:
    """检索 arXiv 学术论文元数据、摘要与 PDF 链接"""

    def __init__(self):
        self.name = "arxiv_search"
        self.description = (
            "检索 arXiv 学术论文库，返回结构化论文元数据（arXiv ID、标题、作者、发表日期、分类、摘要、PDF 链接与 BibTeX 键）。"
            "支持关键词检索或直接传入 arXiv ID/链接。进行论文精读、多篇对比或文献综述前优先调用此工具。"
        )
        self.parameters = {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "检索关键词（英文效果最佳，如 'RAG evaluation benchmark'）或 arXiv ID（如 '2310.06825'）",
                },
                "category": {
                    "type": "string",
                    "description": "可选学科分类过滤，如 cs.AI, cs.CL, cs.LG, cs.CV, cs.SE, cs.IR",
                    "default": "",
                },
                "max_results": {
                    "type": "integer",
                    "description": "返回论文数量（1-15，默认 6）",
                    "default": 6,
                },
                "sort_by": {
                    "type": "string",
                    "enum": ["relevance", "submittedDate", "lastUpdatedDate"],
                    "description": "排序方式：relevance(相关性)、submittedDate(最新提交)、lastUpdatedDate(最近更新)",
                    "default": "relevance",
                },
            },
            "required": ["query"],
        }
        self.timeout = 45

    async def execute(
        self,
        query: str,
        category: str = "",
        max_results: int = 6,
        sort_by: str = "relevance",
    ) -> str:
        try:
            papers = await paper_service.search_arxiv(
                query=query,
                category=category or None,
                max_results=max(1, min(int(max_results), 15)),
                sort_by=sort_by,
            )
        except Exception as e:
            logger.error(f"[arxiv_search] 检索失败: {e}")
            return f"[arXiv 检索失败] {e}"

        if not papers:
            return f"未在 arXiv 找到与 '{query}' 匹配的论文。建议尝试更换英文关键词或去掉学科分类过滤。"

        lines = [f"共检索到 {len(papers)} 篇 arXiv 论文（引用时请使用 `[arXiv:ID]` 标注）：\n"]
        for idx, p in enumerate(papers, 1):
            authors = p.get("authors") or []
            author_preview = ", ".join(authors[:4]) + (" et al." if len(authors) > 4 else "")
            summary = (p.get("summary") or "")[:450]
            lines.append(
                f"### [{idx}] [arXiv:{p['arxiv_id']}] {p['title']}\n"
                f"- **作者**: {author_preview}\n"
                f"- **发表日期**: {p.get('published', '未知')} | **分类**: {p.get('primary_category', '')}\n"
                f"- **BibTeX Key**: `{p.get('bibtex_key', '')}` | **链接**: {p.get('abs_url', '')}\n"
                f"- **摘要**: {summary}\n"
            )
        return "\n".join(lines)


class FetchArxivPaperTool:
    """下载 arXiv PDF 并执行双栏学术布局与章节结构化解析"""

    def __init__(self):
        self.name = "fetch_arxiv_paper"
        self.description = (
            "按 arXiv ID 或链接安全下载论文 PDF（本地缓存复用），自动进行双栏阅读顺序重排、章节切分（Abstract/Method/Experiments/Conclusion）、"
            "注入 [P页码] 锚点并剥离 References 噪音。支持指定只读取特定章节以节省上下文。"
        )
        self.parameters = {
            "type": "object",
            "properties": {
                "arxiv_id": {
                    "type": "string",
                    "description": "arXiv 论文 ID 或链接，如 '1706.03762' 或 'https://arxiv.org/abs/2310.06825'",
                },
                "sections": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "可选：仅返回指定章节，如 ['abstract', 'method', 'experiments', 'limitations']；留空则返回去噪后的完整正文",
                },
                "max_chars": {
                    "type": "integer",
                    "description": "返回最大字符数（默认 18000，防止单篇过长撑爆上下文）",
                    "default": 18000,
                },
            },
            "required": ["arxiv_id"],
        }
        self.timeout = 90

    async def execute(
        self,
        arxiv_id: str,
        sections: Optional[List[str]] = None,
        max_chars: int = 18000,
    ) -> str:
        try:
            clean_id = strip_arxiv_version(normalize_arxiv_id(arxiv_id))
            pdf_path, meta = await paper_service.download_arxiv_pdf(clean_id)
            doc_agent = DocumentAgent()
            parsed = await doc_agent.parse_academic_pdf(
                str(pdf_path),
                strip_references=True,
                target_sections=sections or None,
            )
        except Exception as e:
            logger.error(f"[fetch_arxiv_paper] 拉取/解析失败 ({arxiv_id}): {e}")
            return f"[论文拉取失败] {e}"

        stats = parsed.get("stats") or {}
        structured_text = parsed.get("structured_text") or ""
        max_chars = max(2000, min(int(max_chars), 40000))
        truncated_note = ""
        if len(structured_text) > max_chars:
            structured_text = structured_text[:max_chars]
            truncated_note = f"\n\n[提示: 正文已按 {max_chars} 字符上限截断，可通过 sections 参数定向读取指定章节]"

        authors = meta.get("authors") or []
        author_preview = ", ".join(authors[:5]) + (" et al." if len(authors) > 5 else "")
        sec_list = ", ".join(parsed.get("section_names") or [])
        comp_pct = f"{stats.get('compression_ratio', 0) * 100:.1f}%"

        header = (
            f"# 论文解析结果: [arXiv:{clean_id}] {meta.get('title', '')}\n"
            f"- **作者**: {author_preview or '未知'} | **日期**: {meta.get('published', '未知')}\n"
            f"- **页数**: {parsed.get('page_count', 0)} 页 | **版式**: {'双栏已重排' if parsed.get('is_two_column') else '单栏'}\n"
            f"- **识别章节**: {sec_list or '全文'}\n"
            f"- **去噪统计**: 原始 {stats.get('raw_chars', 0)} 字符 → 去噪后 {stats.get('cleaned_chars', 0)} 字符（降噪 {comp_pct}，剔除约 {parsed.get('references_count', 0)} 条参考文献）\n"
            f"- **BibTeX Key**: `{meta.get('bibtex_key', '')}` | **链接**: {meta.get('abs_url', '')}\n\n"
        )
        return header + structured_text + truncated_note
