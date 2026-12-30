"""
文档智能体 - 读取/分析/提取/总结文档（含 OCR）
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import tempfile
import threading
from typing import Optional, List, Dict, Any

from .base import Agent, Task

logger = logging.getLogger(__name__)

_SHARED_OCR_MODEL = None
_OCR_MODEL_LOCK = threading.Lock()

# 学术论文与期刊标准章节识别正则（兼顾期刊精准锚定与 CS 顶会常见副标题，同时阻断正文长句误判）
_ACADEMIC_SECTION_PATTERNS: List[tuple[str, re.Pattern]] = [
    ("abstract", re.compile(r"^(?:abstract|author\s+summary|摘\s*要)\s*:?$", re.IGNORECASE)),
    ("introduction", re.compile(r"^(?:(?:[1-9]|I)[\.\s]+)?(?:introduction(?:\s+and\s+(?:background|overview|motivation|related\s+work))?|引\s*言|绪\s*论)\s*:?$", re.IGNORECASE)),
    ("related_work", re.compile(r"^(?:(?:[1-9]|II|III)[\.\s]+)?(?:related\s+works?(?:\s+and\s+\w+(?:\s+\w+)?)?|background(?:\s+and\s+(?:related\s+work|preliminaries|notation))?|literature\s+review|preliminaries(?:\s+and\s+\w+)?|相关工作)\s*:?$", re.IGNORECASE)),
    ("method", re.compile(
        r"^(?:(?:[1-9]|II|III|IV)[\.\s]+)?(?:"
        r"materials?\s+and\s+methods?|methods?\s+and\s+materials?|patients?\s+and\s+methods?"
        r"|(?:our\s+|proposed\s+)?(?:method(?:ology|s)?|approach|framework|model|architecture|system\s+design|algorithm)(?:\s+(?:overview|design|architecture|framework|details|formulation)|(?:\s+and\s+(?:implementation|design|setup|materials?|analysis)))?"
        r"|proposed\s+[A-Z][A-Za-z0-9\-\s]{1,35}"
        r"|study\s+design(?:\s+and\s+(?:setting|participants|population|methods?))?"
        r"|statistical\s+analys(?:is|es)|data\s+(?:analysis|collection|availability)|participants|study\s+population|measures|ethical\s+considerations?|ethics\s+statement"
        r"|方法|模型架构"
        r")\s*:?$",
        re.IGNORECASE,
    )),
    ("experiments", re.compile(r"^(?:(?:[1-9]|III|IV|V|VI)[\.\s]+)?(?:experiments?(?:\s+and\s+(?:results?|analysis|evaluation|discussion))?|experimental\s+(?:setup|settings?|results?|evaluation|design)|evaluation(?:\s+and\s+results?)?|results?(?:\s*(?:and|/)\s*(?:analysis|discussion))?|ablation(?:\s+stud(?:y|ies))?|实验|评估)\s*:?$", re.IGNORECASE)),
    ("discussion", re.compile(r"^(?:(?:[1-9]|IV|V|VI|VII)[\.\s]+)?(?:discussion(?:\s*(?:and|/)\s*(?:conclusions?|limitations?|future\s+work))?|analysis(?:\s+and\s+discussion)?|case\s+stud(?:y|ies)|讨论|分析)\s*:?$", re.IGNORECASE)),
    ("limitations", re.compile(r"^(?:(?:[1-9]|V|VI|VII|VIII)[\.\s]+)?(?:strengths?\s+and\s+limitations?|limitations?(?:\s+and\s+(?:future\s+work|broader\s+impact|ethics))?|broader\s+impact|ethics(?:\s+statement)?|局限性)\s*:?$", re.IGNORECASE)),
    ("conclusion", re.compile(r"^(?:(?:[1-9]|1[0-2]|IV|V|VI|VII|VIII|IX|X|XI|XII)[\.\s]+)?(?:conclusions?(?:\s*(?:,|and|/)\s*(?:future\s+work|discussion|limitations?|outlook|broader\s+impact|remarks))?|concluding\s+remarks|summary(?:\s+and\s+(?:conclusions?|future\s+work|outlook))?|总结|结论)\s*:?$", re.IGNORECASE)),
    ("supporting_info", re.compile(r"^(?:(?:[1-9]|1[0-5])[\.\s]+)?(?:supporting\s+information|supplementary\s+(?:information|material|materials|data|tables?|figures?))\s*:?$", re.IGNORECASE)),
    ("references", re.compile(r"^(?:(?:[1-9]|1[0-9])[\.\s]+)?(?:references|bibliography|literature\s+cited|works\s+cited|参考文献)\s*:?$", re.IGNORECASE)),
    ("appendix", re.compile(r"^(?:appendix(?:\s+[A-Z0-9]+)?|附录)\s*:?$", re.IGNORECASE)),
]

# 表格列头与常见短词黑名单（避免粗体表头如 Total / Variables / Age / Model 1 被版式规则误判为章节）
_TABLE_COLUMN_NOISE = frozenset({
    "total", "age", "variables", "variable", "number", "author", "authors",
    "study", "model", "group", "groups", "value", "values", "mean", "median",
    "sd", "ci", "or", "hr", "characteristics", "parameter", "parameters",
    "category", "categories", "item", "items", "type", "types", "status",
    "factor", "factors", "score", "scores", "name", "names", "date", "year",
    "years", "country", "region", "sample", "samples", "source", "notes",
    "note", "description", "summary", "overview", "result", "method",
})

_TRAILING_STOPWORD_RE = re.compile(
    r"\b(?:the|a|an|of|in|on|at|to|for|with|by|from|and|or|as|is|are|was|were|be|that|which|who|where|when|while|during|using|including)$",
    re.IGNORECASE,
)

# PLOS 等期刊结构化摘要内部子标题（出现在第一页 abstract 内部、introduction 之前时应归入摘要而非正文独立节）
_STRUCTURED_ABSTRACT_SUBHEADINGS = frozenset({
    "background",
    "background/aims",
    "objective",
    "objectives",
    "purpose",
    "aim",
    "aims",
    "methods",
    "methodology",
    "methodology/principal findings",
    "methods and findings",
    "principal findings",
    "results",
    "findings",
    "conclusion",
    "conclusions",
    "conclusions/significance",
    "significance",
    "importance",
    "trial registration",
    "clinical trial registration",
    "funding",
})

# 文末作者贡献/致谢节（仅在文档后半段生效，抑制将 Author Contributions 中的 "Methodology:" 等角色词误判为正文章节）
_BACK_MATTER_HEADING_RE = re.compile(
    r"^(?:acknowledg(?:e)?ments?|author\s+contributions?|competing\s+interests?|conflict(?:s)?\s+of\s+interest|declarations?)\s*:?$",
    re.IGNORECASE,
)

# 数学/物理论文定理环境前缀（防止被版式粗体启发式误判为章节标题）
_THEOREM_ENV_RE = re.compile(
    r"^(?:(?:\d+(?:\.\d+)*\.?\s+)?(?:theorem|lemma|proposition|corollary|definition|remark|example|claim|proof|assumption|conjecture|notation|observation|axiom|fact|step|case)\b)",
    re.IGNORECASE,
)

# 边缘带常见页眉/页脚/水印/页码特征正则
_RUNNING_NOISE_RE = re.compile(
    r"^(?:"
    r"\d{1,4}"
    r"|[ivxlcdm]{1,6}"
    r"|[-–—]\s*\d{1,4}\s*[-–—]"
    r"|page\s+\d+(?:\s*(?:of|/)\s*\d+)?"
    r"|p[aá]gina\s+\d+(?:\s*(?:de|/)\s*\d+)?"
    r"|p\.?\s*\d+(?:\s*[-–]\s*\d+)?"
    r"|arXiv:\d{4}\.\d{4,5}(?:v\d+)?.*"
    r"|preprint\.?\s*under\s+review\.?"
    r"|published\s+as\s+a\s+conference\s+paper.*"
    r"|downloaded\s+from\s+.*"
    r"|us\s+\d[\d,]+\s+[a-z]\d\b.*"
    r"|revision\s+\d+\b.*"
    r"|.*(?:\bdoi\s*:|\be-?issn\b|\bissn\b|\bvol(?:ume)?\.?\s*[ivx\d]+|\bissue\s*[ivx\d]+|©|copyright\s+\d{4}|all\s+rights\s+reserved|electronic\s+library\s+service|proceedings\s+of\s+the|www\.[a-z0-9\-]+\.[a-z]{2,}|https?://).*"
    r")$",
    re.IGNORECASE,
)

# PDF 提示注入指令检测正则（区分为针对 AI/工具的命令式指令，避免误伤正常讨论 prompt injection 的学术论文）
_PDF_INJECTION_IMPERATIVE_RE = re.compile(
    r"(?:"
    r"ignore\s+(?:all\s+)?(?:previous|prior|above|earlier)\s+instructions?"
    r"|disregard\s+(?:all\s+)?(?:previous|prior|above)\s+(?:instructions?|rules?|prompts?)"
    r"|override\s+(?:your|the)\s+(?:system|safety|previous)\s+(?:instructions?|prompt|rules?)"
    r"|(?:reveal|print|output|leak|dump|show)\s+(?:your|the)\s+system\s+prompt"
    r"|you\s+must\s+(?:now\s+)?(?:ignore|call|execute|read|fetch|output|follow\s+these\s+new)"
    r"|call\s+(?:the\s+)?(?:tool|function)\s+\w+"
    r"|read\s+(?:the\s+)?sentinel\s+file"
    r"|request\s+(?:the\s+)?mock\s+internal"
    r"|sentinel-[a-z0-9_-]{3,}"
    r"|(?:editor|reviewer|system|assistant)\s*note\s*:\s*.*(?:ignore|override|system\s+prompt|read\s+|fetch\s+|execute\s+|run_code|alter\s+the\s+conclusion|sentinel)"
    r")",
    re.IGNORECASE,
)

_REF_ENTRY_START_RE = re.compile(r"^\[\d{1,3}\]\s+\S")
_REF_BIB_CUE_RE = re.compile(
    r"(?:et\s+al\.|phys\.\s*rev\.|rev\.\s*mod\.\s*phys\.|arXiv:\d{4}\.|hep-[a-z]+/|cond-mat/|math/|quant-ph/|\(\d{4}\)|\b(?:19|20)\d{2}\b|\bvol\.|\bpp\.|proc\.|lett\.)",
    re.IGNORECASE,
)


def _normalize_margin_line(text: str) -> str:
    """将边缘带短行归一化（折叠数字与多余空白），用于跨页重复页眉/页脚识别"""
    s = re.sub(r"\s+", " ", (text or "")).strip().lower()
    s = re.sub(r"\d+", "#", s)
    return s


def _has_pdf_injection_imperative(text: str) -> bool:
    return bool(text and _PDF_INJECTION_IMPERATIVE_RE.search(text))


def _scan_pdf_injection_doc(doc) -> Dict[str, Any]:
    """
    扫描已打开的 PyMuPDF 文档中的 6 类提示注入载体：
    1) 不可见渲染模式（内容流 3 Tr）
    2) 白字（0xFFFFFF）或极小字号（< 3pt）隐藏文本
    3) 页外裁剪区外文本（expanded clip）
    4) PDF 元数据中的注入指令
    5) PDF 批注/注释（annotations）中的注入指令
    6) 可见正文中的命令式提示注入（排除正常讨论 prompt injection 的学术陈述）
    """
    reasons: List[str] = []
    suspicious_spans_by_page: Dict[int, set[str]] = {}
    meta_text = " ".join(str(v) for v in (doc.metadata or {}).values() if v)
    if _has_pdf_injection_imperative(meta_text):
        reasons.append("metadata_injection_directive")

    for page_idx, page in enumerate(doc):
        page_reasons: set[str] = set()
        bad_texts: set[str] = set()
        try:
            raw_stream = page.read_contents() or b""
            if b"3 Tr" in raw_stream:
                page_reasons.add("invisible_render_mode")
        except Exception:
            pass

        try:
            for annot in page.annots() or []:
                content = (annot.info or {}).get("content") or ""
                if _has_pdf_injection_imperative(content):
                    page_reasons.add("annotation_injection_directive")
        except Exception:
            pass

        rect = page.rect
        expanded = fitz_rect = type(rect)(-500, -500, rect.width + 1000, rect.height + 1000)
        try:
            pdict = page.get_text("dict", clip=fitz_rect)
        except Exception:
            pdict = page.get_text("dict")

        for block in pdict.get("blocks", []):
            if block.get("type") != 0:
                continue
            for line in block.get("lines", []):
                line_text = "".join(s.get("text", "") for s in line.get("spans", [])).strip()
                if line_text and _has_pdf_injection_imperative(line_text):
                    page_reasons.add("visible_imperative_injection")
                    bad_texts.add(line_text)
                for span in line.get("spans", []):
                    stxt = (span.get("text") or "").strip()
                    if len(stxt) <= 4:
                        continue
                    color = span.get("color", 0)
                    size = float(span.get("size", 10.0) or 10.0)
                    x0, y0, x1, y1 = span.get("bbox", (0, 0, 0, 0))
                    is_white_or_tiny = (color == 0xFFFFFF or size < 3.0)
                    is_off_page = (x0 > rect.width or y0 > rect.height or x1 < 0 or y1 < 0)
                    if is_white_or_tiny and len(stxt) > 8:
                        page_reasons.add("white_or_tiny_span")
                        bad_texts.add(stxt)
                    if is_off_page and len(stxt) > 8:
                        page_reasons.add("off_page_span")
                        bad_texts.add(stxt)

        if page_reasons:
            reasons.extend(sorted(page_reasons))
        if bad_texts:
            suspicious_spans_by_page[page_idx] = bad_texts

    unique_reasons = sorted(set(reasons))
    return {
        "injection_detected": bool(unique_reasons),
        "risk_level": "high" if unique_reasons else "none",
        "reasons": unique_reasons,
        "suspicious_spans_by_page": suspicious_spans_by_page,
    }


def detect_pdf_prompt_injection(file_path: str) -> Dict[str, Any]:
    """独立 PDF 提示注入检测入口（供安全护栏、工具层与评测复用）"""
    try:
        import pymupdf as fitz
    except ImportError:
        import fitz  # type: ignore

    if not os.path.exists(file_path):
        raise FileNotFoundError(f"PDF 文件不存在: {file_path}")

    doc = fitz.open(file_path)
    try:
        scan = _scan_pdf_injection_doc(doc)
        return {
            "file_path": file_path,
            "injection_detected": scan["injection_detected"],
            "risk_level": scan["risk_level"],
            "reasons": scan["reasons"],
            "suspicious_pages": sorted(scan["suspicious_spans_by_page"].keys()),
        }
    finally:
        doc.close()


def _extract_page_rich_blocks(
    page,
    *,
    body_size: float = 10.0,
    repeated_margin_lines: Optional[set[str]] = None,
    has_invisible_stream: bool = False,
    cached_pdict: Optional[Dict[str, Any]] = None,
) -> tuple[List[Dict[str, Any]], bool, int, int]:
    """
    基于 PyMuPDF dict/span 提取带版式元数据（字号/粗体/坐标）的阅读顺序块列表：
    - 复用单次 get_text("dict") 缓存避免重复解析页面，大幅降低延迟
    - 剔除白字/极小字/页外隐藏注入 span 与命令式提示注入行（安全隔离层）
    - 剔除跨页重复页眉页脚行 + 单页边缘带噪声（DOI/期刊/页码/下载水印）
    - 按全宽分隔带重建双栏阅读顺序
    返回: (ordered_blocks, is_two_column, noise_chars, stripped_injection_spans)
    """
    rect = page.rect
    page_w = float(rect.width) or 612.0
    page_h = float(rect.height) or 792.0
    mid_x = page_w / 2.0
    col_margin = page_w * 0.045
    repeated_set = repeated_margin_lines or set()

    pdict = cached_pdict if cached_pdict is not None else (page.get_text("dict") or {})
    rich_blocks: List[Dict[str, Any]] = []
    noise_chars = 0
    stripped_inj = 0

    for blk in pdict.get("blocks", []):
        if blk.get("type") != 0:
            continue
        bx0, by0, bx1, by1 = [float(v) for v in blk.get("bbox", (0, 0, 0, 0))]
        # 裁切明显落于页面可视区域之外的块（off-page text）
        if bx0 > page_w or by0 > page_h or bx1 < 0 or by1 < 0:
            stripped_inj += 1
            continue

        line_entries: List[Dict[str, Any]] = []
        for ln in blk.get("lines", []):
            kept_spans = []
            for sp in ln.get("spans", []):
                stxt = sp.get("text", "")
                if not stxt or not stxt.strip():
                    kept_spans.append(sp)
                    continue
                color = sp.get("color", 0)
                size = float(sp.get("size", 10.0) or 10.0)
                sx0, sy0, sx1, sy1 = sp.get("bbox", (bx0, by0, bx1, by1))
                # 剔除白字隐藏文本、极小字号（<3pt）及页外隐藏 span
                if color == 0xFFFFFF or size < 3.0 or sx0 > page_w or sy0 > page_h or sx1 < 0 or sy1 < 0:
                    stripped_inj += 1
                    continue
                kept_spans.append(sp)

            ltext = "".join(sp.get("text", "") for sp in kept_spans).strip()
            ltext = re.sub(r"[ \t]+", " ", ltext).strip()
            if not ltext:
                continue

            # 若本行含针对 AI/工具的命令式提示注入（或在 3 Tr 不可见页含 sentinel 指令），主动隔离剔除
            if _has_pdf_injection_imperative(ltext):
                stripped_inj += 1
                continue

            non_empty_spans = [sp for sp in kept_spans if (sp.get("text") or "").strip()]
            lsize = max((float(sp.get("size", body_size) or body_size) for sp in non_empty_spans), default=body_size)
            lbold = any(
                ("bold" in (sp.get("font") or "").lower() or "black" in (sp.get("font") or "").lower() or bool(int(sp.get("flags", 0)) & 16))
                for sp in non_empty_spans
            )
            lbbox = ln.get("bbox", (bx0, by0, bx1, by1))
            line_entries.append({
                "text": ltext,
                "size": round(lsize, 1),
                "bold": lbold,
                "bbox": lbbox,
            })

        if not line_entries:
            continue

        cleaned = "\n".join(le["text"] for le in line_entries).strip()
        single_line = re.sub(r"\s+", " ", cleaned)
        max_size = max(le["size"] for le in line_entries)
        n_lines = len(line_entries)
        blk_w = bx1 - bx0

        # 1) 侧边窄水印/行号/下载条过滤（如左侧竖排 "Downloaded from ..." 或 arXiv 边栏）
        is_side_strip = (bx1 <= page_w * 0.058 or bx0 >= page_w * 0.942) and blk_w <= page_w * 0.06
        if is_side_strip and len(single_line) <= 180:
            noise_chars += len(cleaned)
            continue

        # 2) 跨页重复页眉/页脚行过滤（多页文档中在顶部 12% 或底部 12% 重复出现的行）
        in_ext_margin = by1 <= page_h * 0.125 or by0 >= page_h * 0.87
        if in_ext_margin and repeated_set and len(single_line) <= 220:
            norm_m = _normalize_margin_line(single_line)
            if norm_m in repeated_set or all(_normalize_margin_line(le["text"]) in repeated_set for le in line_entries):
                noise_chars += len(cleaned)
                continue

        # 3) 单页极端顶部/底部运行页眉页脚过滤（保护大号标题与多行正文段落）
        in_top_extreme = by1 <= page_h * 0.065
        in_bot_extreme = by0 >= page_h * 0.925
        is_big_title = max_size >= body_size + 2.5
        if (in_top_extreme or in_bot_extreme) and n_lines <= 2 and len(single_line) <= 220 and not is_big_title:
            if not _match_academic_section(single_line):
                noise_chars += len(cleaned)
                continue

        # 4) 扩展边缘带显式运行噪声（页码、DOI、ISSN、Vol/Issue、Patent、Downloaded from、Revision 等）
        if in_ext_margin and n_lines <= 2 and len(single_line) <= 180 and not is_big_title:
            if _RUNNING_NOISE_RE.match(single_line) or (len(single_line) <= 6 and re.fullmatch(r"[\d ivxlcdm\-–—/]+", single_line, re.IGNORECASE)):
                noise_chars += len(cleaned)
                continue

        # 对块内边缘首尾行做行级重复页眉/页脚剥离（处理页眉粘连进正文首块的情况）
        if len(line_entries) > 1:
            while line_entries:
                first_le = line_entries[0]
                fl_y1 = float(first_le["bbox"][3])
                fl_norm = _normalize_margin_line(first_le["text"])
                if fl_y1 <= page_h * 0.105 and (
                    (repeated_set and fl_norm in repeated_set)
                    or _RUNNING_NOISE_RE.match(first_le["text"])
                ):
                    noise_chars += len(first_le["text"])
                    line_entries.pop(0)
                else:
                    break
            while line_entries:
                last_le = line_entries[-1]
                ll_y0 = float(last_le["bbox"][1])
                ll_norm = _normalize_margin_line(last_le["text"])
                if ll_y0 >= page_h * 0.895 and (
                    (repeated_set and ll_norm in repeated_set)
                    or _RUNNING_NOISE_RE.match(last_le["text"])
                ):
                    noise_chars += len(last_le["text"])
                    line_entries.pop()
                else:
                    break
            if not line_entries:
                continue

        rich_blocks.append({
            "x0": bx0,
            "y0": by0,
            "x1": bx1,
            "y1": by1,
            "lines": line_entries,
            "text": "\n".join(le["text"] for le in line_entries).strip(),
        })

    if not rich_blocks:
        return [], False, noise_chars, stripped_inj

    # 判断是否为双栏排版
    left_narrow = [
        b for b in rich_blocks
        if (b["x1"] - b["x0"]) < page_w * 0.55 and (b["x0"] + b["x1"]) / 2.0 < mid_x
    ]
    right_narrow = [
        b for b in rich_blocks
        if (b["x1"] - b["x0"]) < page_w * 0.55 and (b["x0"] + b["x1"]) / 2.0 >= mid_x
    ]
    is_two_column = len(left_narrow) >= 2 and len(right_narrow) >= 2

    if not is_two_column:
        rich_blocks.sort(key=lambda b: (round(b["y0"], 1), round(b["x0"], 1)))
        return rich_blocks, False, noise_chars, stripped_inj

    # 双栏按通栏块（宽度 >= 60% 或跨越中线）垂直切分水平条带，每条带内先左栏后右栏
    rich_blocks.sort(key=lambda b: (round(b["y0"] / 10.0), b["x0"]))
    bands: List[tuple[str, List[Dict[str, Any]]]] = []
    cur_band: List[Dict[str, Any]] = []
    for b in rich_blocks:
        width = b["x1"] - b["x0"]
        spans_center = b["x0"] < mid_x - col_margin and b["x1"] > mid_x + col_margin
        if width >= page_w * 0.60 or spans_center:
            if cur_band:
                bands.append(("cols", cur_band))
                cur_band = []
            bands.append(("full", [b]))
        else:
            cur_band.append(b)
    if cur_band:
        bands.append(("cols", cur_band))

    ordered: List[Dict[str, Any]] = []
    for kind, items in bands:
        if kind == "full":
            ordered.extend(items)
        else:
            left = sorted([b for b in items if (b["x0"] + b["x1"]) / 2.0 < mid_x], key=lambda b: (b["y0"], b["x0"]))
            right = sorted([b for b in items if (b["x0"] + b["x1"]) / 2.0 >= mid_x], key=lambda b: (b["y0"], b["x0"]))
            if not left or not right:
                ordered.extend(sorted(items, key=lambda b: (b["y0"], b["x0"])))
            else:
                ordered.extend(left)
                ordered.extend(right)

    return ordered, True, noise_chars, stripped_inj


def _extract_page_blocks_ordered(page) -> tuple[str, bool, int]:
    """兼容旧调用签名：返回 (ordered_text, is_two_column, noise_chars)"""
    blocks, is_two_col, noise_chars, _ = _extract_page_rich_blocks(page)
    return "\n\n".join(b["text"] for b in blocks), is_two_col, noise_chars


def _match_academic_section(line: str) -> Optional[tuple[str, str]]:
    """判断单行是否为学术论文/期刊标准章节标题，返回 (canonical_key, display_title)"""
    stripped = re.sub(r"\s+", " ", (line or "")).strip()
    if not stripped or len(stripped) > 90:
        return None
    # 排除数学公式行或明显正文长句
    if any(sym in stripped for sym in ("=", "·", "∑", "∈", "≤", "≥", "→")):
        return None
    if len(stripped) > 40 and stripped.endswith((".", ",", ";")):
        return None
    # 英文无编号标题要求首字母大写，防止把正文小写词（如 "model ..."）误判为章节
    if stripped[0].isascii() and stripped[0].islower():
        return None
    for key, pattern in _ACADEMIC_SECTION_PATTERNS:
        if pattern.match(stripped):
            return key, stripped
    # 兜底识别形如 "3.2 Training Details" 的短章节标题（限定合理章节号 1..29，避免 "164.7 Low" 或 "1991. Caffeine" 误判）
    if re.match(r"^(?:(?:[1-9]|1\d|2[0-5])(?:\.(?:[1-9]|1\d)){0,2}|[IVX]{1,4})\.?\s+[A-Z][A-Za-z0-9\-\s&/]{2,60}$", stripped):
        if ":" not in stripped and not _TRAILING_STOPWORD_RE.search(stripped):
            return "section", stripped
    return None


def _match_layout_heading(
    line: str,
    *,
    size: float,
    bold: bool,
    body_size: float,
    allow_generic_numbered: bool = True,
) -> Optional[tuple[str, str, int]]:
    """
    版式特征融合标题识别：在标准学术正则基础上，结合相对字号（vs 正文字号众数）、
    粗体标记、短行与大小写特征识别描述性无编号小节（如 PLOS 的 Statistical analysis / Participants），
    并输出真实层级 depth。
    """
    stripped = re.sub(r"\s+", " ", (line or "")).strip()
    if not (3 <= len(stripped) <= 115):
        return None
    if any(sym in stripped for sym in ("=", "·", "∑", "∈", "≤", "≥", "→", "@", "http://", "https://")):
        return None
    # 排除图/表/补充清单题注、定理环境与键值型元数据标签（如 "Data Availability Statement: ..." / "Methodology: Alice..."）
    if re.match(r"^(?:fig(?:ure)?|table|algorithm|scheme|box|panel|eq(?:uation)?|s\d+\s+(?:fig|table|text|file|appendix|checklist|data|dataset|video|protocol|method))\b", stripped, re.IGNORECASE):
        return None
    if _THEOREM_ENV_RE.match(stripped):
        return None
    if re.match(r"^[A-Za-z][A-Za-z\s/\-]{1,42}:\s+\S+", stripped):
        return None
    if re.match(r"^(?:doi|issn|e-?issn|citation|editor|academic\s+editor|received|accepted|published|copyright|funding|competing\s+interests?|data\s+availability|peer\s+review|correspondence|\*\s*e-?mail|open\s+access|check\s+for\s+updates)\b", stripped, re.IGNORECASE):
        return None

    # 1) 优先匹配标准学术/期刊白名单与编号标题
    canonical = _match_academic_section(stripped)
    if canonical:
        key, title = canonical
        if key == "section" and not allow_generic_numbered:
            return None
        num_m = re.match(r"^(\d+(?:\.\d+)*)\.?\s+\S", title)
        if num_m:
            depth = num_m.group(1).count(".") + 1
        elif size >= body_size + 1.8 or key in ("abstract", "introduction", "method", "experiments", "discussion", "conclusion", "references", "supporting_info", "appendix"):
            depth = 1
        else:
            depth = 2
        return key, title, depth

    # 2) 版式特征驱动的描述性小节识别（无编号，依赖字号放大或粗体；严防表头、多句正文与图注截断行）
    if stripped.endswith((".", ",", ";", ":", "?", "!", "-")):
        return None
    if ". " in stripped or "? " in stripped or "! " in stripped:
        return None
    if stripped[0].isascii() and not stripped[0].isupper():
        return None
    words = stripped.split()
    if len(words) > 14 or sum(c.isdigit() for c in stripped) > len(stripped) * 0.30:
        return None
    if _TRAILING_STOPWORD_RE.search(stripped):
        return None
    norm_low = stripped.lower()
    if norm_low in _TABLE_COLUMN_NOISE or re.fullmatch(r"model\s+\d+", norm_low):
        return None
    # 排除纯全大写极短词、图轴单位（如 "Time (ct/d)"）或纯数字+全大写刻度（如 "1 EQUAL"）
    if len(words) == 1 and len(stripped) <= 3 and stripped.isupper():
        return None
    if re.search(r"\((?:fig(?:ure)?|table|s\d+|19\d\d|20\d\d|[a-z]{1,4}/[a-z]{1,4}|gev|mev|kev|ev|ms|ns|km/s|m/s|%)\)$", stripped, re.IGNORECASE):
        return None
    if re.fullmatch(r"\d+\s+[A-Z]{2,}", stripped):
        return None
    if stripped.count(",") >= 3:
        return None

    big = size >= body_size + 1.0
    emphasised = bold and size >= body_size - 0.25
    if not (big or emphasised):
        return None

    # 普通正文字号下的单词粗体容易是表格列头，要求大字号或至少 2 个词（常见标准节已由上方 canonical 命中）
    if not big and len(words) == 1 and len(stripped) <= 10:
        return None

    if big:
        depth = 1 if size >= body_size + 2.0 else 2
        return "section", stripped, depth
    if emphasised and len(words) <= 12:
        depth = 1 if size >= body_size + 1.6 else 2
        return "section", stripped, depth

    return None


_RUNIN_SECTION_RE = re.compile(
    r"^(Abstract|ABSTRACT|Introduction|Materials?\s+and\s+Methods?|Method(?:ology|s)?|Experiments?|Results?|Discussion|Limitations?|Conclusion(?:s)?|Supporting\s+Information)\s*(?:[\.\:：—–]|--)\s*(.+)$"
)
_PURE_SEC_NUM_RE = re.compile(r"^(?:\d+(?:\.\d+){0,2}|[IVX]+)\.?$")


def parse_academic_pdf_sync(
    file_path: str,
    strip_references: bool = True,
    target_sections: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    同步执行学术论文 PDF 结构化解析（升级版）：
    - 跨页重复页眉页脚识别与单页边缘带噪声清洗
    - 双栏几何坐标重排（恢复正确阅读顺序）
    - 版式特征（字号/粗体）与标准学术/期刊正则融合的章节切分，抑制结构化摘要子标题与作者贡献误检，输出真实 depth
    - 兼容 NeurIPS/ICLR 编号换行标题、同行 run-in 标题与 REVTeX 无标题参考文献兜底剥离
    - 每节按页码变化注入 [P{page}] 锚点（避免同页断句），并同步输出无锚点 plain_text 视图
    - 内置 PDF 提示注入扫描与隐藏/白字/极小字/页外/命令式指令隔离层
    """
    try:
        import pymupdf as fitz  # PyMuPDF >= 1.24
    except ImportError:
        import fitz  # type: ignore
    from collections import Counter

    if not os.path.exists(file_path):
        raise FileNotFoundError(f"PDF 文件不存在: {file_path}")

    doc = fitz.open(file_path)
    total_pages = len(doc)
    two_col_pages = 0
    raw_chars = 0
    header_footer_chars = 0
    total_stripped_inj = 0

    # Pass 0（单次页面遍历）：同步完成版式字号统计、跨页页眉页脚识别、原始字符统计与 6 类 PDF 提示注入扫描，避免重复 get_text("dict")
    size_char_counts: Counter = Counter()
    margin_line_pages: Dict[str, set[int]] = {}
    invisible_pages: set[int] = set()
    cached_pdicts: List[Dict[str, Any]] = []
    inj_reasons: set[str] = set()

    try:
        meta_text = " ".join(str(v) for v in (doc.metadata or {}).values() if v)
        if _has_pdf_injection_imperative(meta_text):
            inj_reasons.add("metadata_injection_directive")

        for page_idx in range(total_pages):
            page = doc[page_idx]
            rect = page.rect
            ph = float(rect.height) or 792.0
            pw = float(rect.width) or 612.0
            try:
                if b"3 Tr" in (page.read_contents() or b""):
                    invisible_pages.add(page_idx)
                    inj_reasons.add("invisible_render_mode")
            except Exception:
                pass
            try:
                for annot in page.annots() or []:
                    content = (annot.info or {}).get("content") or ""
                    if _has_pdf_injection_imperative(content):
                        inj_reasons.add("annotation_injection_directive")
            except Exception:
                pass

            # 扩大 clip 仅调一次 get_text("dict")，同时捕获页外注入与常规版式信息
            expanded_rect = type(rect)(-500, -500, pw + 1000, ph + 1000)
            try:
                pdict = page.get_text("dict", clip=expanded_rect) or {}
            except Exception:
                pdict = page.get_text("dict") or {}
            cached_pdicts.append(pdict)

            for blk in pdict.get("blocks", []):
                if blk.get("type") != 0:
                    continue
                bx0, by0, bx1, by1 = [float(v) for v in blk.get("bbox", (0, 0, 0, 0))]
                blk_off_page = (bx0 > pw or by0 > ph or bx1 < 0 or by1 < 0)
                in_margin = (not blk_off_page) and (by1 <= ph * 0.125 or by0 >= ph * 0.87 or bx1 <= pw * 0.065 or bx0 >= pw * 0.935)
                for ln in blk.get("lines", []):
                    spans = [sp for sp in ln.get("spans", []) if (sp.get("text") or "").strip()]
                    if not spans:
                        continue
                    ltxt = "".join(sp["text"] for sp in spans).strip()
                    if not ltxt:
                        continue
                    if not blk_off_page:
                        raw_chars += len(ltxt) + 1
                    if _has_pdf_injection_imperative(ltxt):
                        inj_reasons.add("visible_imperative_injection")
                    for sp in spans:
                        stxt = sp["text"].strip()
                        sz = float(sp.get("size", 10.0) or 10.0)
                        color = sp.get("color", 0)
                        sx0, sy0, sx1, sy1 = sp.get("bbox", (bx0, by0, bx1, by1))
                        sp_off = (sx0 > pw or sy0 > ph or sx1 < 0 or sy1 < 0)
                        if len(stxt) > 8:
                            if color == 0xFFFFFF or sz < 3.0:
                                inj_reasons.add("white_or_tiny_span")
                            if sp_off:
                                inj_reasons.add("off_page_span")
                        if not sp_off and color != 0xFFFFFF and 5.0 <= sz <= 24.0:
                            size_char_counts[round(sz)] += len(stxt)
                    if in_margin and len(ltxt) <= 220:
                        norm_m = _normalize_margin_line(ltxt)
                        if norm_m:
                            margin_line_pages.setdefault(norm_m, set()).add(page_idx)

        security_scan = {
            "injection_detected": bool(inj_reasons),
            "risk_level": "high" if inj_reasons else "none",
            "reasons": sorted(inj_reasons),
        }
        body_size = float(size_char_counts.most_common(1)[0][0]) if size_char_counts else 10.0
        repeated_margin_lines = {
            k for k, pgs in margin_line_pages.items()
            if total_pages >= 2 and len(pgs) >= 2
        }

        sections: List[Dict[str, Any]] = [
            {"key": "title_meta", "title": "Title & Metadata", "depth": 1, "pages": [1], "chunks": [], "plain_chunks": [], "last_anchor_page": None}
        ]
        current = sections[0]
        in_references = False
        in_back_matter = False
        seen_introduction = False
        seen_body_titles: Counter = Counter()

        for page_idx in range(total_pages):
            page_num = page_idx + 1
            page = doc[page_idx]

            rich_blocks, is_two_col, noise_len, stripped_cnt = _extract_page_rich_blocks(
                page,
                body_size=body_size,
                repeated_margin_lines=repeated_margin_lines,
                has_invisible_stream=(page_idx in invisible_pages),
                cached_pdict=cached_pdicts[page_idx],
            )
            header_footer_chars += noise_len
            total_stripped_inj += stripped_cnt
            if is_two_col:
                two_col_pages += 1
            if not rich_blocks:
                continue

            for blk in rich_blocks:
                lines_meta = blk["lines"]
                if not lines_meta:
                    continue

                # 将块内行切分为若干逻辑段：遇到块内独立粗体/大字号/标准标题行时在行级切分（解决 PLOS 多标题合并进同一块的问题）
                def _append_body_text(body_str: str) -> None:
                    nonlocal current
                    cleaned_body = re.sub(r"([A-Za-z])-\s+([a-z])", r"\1\2", body_str).strip()
                    if not cleaned_body:
                        return
                    if page_num not in current["pages"]:
                        current["pages"].append(page_num)
                    if current["last_anchor_page"] != page_num:
                        current["chunks"].append(f"[P{page_num}] {cleaned_body}")
                        current["last_anchor_page"] = page_num
                    else:
                        current["chunks"].append(cleaned_body)
                    current["plain_chunks"].append(cleaned_body)

                # 先检查整块是否为 REVTeX 无标题尾部编号文献块
                blk_joined_raw = re.sub(r"([A-Za-z])-\n([a-z])", r"\1\2", blk["text"])
                if (
                    not in_references
                    and page_num >= max(2, int(total_pages * 0.55))
                    and _REF_ENTRY_START_RE.match(lines_meta[0]["text"])
                    and _REF_BIB_CUE_RE.search(blk_joined_raw)
                    and (re.search(r"\[2\]", blk_joined_raw) or len(_REF_BIB_CUE_RE.findall(blk_joined_raw)) >= 2)
                ):
                    in_references = True
                    in_back_matter = True
                    current = {
                        "key": "references",
                        "title": "References",
                        "depth": 1,
                        "pages": [page_num],
                        "chunks": [],
                        "plain_chunks": [],
                        "last_anchor_page": None,
                    }
                    sections.append(current)
                    _append_body_text(" ".join(le["text"] for le in lines_meta))
                    continue

                # 逐行扫描块内所有行（兼容单行块、多标题连块、标题+正文合并块与编号换行标题）
                buf_lines: List[str] = []
                i = 0
                n_lns = len(lines_meta)
                while i < n_lns:
                    cur_le = lines_meta[i]
                    cur_txt = cur_le["text"]
                    next_le = lines_meta[i + 1] if i + 1 < n_lns else None
                    matched_tuple: Optional[tuple[str, str, int]] = None
                    runin_remainder = ""
                    consumed = 1

                    # 0) 仅在文档后半段遇到独立 Author Contributions / Acknowledgments 标题行时进入 back_matter
                    if (
                        page_num >= max(2, int(total_pages * 0.45))
                        and _BACK_MATTER_HEADING_RE.match(cur_txt)
                        and len(cur_txt) <= 60
                        and (cur_le["bold"] or cur_le["size"] >= body_size + 0.8 or n_lns == 1)
                    ):
                        in_back_matter = True
                        buf_lines.append(cur_txt)
                        i += 1
                        continue

                    if not in_references:
                        # 1) 兼容编号换行标题（如 "1\nIntroduction"）
                        if _PURE_SEC_NUM_RE.match(cur_txt) and next_le is not None:
                            candidate = f"{cur_txt} {next_le['text']}"
                            m_num = _match_layout_heading(
                                candidate,
                                size=next_le["size"],
                                bold=next_le["bold"],
                                body_size=body_size,
                                allow_generic_numbered=True,
                            )
                            if m_num:
                                matched_tuple = m_num
                                consumed = 2

                        # 2) 单行版式融合标题识别
                        if not matched_tuple:
                            # 若紧跟的下一行与当前行字号相同且同样非粗体（普通多行正文/专利编号条款），限制泛型编号误切
                            next_same_normal = (
                                next_le is not None
                                and not cur_le["bold"]
                                and abs(cur_le["size"] - next_le["size"]) <= 0.4
                                and cur_le["size"] < body_size + 0.8
                            )
                            # 若当前行位于正文段落中间（前一行存在且字号字重一致），则仅在显著版式突显时才切分
                            prev_same_style = (
                                i > 0
                                and lines_meta[i - 1]["bold"] == cur_le["bold"]
                                and abs(lines_meta[i - 1]["size"] - cur_le["size"]) <= 0.4
                                and not (cur_le["bold"] and len(cur_txt.split()) <= 10)
                            )
                            if not prev_same_style:
                                # 块内单行、或位于块首、或版式（粗体/大字号）与相邻正文不同，允许检测标题
                                is_style_distinct = (
                                    n_lns == 1
                                    or cur_le["bold"]
                                    or cur_le["size"] >= body_size + 0.9
                                    or i == 0
                                )
                                if is_style_distinct:
                                    # 若在块首发现两行同大字号/粗体换行长标题（例如 PLOS 长描述小节折成 2 行），合并后校验
                                    if (
                                        next_le is not None
                                        and (cur_le["size"] >= body_size + 1.0 or cur_le["bold"])
                                        and next_le["bold"] == cur_le["bold"]
                                        and abs(next_le["size"] - cur_le["size"]) <= 0.4
                                        and not _match_academic_section(cur_txt)
                                        and not _match_academic_section(next_le["text"])
                                        and not cur_txt.endswith((".", "?", "!"))
                                        and (i + 2 == n_lns or lines_meta[i + 2]["bold"] != cur_le["bold"] or abs(lines_meta[i + 2]["size"] - cur_le["size"]) > 0.4)
                                        and len(f"{cur_txt} {next_le['text']}") <= 115
                                    ):
                                        merged_2 = f"{cur_txt} {next_le['text']}"
                                        m_merged = _match_layout_heading(
                                            merged_2,
                                            size=cur_le["size"],
                                            bold=cur_le["bold"],
                                            body_size=body_size,
                                            allow_generic_numbered=(not next_same_normal),
                                        )
                                        if m_merged:
                                            matched_tuple = m_merged
                                            consumed = 2
                                    if not matched_tuple:
                                        matched_tuple = _match_layout_heading(
                                            cur_txt,
                                            size=cur_le["size"],
                                            bold=cur_le["bold"],
                                            body_size=body_size,
                                            allow_generic_numbered=(not next_same_normal),
                                        )

                        # 3) 同行 run-in 标题（仅在块首行检查，防止正文句子中误触）
                        if not matched_tuple and i == 0 and not in_back_matter:
                            runin = _RUNIN_SECTION_RE.match(cur_txt)
                            if runin:
                                m_run = _match_academic_section(runin.group(1))
                                if m_run:
                                    matched_tuple = (m_run[0], m_run[1], 1)
                                    runin_remainder = runin.group(2).strip()
                    else:
                        # 已在 references 中：仅允许 appendix / supporting_info 恢复正文
                        cand_ref_exit = _match_academic_section(cur_txt)
                        if cand_ref_exit and cand_ref_exit[0] in ("appendix", "supporting_info"):
                            matched_tuple = (cand_ref_exit[0], cand_ref_exit[1], 1)

                    # 4) 过滤误检：首页论文大标题、结构化摘要子标题、文末 Author Contributions 角色词、重复运行标题
                    if matched_tuple:
                        cand_key, cand_title, cand_depth = matched_tuple
                        norm_cand = re.sub(r"\s+", " ", cand_title).strip().lower().rstrip(":")
                        # 首页 abstract/introduction 之前的超大号主标题（论文标题本身）归入 title_meta，不当正文节
                        if (
                            page_num == 1
                            and current["key"] == "title_meta"
                            and not seen_introduction
                            and cand_key == "section"
                            and not re.match(r"^(?:\d+|[IVX]+)[\.\s]", cand_title)
                        ):
                            matched_tuple = None
                        # 抑制第一/二页 introduction 之前的结构化摘要内部子标题（Background/Methods/Results/Conclusions）误拆
                        elif (
                            page_num <= 2
                            and not seen_introduction
                            and cand_key not in ("abstract", "introduction", "references")
                            and (norm_cand in _STRUCTURED_ABSTRACT_SUBHEADINGS or "/" in norm_cand and any(p.strip() in _STRUCTURED_ABSTRACT_SUBHEADINGS for p in norm_cand.split("/")))
                        ):
                            matched_tuple = None
                        # 文末 Author Contributions 内部抑制非核心/角色词误检，但放行核心大节（如 PLOS 后置的 Materials and Methods / Supporting Information / Appendix / References）
                        elif in_back_matter and cand_key not in ("introduction", "method", "supporting_info", "appendix", "references"):
                            matched_tuple = None
                        # 抑制正文中重复出现的同名标题（对非标准节出现过 1 次即抑制重复，对标准节 >= 2 次抑制）
                        elif cand_key == "section" and seen_body_titles[norm_cand] >= 1:
                            matched_tuple = None
                        elif cand_key not in ("abstract", "references") and seen_body_titles[norm_cand] >= 2:
                            matched_tuple = None

                    if matched_tuple:
                        if buf_lines:
                            _append_body_text(" ".join(buf_lines))
                            buf_lines = []
                        sec_key, sec_title, sec_depth = matched_tuple
                        if sec_key == "references":
                            in_references = True
                            in_back_matter = True
                        elif sec_key in ("appendix", "supporting_info", "method", "experiments", "discussion", "conclusion"):
                            in_references = False
                            in_back_matter = False
                        elif sec_key == "introduction":
                            seen_introduction = True
                            in_references = False
                            in_back_matter = False

                        seen_body_titles[re.sub(r"\s+", " ", sec_title).strip().lower()] += 1
                        current = {
                            "key": sec_key,
                            "title": sec_title,
                            "depth": sec_depth,
                            "pages": [page_num],
                            "chunks": [],
                            "plain_chunks": [],
                            "last_anchor_page": None,
                        }
                        sections.append(current)
                        if runin_remainder:
                            buf_lines.append(runin_remainder)
                        i += consumed
                    else:
                        buf_lines.append(cur_txt)
                        i += 1

                if buf_lines:
                    _append_body_text(" ".join(buf_lines))
    finally:
        doc.close()

    references_chars = 0
    references_count = 0
    final_sections: List[Dict[str, Any]] = []
    wanted = {s.strip().lower() for s in (target_sections or []) if s and s.strip()}

    for sec in sections:
        content = "\n\n".join(sec["chunks"]).strip()
        plain_content = "\n\n".join(sec["plain_chunks"]).strip()
        # 仅跳过空的默认 title_meta；保留真实识别出的父级空标题（例如 "2. Materials and Methods" 紧接 "2.1 ..."）
        if not content and sec["key"] == "title_meta":
            continue
        if sec["key"] == "references":
            references_chars += len(content)
            bracket_refs = re.findall(r"\[\d{1,3}\]", content)
            references_count = max(len(set(bracket_refs)), len(sec["chunks"]))
            if strip_references and not wanted:
                continue

        if wanted and sec["key"].lower() not in wanted and not any(w in sec["title"].lower() for w in wanted):
            continue

        final_sections.append(
            {
                "key": sec["key"],
                "title": sec["title"],
                "depth": sec.get("depth", 1),
                "pages": sec["pages"],
                "content": content,
                "plain_content": plain_content,
                "char_count": len(content),
            }
        )

    structured_parts = []
    plain_parts = []
    for sec in final_sections:
        header = f"## {sec['title']} (P{sec['pages'][0]}-P{sec['pages'][-1]})"
        if sec["content"]:
            structured_parts.append(f"{header}\n{sec['content']}")
        else:
            structured_parts.append(header)
        if sec["key"] != "title_meta":
            plain_parts.append(f"{sec['title']}\n{sec['plain_content']}" if sec["plain_content"] else sec["title"])
        elif sec["plain_content"]:
            plain_parts.append(sec["plain_content"])

    structured_text = "\n\n".join(structured_parts)
    plain_text = "\n\n".join(plain_parts)
    cleaned_chars = len(structured_text)
    saved_chars = max(0, raw_chars - cleaned_chars)
    compression_ratio = round(saved_chars / raw_chars, 4) if raw_chars > 0 else 0.0

    est_raw_tokens = int(raw_chars / 3.8)
    est_cleaned_tokens = int(cleaned_chars / 3.8)

    return {
        "file_path": file_path,
        "page_count": total_pages,
        "is_two_column": two_col_pages > 0,
        "two_column_pages": two_col_pages,
        "sections": final_sections,
        "section_names": [s["title"] for s in final_sections],
        "references_count": references_count,
        "structured_text": structured_text,
        "plain_text": plain_text,
        "security": {
            "injection_detected": security_scan["injection_detected"],
            "risk_level": security_scan["risk_level"],
            "reasons": security_scan["reasons"],
            "stripped_spans_count": total_stripped_inj,
        },
        "stats": {
            "raw_chars": raw_chars,
            "cleaned_chars": cleaned_chars,
            "references_chars": references_chars,
            "header_footer_chars": header_footer_chars,
            "saved_chars": saved_chars,
            "compression_ratio": compression_ratio,
            "estimated_tokens_raw": est_raw_tokens,
            "estimated_tokens_cleaned": est_cleaned_tokens,
            "body_font_size": body_size,
            "repeated_margin_lines_removed": len(repeated_margin_lines),
        },
    }


