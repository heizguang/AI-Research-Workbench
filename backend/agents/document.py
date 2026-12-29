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

# 学术论文标准章节识别正则（兼容阿拉伯数字、罗马数字与无编号标题）
_ACADEMIC_SECTION_PATTERNS: List[tuple[str, re.Pattern]] = [
    ("abstract", re.compile(r"^(?:abstract|摘\s*要)\b", re.IGNORECASE)),
    ("introduction", re.compile(r"^(?:(?:\d+|I)[\.\s]+)?(?:introduction|引\s*言|绪\s*论)\b", re.IGNORECASE)),
    ("related_work", re.compile(r"^(?:(?:\d+|II|III)[\.\s]+)?(?:related\s+works?|background|literature\s+review|preliminaries|相关工作)\b", re.IGNORECASE)),
    ("method", re.compile(r"^(?:(?:\d+|II|III|IV)[\.\s]+)?(?:method(?:ology|s)?|approach|framework|model|architecture|proposed\s+\w+|system\s+design|方法|模型架构)\b", re.IGNORECASE)),
    ("experiments", re.compile(r"^(?:(?:\d+|III|IV|V|VI)[\.\s]+)?(?:experiments?|experimental\s+(?:setup|results?)|evaluation|results?(?:\s+and\s+analysis)?|ablation|实验|评估)\b", re.IGNORECASE)),
    ("discussion", re.compile(r"^(?:(?:\d+|IV|V|VI|VII)[\.\s]+)?(?:discussion|analysis|case\s+study|讨论|分析)\b", re.IGNORECASE)),
    ("limitations", re.compile(r"^(?:(?:\d+|V|VI|VII|VIII)[\.\s]+)?(?:limitations?(?:\s+and\s+future\s+work)?|broader\s+impact|ethics|局限性)\b", re.IGNORECASE)),
    ("conclusion", re.compile(r"^(?:(?:\d+|IV|V|VI|VII|VIII|IX|X|XI|XII)[\.\s]+)?(?:conclusions?(?:\s+and\s+future\s+work)?|concluding\s+remarks|discussion\s+and\s+conclusions?|summary(?:\s+and\s+conclusions?)?|总结|结论)\b", re.IGNORECASE)),
    ("references", re.compile(r"^(?:(?:\d+[\.\s]+)?(?:references|bibliography|参考文献))$", re.IGNORECASE)),
    ("appendix", re.compile(r"^(?:appendix(?:\s+[A-Z0-9]+)?|supplementary\s+material|附录)\b", re.IGNORECASE)),
]

_RUNNING_NOISE_RE = re.compile(
    r"^(?:\d{1,4}|arXiv:\d{4}\.\d{4,5}(?:v\d+)?.*|preprint\.?\s*under\s+review\.?|published\s+as\s+a\s+conference\s+paper.*)$",
    re.IGNORECASE,
)


