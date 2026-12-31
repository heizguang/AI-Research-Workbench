"""
报告智能体 - 基于提示词模板生成/修改报告
"""
from __future__ import annotations

import json
import logging
import re
from typing import List, Dict, Any, Optional

from .base import Agent, Task
from prompts import report as report_prompts
from utils.helpers import sanitize_output_references

logger = logging.getLogger(__name__)


class ReportAgent(Agent):
    """报告智能体"""

    def __init__(self, llm: Optional[LLM] = None):
        super().__init__("report_agent", llm)

    async def execute(self, task: Task) -> Dict[str, Any]:
        """执行报告生成任务（支持 PaperPilot 学术三模式与通用报告模式）"""
        mode = task.input.get("mode", "auto")
        research_mode = (task.input.get("research_mode") or "").strip().lower()
        topic = task.input.get("topic", "")
        content = task.input.get("content", "")
        format = task.input.get("format", "markdown")
        additional_requirements = (task.input.get("additional_requirements") or "").strip()
        known_arxiv_ids = task.input.get("arxiv_ids") or []

        if research_mode in ("single_paper", "paper_compare", "literature_review"):
            return await self._generate_academic_report(
                research_mode=research_mode,
                content=content,
                topic=topic,
                format=format,
                additional_requirements=additional_requirements,
                known_arxiv_ids=known_arxiv_ids,
            )

        if mode == "document":
            return await self._generate_from_document(content, topic, format, additional_requirements)
        elif content:
            # 有内容（搜索结果）→ 基于内容生成
            return await self._generate_from_search(content, topic, format, additional_requirements)
        else:
            # 无内容 → 纯 AI 生成
            return await self._generate_from_ai(topic, format, additional_requirements)

    async def _generate_academic_report(
        self,
        research_mode: str,
        content: str,
        topic: str,
        format: str = "markdown",
        additional_requirements: str = "",
        known_arxiv_ids: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """按 PaperPilot 学术垂直模式生成精读/对比/综述，并附带引用溯源核验结果与 BibTeX"""
        if research_mode == "single_paper":
            base_prompt = report_prompts.generate_single_paper_reading(content, topic, format)
        elif research_mode == "paper_compare":
            base_prompt = report_prompts.generate_paper_comparison(content, topic, format)
        else:
            base_prompt = report_prompts.generate_literature_review(content, topic, format)

        prompt = self._append_requirements(base_prompt, additional_requirements)
        report = await self.think(prompt)
        report = self._extract_and_format_references(report)

        from tools.citation_verifier import verify_report_citations
        citation_report = verify_report_citations(report, known_arxiv_ids=known_arxiv_ids)

        return {
            "topic": topic,
            "mode": research_mode,
            "research_mode": research_mode,
            "format": format,
            "content": report,
            "sections": self._extract_sections(report),
            "citation_report": citation_report,
            "bibtex": citation_report.get("bibtex", ""),
        }

    @staticmethod
    def _append_requirements(prompt: str, additional_requirements: str) -> str:
        if additional_requirements:
            return f"{prompt}\n\n额外写作要求：\n{additional_requirements}"
        return prompt

    async def _generate_from_ai(self, topic: str, format: str, additional_requirements: str = "") -> Dict[str, Any]:
        """无外部内容时生成报告"""
        prompt = self._append_requirements(report_prompts.generate_from_ai(topic, format), additional_requirements)
        report = await self.think(prompt)
        report = self._extract_and_format_references(report)

        return {
            "topic": topic,
            "mode": "auto",
            "format": format,
            "content": report,
            "sections": self._extract_sections(report)
        }

    async def _generate_from_document(self, content: str, topic: str, format: str, additional_requirements: str = "") -> Dict[str, Any]:
        """基于文档生成报告"""
        prompt = self._append_requirements(report_prompts.generate_from_document(content, topic, format), additional_requirements)
        report = await self.think(prompt)
        report = sanitize_output_references(report)

        return {
            "topic": topic,
            "mode": "document",
            "format": format,
            "content": report,
            "sections": self._extract_sections(report)
        }

    async def _generate_from_search(self, content: str, topic: str, format: str, additional_requirements: str = "") -> Dict[str, Any]:
        """基于搜索结果生成报告"""
        prompt = self._append_requirements(report_prompts.generate_from_search(content, topic, format), additional_requirements)
        report = await self.think(prompt)
        report = self._extract_and_format_references(report)

        return {
            "topic": topic,
            "mode": "auto",
            "format": format,
            "content": report,
            "sections": self._extract_sections(report)
        }

    async def modify_report(self, report: str, modifications: str, format: str = "markdown", search_context: str = "") -> Dict[str, Any]:
        """修改报告"""
        prompt = report_prompts.modify_report(report, modifications, format, search_context)
        modified_report = await self.think(prompt)
        modified_report = self._extract_and_format_references(modified_report)

        return {
            "content": modified_report,
            "sections": self._extract_sections(modified_report),
            "modifications_applied": modifications
        }

    def _extract_sections(self, report: str) -> List[Dict[str, str]]:
        """提取报告章节"""
        sections = []
        current_section = None
        current_content = []

        for line in report.split("\n"):
            if line.startswith("#"):
                if current_section:
                    sections.append({
                        "title": current_section,
                        "content": "\n".join(current_content).strip()
                    })
                current_section = line.lstrip("#").strip()
                current_content = []
            else:
                current_content.append(line)

        if current_section:
            sections.append({
                "title": current_section,
                "content": "\n".join(current_content).strip()
            })

        return sections

    def _extract_and_format_references(self, report: str) -> str:
        """从报告末尾提取结构化参考文献 JSON，格式化为 ## 参考文献章节，并清理占位条目与假链接"""
        match = re.search(
            r'__REFS_START__\s*(\[.*?\])\s*__REFS_END__',
            report, re.DOTALL
        )
        if not match:
            return sanitize_output_references(report)

        json_str = match.group(1).strip()
        try:
            refs = json.loads(json_str)
        except json.JSONDecodeError:
            logger.warning(f"[ReportAgent] 参考文献 JSON 解析失败，保留原文")
            return sanitize_output_references(report)

        base_report = sanitize_output_references(report[:match.start()].rstrip())
        if not isinstance(refs, list) or len(refs) == 0:
            return base_report

        placeholder_re = re.compile(r"^\[.*\]$|论文标题|若有|待补充|placeholder", re.IGNORECASE)
        lines: list[str] = []
        valid_idx = 0
        for ref in refs:
            if not isinstance(ref, dict):
                continue
            title = str(ref.get("title", "") or "").strip()
            author = str(ref.get("author", "") or "").strip()
            year = str(ref.get("year", "") or "").strip()
            url = str(ref.get("url", "") or "").strip()

            if not title or placeholder_re.search(title):
                continue
            if placeholder_re.search(author):
                author = ""
            if placeholder_re.search(year):
                year = ""
            # 仅保留真实 http/https 链接，严禁保留 `#` 或占位 URL
            if not (url.startswith("http://") or url.startswith("https://")):
                url = ""

            valid_idx += 1
            parts = []
            if author:
                parts.append(author)
            parts.append(f"*{title}*")
            if year:
                parts.append(f"({year})")
            desc = ". ".join(parts)

            if url:
                lines.append(f"{valid_idx}. {desc}. [查看原文]({url})")
            else:
                lines.append(f"{valid_idx}. {desc}.")

        if not lines:
            return base_report

        formatted = "\n\n## 参考文献\n" + "\n".join(lines)
        return base_report + formatted
