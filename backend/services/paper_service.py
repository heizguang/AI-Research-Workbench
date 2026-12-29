"""
学术论文服务（PaperPilot）
提供 arXiv 官方 API 检索、安全 PDF 拉取与本地缓存、BibTeX 生成及带 429 熔断降级的引用元数据增强。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import time
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

import httpx

from utils.path_security import safe_resolve_under

logger = logging.getLogger(__name__)

ARXIV_API_URL = "https://export.arxiv.org/api/query"
ARXIV_PDF_TEMPLATE = "https://arxiv.org/pdf/{arxiv_id}.pdf"
ARXIV_ABS_TEMPLATE = "https://arxiv.org/abs/{arxiv_id}"
OPENALEX_ARXIV_TEMPLATE = "https://api.openalex.org/works/https://doi.org/10.48550/arXiv.{base_id}"

MAX_PDF_BYTES = 50 * 1024 * 1024  # 50 MB
DEFAULT_CACHE_TTL_SECONDS = 6 * 3600  # 6 小时
CIRCUIT_OPEN_SECONDS = 300.0  # 429 熔断冷却 5 分钟

_ATOM_NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "arxiv": "http://arxiv.org/schemas/atom",
}

# 支持新版 (2310.06825 / 2310.06825v2) 与旧版 (hep-th/9901001) arXiv ID
_NEW_ARXIV_ID_RE = re.compile(r"^\d{4}\.\d{4,5}(?:v\d+)?$", re.IGNORECASE)
_OLD_ARXIV_ID_RE = re.compile(r"^[a-z\-]+(?:\.[A-Z]{2})?/\d{7}(?:v\d+)?$")
_EXTRACT_ARXIV_RE = re.compile(
    r"(?:arxiv\.org/(?:abs|pdf)/|arxiv:)?\s*(\d{4}\.\d{4,5}(?:v\d+)?)",
    re.IGNORECASE,
)


def normalize_arxiv_id(raw: str) -> str:
    """规范化并严格校验 arXiv ID（兼容纯 ID、arXiv:前缀、abs/pdf URL），防 SSRF 与路径穿越。"""
    text = (raw or "").strip()
    if not text:
        raise ValueError("arXiv ID 不能为空")

    # 剥离 URL 前缀与 .pdf 后缀
    text = re.sub(r"^https?://(?:export\.)?arxiv\.org/(?:abs|pdf)/", "", text, flags=re.IGNORECASE)
    text = re.sub(r"^arxiv:\s*", "", text, flags=re.IGNORECASE)
    text = text.split("?")[0].split("#")[0].strip()
    if text.lower().endswith(".pdf"):
        text = text[:-4]

    if _NEW_ARXIV_ID_RE.match(text):
        return text.lower()
    if _OLD_ARXIV_ID_RE.match(text):
        return text

    raise ValueError(f"非法的 arXiv ID 格式: {raw}")


def strip_arxiv_version(arxiv_id: str) -> str:
    """去除末尾版本号 vN（如 2310.06825v2 -> 2310.06825）"""
    return re.sub(r"v\d+$", "", arxiv_id, flags=re.IGNORECASE)


def extract_arxiv_ids(text: str) -> List[str]:
    """从任意文本中提取去重后的标准 arXiv ID（不含版本号）"""
    if not text:
        return []
    seen = set()
    result: List[str] = []
    for match in _EXTRACT_ARXIV_RE.finditer(text):
        base_id = strip_arxiv_version(match.group(1).lower())
        if base_id not in seen:
            seen.add(base_id)
            result.append(base_id)
    return result


def build_bibtex_key(authors: List[str], year: str, title: str, arxiv_id: str) -> str:
    """生成稳定、无特殊字符的 BibTeX 引用键（如 vaswani2017attention）"""
    first_author = "paper"
    if authors:
        parts = re.findall(r"[A-Za-z]+", authors[0])
        if parts:
            first_author = parts[-1].lower()
    year_str = re.sub(r"[^0-9]", "", year or "")[:4] or "nd"
    stopwords = {"a", "an", "the", "on", "of", "for", "in", "to", "with", "via", "and", "from"}
    title_words = [w.lower() for w in re.findall(r"[A-Za-z]{2,}", title or "") if w.lower() not in stopwords]
    keyword = title_words[0] if title_words else re.sub(r"[^a-z0-9]", "", strip_arxiv_version(arxiv_id))
    return f"{first_author}{year_str}{keyword}"


def generate_bibtex_entry(paper: Dict[str, Any]) -> str:
    """根据论文元数据生成标准 BibTeX 条目"""
    arxiv_id = strip_arxiv_version(str(paper.get("arxiv_id") or ""))
    title = re.sub(r"\s+", " ", str(paper.get("title") or "Untitled")).strip()
    authors = paper.get("authors") or []
    if isinstance(authors, str):
        authors = [a.strip() for a in authors.split(",") if a.strip()]
    author_str = " and ".join(authors) if authors else "Unknown"
    published = str(paper.get("published") or "")
    year = published[:4] if len(published) >= 4 and published[:4].isdigit() else "2024"
    primary_category = str(paper.get("primary_category") or "cs.AI")
    abs_url = str(paper.get("abs_url") or (ARXIV_ABS_TEMPLATE.format(arxiv_id=arxiv_id) if arxiv_id else ""))
    key = paper.get("bibtex_key") or build_bibtex_key(authors, year, title, arxiv_id)

    lines = [
        f"@article{{{key},",
        f"  title={{{{{title}}}}},",
        f"  author={{{author_str}}},",
        f"  year={{{year}}},",
    ]
    if arxiv_id:
        lines.append(f"  journal={{arXiv preprint arXiv:{arxiv_id}}},")
        lines.append(f"  eprint={{{arxiv_id}}},")
        lines.append("  archivePrefix={arXiv},")
        lines.append(f"  primaryClass={{{primary_category}}},")
    if abs_url:
        lines.append(f"  url={{{abs_url}}},")
    lines.append("}")
    return "\n".join(lines)


def parse_arxiv_atom_xml(xml_text: str) -> List[Dict[str, Any]]:
    """解析 arXiv Atom XML 响应为结构化论文元数据列表"""
    if not xml_text or not xml_text.strip():
        return []
    root = ET.fromstring(xml_text)
    papers: List[Dict[str, Any]] = []

    for entry in root.findall("atom:entry", _ATOM_NS):
        raw_id = (entry.findtext("atom:id", default="", namespaces=_ATOM_NS) or "").strip()
        if not raw_id:
            continue
        try:
            versioned_id = normalize_arxiv_id(raw_id)
        except ValueError:
            continue
        base_id = strip_arxiv_version(versioned_id)

        title = re.sub(r"\s+", " ", (entry.findtext("atom:title", default="", namespaces=_ATOM_NS) or "")).strip()
        summary = re.sub(r"\s+", " ", (entry.findtext("atom:summary", default="", namespaces=_ATOM_NS) or "")).strip()
        published = (entry.findtext("atom:published", default="", namespaces=_ATOM_NS) or "").strip()[:10]
        updated = (entry.findtext("atom:updated", default="", namespaces=_ATOM_NS) or "").strip()[:10]

        authors = [
            (author.findtext("atom:name", default="", namespaces=_ATOM_NS) or "").strip()
            for author in entry.findall("atom:author", _ATOM_NS)
        ]
        authors = [a for a in authors if a]

        categories = [
            cat.attrib.get("term", "").strip()
            for cat in entry.findall("atom:category", _ATOM_NS)
            if cat.attrib.get("term")
        ]
        primary_el = entry.find("arxiv:primary_category", _ATOM_NS)
        primary_category = (
            primary_el.attrib.get("term", "").strip()
            if primary_el is not None and primary_el.attrib.get("term")
            else (categories[0] if categories else "cs.AI")
        )
        comment = re.sub(
            r"\s+",
            " ",
            (entry.findtext("arxiv:comment", default="", namespaces=_ATOM_NS) or ""),
        ).strip()

        pdf_url = ARXIV_PDF_TEMPLATE.format(arxiv_id=base_id)
        for link in entry.findall("atom:link", _ATOM_NS):
            if link.attrib.get("title") == "pdf" and link.attrib.get("href"):
                href = link.attrib["href"].strip()
                if href.startswith("http://"):
                    href = "https://" + href[len("http://"):]
                pdf_url = href
                break

        abs_url = ARXIV_ABS_TEMPLATE.format(arxiv_id=base_id)
        year = published[:4] if len(published) >= 4 else ""
        bibtex_key = build_bibtex_key(authors, year, title, base_id)

        paper: Dict[str, Any] = {
            "arxiv_id": base_id,
            "versioned_id": versioned_id,
            "title": title,
            "authors": authors,
            "summary": summary,
            "published": published,
            "updated": updated,
            "categories": categories,
            "primary_category": primary_category,
            "comment": comment,
            "abs_url": abs_url,
            "pdf_url": pdf_url,
            "bibtex_key": bibtex_key,
        }
        paper["bibtex"] = generate_bibtex_entry(paper)
        papers.append(paper)

    return papers


class PaperService:
    """学术论文检索、缓存与 PDF 下载服务"""

    def __init__(
        self,
        papers_dir: Optional[str] = None,
        cache_ttl: int = DEFAULT_CACHE_TTL_SECONDS,
    ):
        base_dir = papers_dir or os.getenv("PAPERS_DIR", "./data/papers")
        self.papers_dir = Path(base_dir)
        self.papers_dir.mkdir(parents=True, exist_ok=True)
        self.cache_file = self.papers_dir / "search_cache.json"
        self.index_file = self.papers_dir / "metadata_index.json"
        self.cache_ttl = cache_ttl

        self._search_cache: Dict[str, Dict[str, Any]] = self._load_json(self.cache_file)
        self._metadata_index: Dict[str, Dict[str, Any]] = self._load_json(self.index_file)
        self._openalex_open_until: float = 0.0
        self._io_lock = asyncio.Lock()

    @staticmethod
    def _load_json(path: Path) -> Dict[str, Any]:
        if not path.exists():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception as e:
            logger.warning(f"[PaperService] 读取缓存失败 {path}: {e}")
            return {}

    @staticmethod
    def _atomic_write_json(path: Path, data: Dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_suffix(f".{uuid.uuid4().hex[:8]}.tmp")
        tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp_path, path)

    def _cache_key(self, query: str, category: str, max_results: int, sort_by: str) -> str:
        raw = f"{query.strip().lower()}|{category.strip().lower()}|{max_results}|{sort_by}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]

    async def _remember_papers(self, papers: List[Dict[str, Any]]) -> None:
        if not papers:
            return
        async with self._io_lock:
            changed = False
            for p in papers:
                aid = strip_arxiv_version(str(p.get("arxiv_id") or ""))
                if not aid:
                    continue
                existing = self._metadata_index.get(aid, {})
                merged = {**existing, **p, "arxiv_id": aid}
                self._metadata_index[aid] = merged
                changed = True
            if changed:
                # 限制元数据索引上限，避免无限增长
                if len(self._metadata_index) > 1000:
                    keys = list(self._metadata_index.keys())[-800:]
                    self._metadata_index = {k: self._metadata_index[k] for k in keys}
                await asyncio.to_thread(self._atomic_write_json, self.index_file, self._metadata_index)

    def get_known_paper(self, arxiv_id: str) -> Optional[Dict[str, Any]]:
        """从本地索引获取已知论文元数据"""
        try:
            base_id = strip_arxiv_version(normalize_arxiv_id(arxiv_id))
        except ValueError:
            return None
        return self._metadata_index.get(base_id)

    def get_known_papers_map(self) -> Dict[str, Dict[str, Any]]:
        """返回本地已知论文元数据快照（供引用核验使用）"""
        return dict(self._metadata_index)

    async def search_arxiv(
        self,
        query: str,
        category: Optional[str] = None,
        max_results: int = 8,
        sort_by: str = "relevance",
        use_cache: bool = True,
    ) -> List[Dict[str, Any]]:
        """调用 arXiv 官方 API 检索论文（带 TTL 缓存与直接 ID 精确查询支持）"""
        cleaned_query = (query or "").strip()
        if not cleaned_query:
            raise ValueError("检索关键词或 arXiv ID 不能为空")

        max_results = max(1, min(int(max_results), 20))
        category = (category or "").strip()
        if sort_by not in ("relevance", "lastUpdatedDate", "submittedDate"):
            sort_by = "relevance"

        key = self._cache_key(cleaned_query, category, max_results, sort_by)
        now = time.time()
        if use_cache and key in self._search_cache:
            entry = self._search_cache[key]
            if now - float(entry.get("ts", 0)) < self.cache_ttl:
                cached_papers = entry.get("papers", [])
                logger.info(f"[PaperService] arXiv 缓存命中 | query={cleaned_query} | count={len(cached_papers)}")
                return cached_papers

        # 检测是否为直接 arXiv ID 或链接查询
        params: Dict[str, Any]
        direct_id: Optional[str] = None
        try:
            direct_id = strip_arxiv_version(normalize_arxiv_id(cleaned_query))
        except ValueError:
            direct_id = None

        if direct_id:
            params = {"id_list": direct_id, "start": 0, "max_results": 1}
        else:
            # 过滤掉潜在查询注入符号，仅保留安全检索词
            safe_q = re.sub(r"[\r\n]+", " ", cleaned_query).strip()
            if ":" in safe_q and any(
                safe_q.startswith(p) for p in ("ti:", "au:", "abs:", "cat:", "all:")
            ):
                search_expr = safe_q
            else:
                search_expr = f"all:{safe_q}"
            if category and re.match(r"^[a-z\-]+(?:\.[A-Za-z\-]+)?$", category):
                search_expr = f"({search_expr}) AND cat:{category}"
            params = {
                "search_query": search_expr,
                "start": 0,
                "max_results": max_results,
                "sortBy": sort_by,
                "sortOrder": "descending",
            }

        url = f"{ARXIV_API_URL}?{urlencode(params)}"
        logger.info(f"[PaperService] 查询 arXiv API | query={cleaned_query} | category={category or 'ALL'}")

        headers = {"User-Agent": "PaperPilot/1.0 (AI-Research-Workbench)"}
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True, headers=headers) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            xml_text = resp.text

        papers = parse_arxiv_atom_xml(xml_text)
        await self._remember_papers(papers)

        if use_cache:
            async with self._io_lock:
                self._search_cache[key] = {"ts": now, "papers": papers}
                # 限制缓存条目数
                if len(self._search_cache) > 200:
                    oldest_keys = sorted(
                        self._search_cache.keys(),
                        key=lambda k: self._search_cache[k].get("ts", 0),
                    )[:50]
                    for old_k in oldest_keys:
                        self._search_cache.pop(old_k, None)
                await asyncio.to_thread(self._atomic_write_json, self.cache_file, self._search_cache)

        return papers

    async def enrich_citation_metrics(self, arxiv_id: str) -> Dict[str, Any]:
        """
        尝试通过 OpenAlex 查询论文被引数与发表期刊/会议（带 429 熔断器）。
        云服务器共享 IP 触发限流时立即降级返回 arxiv_only，不阻塞主流程。
        """
        base_id = strip_arxiv_version(normalize_arxiv_id(arxiv_id))
        now = time.monotonic()
        if now < self._openalex_open_until:
            return {
                "arxiv_id": base_id,
                "citation_source": "arxiv_only_circuit_open",
                "cited_by_count": None,
                "venue": None,
            }

        url = OPENALEX_ARXIV_TEMPLATE.format(base_id=base_id)
        headers = {"User-Agent": "PaperPilot/1.0 (mailto:paperpilot@local.invalid)"}
        try:
            async with httpx.AsyncClient(timeout=5.0, follow_redirects=True, headers=headers) as client:
                resp = await client.get(url)
                if resp.status_code == 429:
                    self._openalex_open_until = time.monotonic() + CIRCUIT_OPEN_SECONDS
                    logger.warning(
                        f"[PaperService] OpenAlex 返回 429，开启熔断降级 {int(CIRCUIT_OPEN_SECONDS)}s"
                    )
                    return {
                        "arxiv_id": base_id,
                        "citation_source": "arxiv_only_rate_limited",
                        "cited_by_count": None,
                        "venue": None,
                    }
                if resp.status_code != 200:
                    return {
                        "arxiv_id": base_id,
                        "citation_source": "arxiv_only",
                        "cited_by_count": None,
                        "venue": None,
                    }
                payload = resp.json()
                primary_loc = payload.get("primary_location") or {}
                source = primary_loc.get("source") or {}
                return {
                    "arxiv_id": base_id,
                    "citation_source": "openalex",
                    "cited_by_count": payload.get("cited_by_count"),
                    "venue": source.get("display_name"),
                    "doi": payload.get("doi"),
                }
        except Exception as e:
            logger.debug(f"[PaperService] OpenAlex 引用增强失败，自动降级: {e}")
            return {
                "arxiv_id": base_id,
                "citation_source": "arxiv_only",
                "cited_by_count": None,
                "venue": None,
            }

    def get_local_pdf_path(self, arxiv_id: str) -> Path:
        """解析 arXiv 论文对应的安全本地缓存路径"""
        clean_id = strip_arxiv_version(normalize_arxiv_id(arxiv_id))
        safe_stem = clean_id.replace("/", "_")
        return safe_resolve_under(self.papers_dir, f"{safe_stem}.pdf")

    async def download_arxiv_pdf(
        self,
        arxiv_id: str,
        force_refresh: bool = False,
    ) -> Tuple[Path, Dict[str, Any]]:
        """
        安全下载 arXiv PDF 到白名单目录并返回 (本地路径, 论文元数据)。
        支持本地缓存复用、50MB 大小保护、PDF 魔数校验与原子落盘。
        """
        clean_id = strip_arxiv_version(normalize_arxiv_id(arxiv_id))
        target_path = self.get_local_pdf_path(clean_id)

        # 获取或补全元数据
        metadata = self.get_known_paper(clean_id)
        if not metadata:
            try:
                found = await self.search_arxiv(clean_id, max_results=1)
                metadata = found[0] if found else None
            except Exception as e:
                logger.warning(f"[PaperService] 获取 arXiv:{clean_id} 元数据失败: {e}")
                metadata = None

        if not metadata:
            metadata = {
                "arxiv_id": clean_id,
                "title": f"arXiv:{clean_id}",
                "authors": [],
                "summary": "",
                "published": "",
                "abs_url": ARXIV_ABS_TEMPLATE.format(arxiv_id=clean_id),
                "pdf_url": ARXIV_PDF_TEMPLATE.format(arxiv_id=clean_id),
                "bibtex_key": build_bibtex_key([], "", "", clean_id),
            }
            metadata["bibtex"] = generate_bibtex_entry(metadata)

        if target_path.exists() and not force_refresh and target_path.stat().st_size > 1024:
            logger.info(f"[PaperService] 复用本地缓存 PDF: {target_path.name}")
            return target_path, metadata

        pdf_url = ARXIV_PDF_TEMPLATE.format(arxiv_id=clean_id)
        logger.info(f"[PaperService] 正在下载 arXiv PDF: {pdf_url}")

        tmp_path = target_path.with_suffix(f".{uuid.uuid4().hex[:8]}.part")
        headers = {"User-Agent": "PaperPilot/1.0 (AI-Research-Workbench)"}
        total_bytes = 0
        magic_checked = False

        try:
            async with httpx.AsyncClient(timeout=60.0, follow_redirects=True, headers=headers) as client:
                async with client.stream("GET", pdf_url) as resp:
                    if resp.status_code != 200:
                        raise RuntimeError(f"下载 arXiv PDF 失败: HTTP {resp.status_code}")
                    with open(tmp_path, "wb") as f:
                        async for chunk in resp.aiter_bytes(chunk_size=65536):
                            if not chunk:
                                continue
                            if not magic_checked:
                                magic_checked = True
                                if not chunk.startswith(b"%PDF-"):
                                    raise ValueError("arXiv 返回内容不是有效的 PDF 文件")
                            total_bytes += len(chunk)
                            if total_bytes > MAX_PDF_BYTES:
                                raise ValueError("PDF 文件超过 50MB 大小限制")
                            f.write(chunk)
            if total_bytes < 1024:
                raise ValueError("下载的 PDF 文件异常偏小，可能拉取失败")
            os.replace(tmp_path, target_path)
            logger.info(f"[PaperService] PDF 下载完成: {target_path.name} ({total_bytes / 1024:.1f} KB)")
        except Exception:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
            raise

        await self._remember_papers([metadata])
        return target_path, metadata


# 全局单例实例
paper_service = PaperService()