def _extract_page_blocks_ordered(page) -> tuple[str, bool, int]:
    """
    基于 PyMuPDF blocks 几何坐标重建阅读顺序（支持单栏与双栏学术论文），
    并过滤顶部/底部页眉页脚噪音。
    返回: (ordered_text, is_two_column, noise_chars)
    """
    rect = page.rect
    page_w = float(rect.width) or 612.0
    page_h = float(rect.height) or 792.0
    mid_x = page_w / 2.0
    col_margin = page_w * 0.04

    raw_blocks = page.get_text("blocks") or []
    text_blocks = []
    noise_chars = 0

    for blk in raw_blocks:
        if len(blk) < 7 or blk[6] != 0:
            continue
        x0, y0, x1, y1, raw_text = float(blk[0]), float(blk[1]), float(blk[2]), float(blk[3]), str(blk[4] or "")
        cleaned = re.sub(r"[ \t]+\n", "\n", raw_text).strip()
        if not cleaned:
            continue

        # 过滤页眉/页脚边缘纯页码、arXiv 边栏或会议运行眉标
        in_margin_band = y1 <= page_h * 0.065 or y0 >= page_h * 0.935 or x1 <= page_w * 0.06
        if in_margin_band and len(cleaned) <= 120:
            single_line = re.sub(r"\s+", " ", cleaned)
            if _RUNNING_NOISE_RE.match(single_line) or len(single_line) <= 6:
                noise_chars += len(cleaned)
                continue

        text_blocks.append((x0, y0, x1, y1, cleaned))

    if not text_blocks:
        return "", False, noise_chars

    # 判断是否为双栏排版：左右各自存在一定数量的半宽文本块
    left_narrow = [b for b in text_blocks if (b[2] - b[0]) < page_w * 0.52 and b[2] <= mid_x + col_margin]
    right_narrow = [b for b in text_blocks if (b[2] - b[0]) < page_w * 0.52 and b[0] >= mid_x - col_margin]
    is_two_column = len(left_narrow) >= 2 and len(right_narrow) >= 2

    if not is_two_column:
        text_blocks.sort(key=lambda b: (round(b[1], 1), round(b[0], 1)))
        return "\n\n".join(b[4] for b in text_blocks), False, noise_chars

    # 双栏按通栏块（标题/摘要/宽表格）垂直分段，每段内部先左栏后右栏
    full_width = []
    column_blocks = []
    for b in text_blocks:
        width = b[2] - b[0]
        spans_center = b[0] < mid_x - col_margin and b[2] > mid_x + col_margin
        if width >= page_w * 0.58 or spans_center:
            full_width.append(b)
        else:
            column_blocks.append(b)

    full_width.sort(key=lambda b: (b[1], b[0]))
    ordered_texts: List[str] = []

    def _flush_band(band_blocks: List[tuple]) -> None:
        left = [b for b in band_blocks if (b[0] + b[2]) / 2.0 < mid_x]
        right = [b for b in band_blocks if (b[0] + b[2]) / 2.0 >= mid_x]
        left.sort(key=lambda b: (b[1], b[0]))
        right.sort(key=lambda b: (b[1], b[0]))
        for b in left:
            ordered_texts.append(b[4])
        for b in right:
            ordered_texts.append(b[4])

    prev_y = -1.0
    for fw in full_width:
        band = [b for b in column_blocks if prev_y <= b[1] < fw[1]]
        if band:
            _flush_band(band)
        ordered_texts.append(fw[4])
        prev_y = fw[1]

    tail_band = [b for b in column_blocks if b[1] >= prev_y]
    if tail_band:
        _flush_band(tail_band)

    return "\n\n".join(ordered_texts), True, noise_chars


def _match_academic_section(line: str) -> Optional[tuple[str, str]]:
    """判断单行是否为学术论文章节标题，返回 (canonical_key, display_title)"""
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
    # 兜底识别形如 "3.2 Training Details" 的短章节标题
    if re.match(r"^(?:\d+(?:\.\d+){0,2}|[IVX]+)\.?\s+[A-Z][A-Za-z0-9\-\s:&/]{2,60}$", stripped):
        return "section", stripped
    return None


_RUNIN_SECTION_RE = re.compile(
    r"^(Abstract|ABSTRACT|Introduction|Method(?:ology)?|Experiments?|Discussion|Limitations?|Conclusion(?:s)?)\s*(?:[\.\:：—–]|--)\s*(.+)$"
)
_PURE_SEC_NUM_RE = re.compile(r"^(?:\d+(?:\.\d+){0,2}|[IVX]+)\.?$")