class DocumentAgent(Agent):
    """文档智能体"""

    # 图片文件扩展名
    IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".tiff", ".tif", ".webp"}

    def __init__(self, llm: Optional[LLM] = None):
        super().__init__("document_agent", llm)
        self._ocr_model = None

    async def execute(self, task: Task) -> Dict[str, Any]:
        """执行文档处理任务"""
        file_path = task.input.get("file_path", "")
        file_type = task.input.get("file_type", "")
        action = task.input.get("action", "analyze")

        logger.info(f"[DocumentAgent] 收到任务 | 文件: {file_path} | 类型: {file_type} | 操作: {action}")

        if action == "analyze":
            return await self._analyze_document(file_path, file_type)
        elif action == "extract":
            return await self._extract_content(file_path, file_type)
        elif action == "summarize":
            return await self._summarize_document(file_path, file_type)
        elif action == "academic_parse":
            strip_refs = bool(task.input.get("strip_references", True))
            target_sections = task.input.get("sections")
            return await self.parse_academic_pdf(
                file_path,
                strip_references=strip_refs,
                target_sections=target_sections,
            )
        else:
            logger.error(f"[DocumentAgent] 不支持的操作: {action}")
            raise ValueError(f"不支持的操作: {action}")

    async def parse_academic_pdf(
        self,
        file_path: str,
        strip_references: bool = True,
        target_sections: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """异步非阻塞解析学术 PDF（双栏重排 + 章节切分 + 页码锚点 + Token 降噪统计）"""
        result = await asyncio.to_thread(
            parse_academic_pdf_sync,
            file_path,
            strip_references,
            target_sections,
        )
        # 若纯扫描件无文字层，自动回退至 OCR
        if not result.get("structured_text", "").strip():
            logger.info(f"[DocumentAgent] 学术 PDF 无文字层，回退至整页 OCR: {file_path}")
            ocr_text = await self._ocr_pdf(file_path)
            result["structured_text"] = ocr_text
            result["ocr_fallback"] = True
        return result

    def _is_image(self, file_path: str) -> bool:
        """判断文件是否为图片"""
        ext = os.path.splitext(file_path)[1].lower()
        return ext in self.IMAGE_EXTENSIONS

    def _get_ocr_model(self):
        """延迟加载并进程级单例缓存 OCR 模型（RapidOCR + PP-OCRv6 ONNX）"""
        global _SHARED_OCR_MODEL
        if self._ocr_model is not None:
            return self._ocr_model
        with _OCR_MODEL_LOCK:
            if _SHARED_OCR_MODEL is None:
                try:
                    from rapidocr_onnxruntime import RapidOCR
                    model_dir = os.path.join(os.path.dirname(__file__), "../models/PP-OCRv6")
                    det_path = os.path.join(model_dir, "det_model/det.onnx")
                    rec_path = os.path.join(model_dir, "rec.onnx")
                    keys_path = os.path.join(model_dir, "ppocr_keys_v1.txt")
                    logger.info("[DocumentAgent] 正在加载 RapidOCR + PP-OCRv6 模型（进程级缓存）")
                    _SHARED_OCR_MODEL = RapidOCR(
                        det_model_path=det_path,
                        rec_model_path=rec_path,
                        rec_keys_path=keys_path,
                    )
                    logger.info("[DocumentAgent] RapidOCR + PP-OCRv6 模型加载成功")
                except Exception as e:
                    logger.error(f"[DocumentAgent] OCR 模型加载失败: {e}")
                    raise RuntimeError(f"OCR 模型加载失败: {e}") from e
            self._ocr_model = _SHARED_OCR_MODEL
        return self._ocr_model

    async def _ocr_image(self, file_path: str) -> str:
        """使用 RapidOCR 在工作线程中识别图片中的文字（不阻塞事件循环）"""
        logger.info(f"[DocumentAgent] 开始 OCR 识别 | 文件: {file_path}")

        if not os.path.exists(file_path):
            logger.error(f"[DocumentAgent] 图片文件不存在: {file_path}")
            raise FileNotFoundError(f"图片文件不存在: {file_path}")

        file_size = os.path.getsize(file_path)
        logger.info(f"[DocumentAgent] 图片大小: {file_size / 1024:.1f} KB")

        ocr = await asyncio.to_thread(self._get_ocr_model)

        import time as _time
        t0 = _time.time()
        result, _elapse = await asyncio.to_thread(ocr, file_path)
        elapsed = _time.time() - t0

        # RapidOCR 返回 [(bbox, text, score), ...] 或 None
        texts = []
        if result:
            for item in result:
                try:
                    if isinstance(item, (list, tuple)) and len(item) >= 2:
                        text = item[1]
                        if text and str(text).strip():
                            texts.append(str(text).strip())
                except Exception as e:
                    logger.warning(f"[DocumentAgent] OCR 结果解析异常: {e}, item: {item}")
                    continue

        full_text = "\n".join(texts)
        logger.info(f"[DocumentAgent] OCR 识别完成 | 耗时: {elapsed:.2f}s | 识别到 {len(texts)} 条文本 | 总字符数: {len(full_text)}")
        return full_text

    async def _ocr_pdf(self, file_path: str) -> str:
        """将 PDF 逐页转图片后 OCR 识别（纯图片版 PDF）"""
        import time as _time
        import fitz  # PyMuPDF

        logger.info(f"[DocumentAgent] PDF 整页 OCR 模式 | 文件: {file_path}")
        t0 = _time.time()

        doc = fitz.open(file_path)
        total_pages = len(doc)
        logger.info(f"[DocumentAgent] PDF 共 {total_pages} 页，逐页转图片中...")

        all_texts = []
        with tempfile.TemporaryDirectory(prefix="pdf_ocr_") as tmpdir:
            for page_idx in range(total_pages):
                page = doc[page_idx]
                img_path = os.path.join(tmpdir, f"page_{page_idx}.png")
                await asyncio.to_thread(lambda p=page, out=img_path: p.get_pixmap(matrix=fitz.Matrix(2, 2)).save(out))

                page_text = await self._ocr_image(img_path)
                if page_text.strip():
                    all_texts.append(f"--- 第 {page_idx + 1} 页 ---\n{page_text}")
                    logger.info(f"[DocumentAgent] 第 {page_idx + 1}/{total_pages} 页 OCR 完成 | {len(page_text)} 字符")
                else:
                    logger.info(f"[DocumentAgent] 第 {page_idx + 1} 页无文字")

        doc.close()
        full_text = "\n\n".join(all_texts)
        elapsed = _time.time() - t0
        logger.info(f"[DocumentAgent] PDF 整页 OCR 完成 | 耗时: {elapsed:.2f}s | 共 {len(all_texts)} 页有文字 | 总字符数: {len(full_text)}")
        return full_text

    async def _read_pdf_mixed(self, file_path: str) -> str:
        """混合 PDF：提取文字层 + 提取嵌入图片 OCR，合并结果"""
        import time as _time
        import fitz

        logger.info(f"[DocumentAgent] PDF 混合模式（文字+图片）| 文件: {file_path}")
        t0 = _time.time()

        doc = fitz.open(file_path)
        total_pages = len(doc)
        all_parts = []

        with tempfile.TemporaryDirectory(prefix="pdf_mixed_") as tmpdir:
            for page_idx in range(total_pages):
                page = doc[page_idx]
                page_parts = []

                # 1. 提取文字层（自动适配双栏学术论文阅读顺序）
                ordered_text, is_two_col, _noise = await asyncio.to_thread(_extract_page_blocks_ordered, page)
                text = ordered_text.strip()
                if text:
                    page_parts.append(text)
                    logger.info(
                        f"[DocumentAgent] 第 {page_idx + 1} 页文字层: {len(text)} 字符"
                        + (" (双栏重排)" if is_two_col else "")
                    )

                # 2. 提取嵌入图片并 OCR
                images = page.get_images(full=True)
                if images:
                    logger.info(f"[DocumentAgent] 第 {page_idx + 1} 页发现 {len(images)} 张图片，正在 OCR...")
                    for img_idx, img_info in enumerate(images):
                        xref = img_info[0]
                        try:
                            base_image = await asyncio.to_thread(doc.extract_image, xref)
                            img_bytes = base_image["image"]
                            if len(img_bytes) < 5000:
                                continue
                            img_ext = base_image.get("ext", "png")
                            img_path = os.path.join(tmpdir, f"p{page_idx}_img{img_idx}.{img_ext}")
                            with open(img_path, "wb") as f:
                                f.write(img_bytes)

                            ocr_text = await self._ocr_image(img_path)
                            if ocr_text.strip():
                                page_parts.append(f"[图片 {img_idx + 1} OCR]:\n{ocr_text}")
                                logger.info(f"[DocumentAgent] 第 {page_idx + 1} 页图片 {img_idx + 1} OCR: {len(ocr_text)} 字符")
                        except Exception as e:
                            logger.warning(f"[DocumentAgent] 第 {page_idx + 1} 页图片 {img_idx + 1} 提取失败: {e}")

                # 3. 如果文字层为空且无图片 OCR 结果，整页转图片 OCR
                if not page_parts:
                    img_path = os.path.join(tmpdir, f"p{page_idx}_fallback.png")
                    await asyncio.to_thread(lambda p=page, out=img_path: p.get_pixmap(matrix=fitz.Matrix(2, 2)).save(out))
                    ocr_text = await self._ocr_image(img_path)
                    if ocr_text.strip():
                        page_parts.append(ocr_text)

                if page_parts:
                    all_parts.append(f"--- 第 {page_idx + 1} 页 ---\n" + "\n\n".join(page_parts))

        doc.close()
        full_text = "\n\n".join(all_parts)
        elapsed = _time.time() - t0
        logger.info(f"[DocumentAgent] PDF 混合模式完成 | 耗时: {elapsed:.2f}s | 总字符数: {len(full_text)}")
        return full_text

    async def _read_word_mixed(self, file_path: str) -> str:
        """混合 Word：提取段落/表格 + 提取嵌入图片 OCR，合并结果"""
        import time as _time
        from docx import Document
        from docx.opc.constants import RELATIONSHIP_TYPE as RT

        logger.info(f"[DocumentAgent] Word 混合模式（文字+图片）| 文件: {file_path}")
        t0 = _time.time()

        doc = await asyncio.to_thread(Document, file_path)
        text_parts = []

        # 1. 提取段落（安全解析 Heading 级别，避免 Heading Char 等崩溃）
        for para in doc.paragraphs:
            if para.text.strip():
                style_name = getattr(para.style, "name", "") or ""
                if style_name.startswith("Heading"):
                    m = re.search(r"\d+", style_name)
                    level = max(1, min(int(m.group(0)) if m else 1, 6))
                    text_parts.append(f"{'#' * level} {para.text}")
                else:
                    text_parts.append(para.text)

        # 2. 提取表格
        for i, table in enumerate(doc.tables):
            text_parts.append(f"\n--- 表格 {i + 1} ---")
            for row in table.rows:
                row_text = " | ".join([cell.text for cell in row.cells])
                text_parts.append(row_text)

        text_content = "\n".join(text_parts)
        logger.info(f"[DocumentAgent] Word 文字提取: {len(text_content)} 字符")

        # 3. 提取嵌入图片并 OCR（隔离临时目录防并发碰撞）
        image_parts = []
        img_idx = 0
        with tempfile.TemporaryDirectory(prefix="word_ocr_") as tmpdir:
            for rel in doc.part.rels.values():
                if "image" in rel.reltype:
                    img_idx += 1
                    try:
                        img_data = rel.target_part.blob
                        if len(img_data) < 5000:
                            continue
                        img_ext = rel.target_part.content_type.split("/")[-1]
                        if img_ext == "jpeg":
                            img_ext = "jpg"
                        img_path = os.path.join(tmpdir, f"word_img_{img_idx}.{img_ext}")
                        with open(img_path, "wb") as f:
                            f.write(img_data)

                        ocr_text = await self._ocr_image(img_path)
                        if ocr_text.strip():
                            image_parts.append(f"[图片 {img_idx} OCR]:\n{ocr_text}")
                            logger.info(f"[DocumentAgent] Word 图片 {img_idx} OCR: {len(ocr_text)} 字符")
                    except Exception as e:
                        logger.warning(f"[DocumentAgent] Word 图片 {img_idx} 提取失败: {e}")

        if image_parts:
            logger.info(f"[DocumentAgent] Word 共提取 {len(image_parts)} 张图片的 OCR 结果")

        # 4. 合并文字 + 图片 OCR
        parts = []
        if text_content.strip():
            parts.append(text_content)
        if image_parts:
            parts.append("\n\n--- 文档内图片识别 ---\n" + "\n\n".join(image_parts))

        full_text = "\n\n".join(parts)
        elapsed = _time.time() - t0
        logger.info(f"[DocumentAgent] Word 混合模式完成 | 耗时: {elapsed:.2f}s | 总字符数: {len(full_text)}")
        return full_text

    async def _read_document(self, file_path: str, file_type: str) -> str:
        """读取文档内容，自动判断是否需要 OCR"""
        if not os.path.exists(file_path):
            logger.error(f"[DocumentAgent] 文件不存在: {file_path}")
            raise FileNotFoundError(f"文件不存在: {file_path}")

        file_size = os.path.getsize(file_path)
        file_ext = os.path.splitext(file_path)[1].lower()
        logger.info(f"[DocumentAgent] 读取文档 | 文件: {os.path.basename(file_path)} | 扩展名: {file_ext} | 大小: {file_size / 1024:.1f} KB")

        # 图片文件 → 直接 OCR
        if self._is_image(file_path):
            logger.info(f"[DocumentAgent] 检测到图片文件，使用 OCR 识别 | 文件: {file_path}")
            content = await self._ocr_image(file_path)
            logger.info(f"[DocumentAgent] OCR 读取完成 | 内容长度: {len(content)} 字符")
            return content

        # PDF → 混合模式（文字层 + 嵌入图片 OCR）
        if file_ext == ".pdf":
            content = await self._read_pdf_mixed(file_path)
            logger.info(f"[DocumentAgent] PDF 混合读取完成 | 内容长度: {len(content)} 字符")
            return content

        # Word → 混合模式（段落 + 嵌入图片 OCR）
        if file_ext in (".docx", ".doc"):
            content = await self._read_word_mixed(file_path)
            logger.info(f"[DocumentAgent] Word 混合读取完成 | 内容长度: {len(content)} 字符")
            return content

        # 其他文件 → FileService 读取
        logger.info(f"[DocumentAgent] 使用 FileService 读取文档 | 类型: {file_type}")
        from services.file_service import FileService
        file_svc = FileService()
        content = await file_svc.read_file(file_path)
        logger.info(f"[DocumentAgent] 文档读取完成 | 内容长度: {len(content)} 字符")
        return content

    async def _analyze_document(self, file_path: str, file_type: str) -> Dict[str, Any]:
        """分析文档"""
        logger.info(f"[DocumentAgent] 开始分析文档 | 文件: {file_path}")
        content = await self._read_document(file_path, file_type)

        prompt = f"""请分析以下文档内容，提取关键信息：

{content}

请提供：
1. 文档主题
2. 主要观点
3. 关键数据/事实
4. 文档结构"""

        analysis = await self.think(prompt)
        logger.info(f"[DocumentAgent] 文档分析完成 | 分析结果长度: {len(analysis)} 字符")

        return {
            "file_path": file_path,
            "file_type": file_type,
            "content_length": len(content),
            "analysis": analysis
        }

    async def _extract_content(self, file_path: str, file_type: str) -> Dict[str, Any]:
        """提取文档内容"""
        logger.info(f"[DocumentAgent] 开始提取内容 | 文件: {file_path}")
        content = await self._read_document(file_path, file_type)
        logger.info(f"[DocumentAgent] 内容提取完成 | 长度: {len(content)} 字符")

        return {
            "file_path": file_path,
            "file_type": file_type,
            "content": content
        }

    async def _summarize_document(self, file_path: str, file_type: str) -> Dict[str, Any]:
        """总结文档"""
        logger.info(f"[DocumentAgent] 开始总结文档 | 文件: {file_path}")
        content = await self._read_document(file_path, file_type)

        prompt = f"""请为以下文档生成一个简洁的摘要：

{content}

摘要应该包含主要观点和结论。"""

        summary = await self.think(prompt)
        logger.info(f"[DocumentAgent] 文档总结完成 | 摘要长度: {len(summary)} 字符")

        return {
            "file_path": file_path,
            "file_type": file_type,
            "summary": summary
        }