def parse_academic_pdf_sync(
    file_path: str,
    strip_references: bool = True,
    target_sections: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    同步执行学术论文 PDF 结构化解析：
    - 双栏坐标重排（恢复正确阅读顺序）
    - 自动章节切分（Abstract / Introduction / Method / Experiments / Limitations / Conclusion / References）
    - 兼容 NeurIPS/ICLR 编号换行标题（"1\\nIntroduction"）与同行 run-in 标题（"Conclusion. ..."）
    - 注入 [P{page}] 页码锚点
    - 默认剥离 References 尾部噪音并输出 Token 降噪统计
    """
    try:
        import pymupdf as fitz  # PyMuPDF >= 1.24
    except ImportError:
        import fitz  # type: ignore

    if not os.path.exists(file_path):
        raise FileNotFoundError(f"PDF 文件不存在: {file_path}")

    doc = fitz.open(file_path)
    total_pages = len(doc)
    two_col_pages = 0
    raw_chars = 0
    header_footer_chars = 0

    sections: List[Dict[str, Any]] = [
        {"key": "title_meta", "title": "Title & Metadata", "pages": [1], "chunks": []}
    ]
    current = sections[0]
    in_references = False

    try:
        for page_idx in range(total_pages):
            page_num = page_idx + 1
            page = doc[page_idx]
            raw_text = page.get_text("text") or ""
            raw_chars += len(raw_text)

            ordered_text, is_two_col, noise_len = _extract_page_blocks_ordered(page)
            header_footer_chars += noise_len
            if is_two_col:
                two_col_pages += 1
            if not ordered_text.strip():
                continue

            # 修复英文连字符断词（如 "trans-\nformer" -> "transformer"）
            ordered_text = re.sub(r"([A-Za-z])-\n([a-z])", r"\1\2", ordered_text)

            for para in ordered_text.split("\n\n"):
                lines = [ln.strip() for ln in para.splitlines() if ln.strip()]
                if not lines:
                    continue

                first_line = lines[0]
                remainder_lines = lines[1:]

                # 兼容 NeurIPS/ICLR PDF 中编号与标题换行拆分（如 "1\nIntroduction"）
                if _PURE_SEC_NUM_RE.match(first_line) and len(lines) >= 2:
                    candidate = f"{first_line} {lines[1]}"
                    matched = _match_academic_section(candidate)
                    if matched:
                        remainder_lines = lines[2:]
                else:
                    matched = _match_academic_section(first_line)

                # 兼容同行 run-in 标题（如 "Conclusion. The associative ..."）
                runin_remainder = ""
                if not matched:
                    runin = _RUNIN_SECTION_RE.match(first_line)
                    if runin:
                        matched = _match_academic_section(runin.group(1))
                        if matched:
                            runin_remainder = runin.group(2).strip()

                if matched:
                    sec_key, sec_title = matched
                    if sec_key == "references":
                        in_references = True
                    elif sec_key == "appendix":
                        in_references = False
                    elif in_references and sec_key != "references":
                        in_references = False

                    current = {
                        "key": sec_key,
                        "title": sec_title,
                        "pages": [page_num],
                        "chunks": [],
                    }
                    sections.append(current)
                    tail_parts = ([runin_remainder] if runin_remainder else []) + remainder_lines
                    remainder = " ".join(tail_parts).strip()
                    if remainder:
                        current["chunks"].append(f"[P{page_num}] {remainder}")
                else:
                    if page_num not in current["pages"]:
                        current["pages"].append(page_num)
                    joined = " ".join(lines)
                    current["chunks"].append(f"[P{page_num}] {joined}")
    finally:
        doc.close()

    references_chars = 0
    references_count = 0
    final_sections: List[Dict[str, Any]] = []
    wanted = {s.strip().lower() for s in (target_sections or []) if s and s.strip()}

    for sec in sections:
        content = "\n\n".join(sec["chunks"]).strip()
        if not content:
            continue
        if sec["key"] == "references":
            references_chars += len(content)
            # 粗略统计参考文献条目数（[1] / [2] 或按行估算）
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
                "pages": sec["pages"],
                "content": content,
                "char_count": len(content),
            }
        )

    structured_parts = [f"## {sec['title']} (P{sec['pages'][0]}-P{sec['pages'][-1]})\n{sec['content']}" for sec in final_sections]
    structured_text = "\n\n".join(structured_parts)
    cleaned_chars = len(structured_text)
    saved_chars = max(0, raw_chars - cleaned_chars)
    compression_ratio = round(saved_chars / raw_chars, 4) if raw_chars > 0 else 0.0

    # 粗略按 1 token ≈ 3.8 chars 估算中英混排学术论文 Token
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
        "stats": {
            "raw_chars": raw_chars,
            "cleaned_chars": cleaned_chars,
            "references_chars": references_chars,
            "header_footer_chars": header_footer_chars,
            "saved_chars": saved_chars,
            "compression_ratio": compression_ratio,
            "estimated_tokens_raw": est_raw_tokens,
            "estimated_tokens_cleaned": est_cleaned_tokens,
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
