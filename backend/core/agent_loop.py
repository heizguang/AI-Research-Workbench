"""
Agent Loop 引擎 — 核心循环：思考 → 行动 → 观察
"""
import asyncio
import json
import logging
import os
import re
import time
import uuid
from typing import AsyncIterator, Dict, List, Optional

from core.llm import LLM, LLMMessage, LLMConfig, StreamChunk, get_llm
from core.tool_registry import ToolRegistry, registry
from core.context_manager import ContextManager
from utils.helpers import now_shanghai_iso, sanitize_output_references

logger = logging.getLogger(__name__)

# 环境变量配置
MAX_LOOPS = int(os.getenv("AGENT_LOOP_MAX_LOOPS", "20"))
MAX_TOKENS = int(os.getenv("AGENT_LOOP_MAX_TOKENS", "100000"))
SUMMARY_THRESHOLD = int(os.getenv("AGENT_LOOP_SUMMARY_THRESHOLD", "80000"))
CONTEXT_WINDOW = int(os.getenv("AGENT_LOOP_CONTEXT_WINDOW", "10"))
MAX_CONCURRENT = int(os.getenv("AGENT_LOOP_MAX_CONCURRENT", "5"))
MAX_TOOL_RETRIES = int(os.getenv("AGENT_LOOP_MAX_TOOL_RETRIES", "2"))
MAX_ASK_USER = int(os.getenv("AGENT_LOOP_MAX_ASK_USER", "3"))
MAX_LLM_RETRIES = int(os.getenv("AGENT_LOOP_MAX_LLM_RETRIES", "1"))


class LoopEvent:
    """循环事件 — 通过 SSE 推送到前端"""

    def __init__(
        self,
        loop: int = 0,
        type: str = "think",
        content: Optional[str] = None,
        tool: Optional[str] = None,
        tool_call_id: Optional[str] = None,
        tool_input: Optional[dict] = None,
        tool_output: Optional[str] = None,
        result: Optional[str] = None,
        status: Optional[str] = None,
        tokens: int = 0,
        timestamp: Optional[str] = None,
        duration: Optional[float] = None,
        stage: Optional[str] = None
    ):
        self.loop = loop
        self.type = type
        self.stage = stage
        self.content = content
        self.tool = tool
        self.tool_call_id = tool_call_id
        self.tool_input = tool_input
        self.tool_output = tool_output
        self.result = result
        self.status = status
        self.tokens = tokens
        self.timestamp = timestamp or now_shanghai_iso()
        self.duration = duration

    def to_dict(self) -> Dict:
        d = {"loop": self.loop, "type": self.type, "timestamp": self.timestamp}
        if self.stage is not None:
            d["stage"] = self.stage
        if self.content is not None:
            d["content"] = self.content
        if self.tool is not None:
            d["tool"] = self.tool
        if self.tool_call_id is not None:
            d["tool_call_id"] = self.tool_call_id
        if self.tool_input is not None:
            d["tool_input"] = self.tool_input
        if self.tool_output is not None:
            d["tool_output"] = self.tool_output
        if self.result is not None:
            d["result"] = self.result
        if self.status is not None:
            d["status"] = self.status
        if self.tokens:
            d["tokens"] = self.tokens
        if self.duration is not None:
            d["duration"] = round(self.duration, 1)
        return d


class _TaskStreamChannel:
    """非阻塞事件流通道：支持历史回放（防快结束竞态）、有界缓冲（防信号量死锁）与 TTL 清理"""

    MAX_EVENTS = 1000

    def __init__(self):
        self.events: List[tuple] = []
        self.done: bool = False
        self.finished_at: Optional[float] = None
        self._notify = asyncio.Event()

    def publish(self, item: tuple):
        if len(self.events) >= self.MAX_EVENTS:
            # 丢弃最早的非终止事件，防止无人消费时内存无限增长或阻塞生产者
            self.events.pop(0)
        self.events.append(item)
        if item[0] == "done":
            self.done = True
            self.finished_at = time.monotonic()
        self._notify.set()
        self._notify = asyncio.Event()

    async def wait_for_index(self, index: int, timeout: float = 15.0) -> bool:
        if index < len(self.events) or self.done:
            return True
        waiter = self._notify
        try:
            await asyncio.wait_for(waiter.wait(), timeout=timeout)
            return True
        except asyncio.TimeoutError:
            return False


class AgentLoopEngine:
    """Agent Loop 核心引擎"""

    CHANNEL_TTL_SECONDS = 120.0

    def __init__(self, llm: LLM = None, tool_registry: ToolRegistry = None):
        self.llm = llm or get_llm()
        self.tool_registry = tool_registry or registry
        self._interrupt_flags: Dict[str, asyncio.Event] = {}
        self._running_tasks: Dict[str, asyncio.Task] = {}
        self._task_semaphore = asyncio.Semaphore(MAX_CONCURRENT)  # 任务级并发控制
        self._task_channels: Dict[str, _TaskStreamChannel] = {}  # 非阻塞可回放事件通道
        self._task_configs: Dict[str, dict] = {}  # 任务配置（model, tool_group, user_id）

    def _cleanup_expired_channels(self):
        now = time.monotonic()
        expired = [
            tid for tid, ch in self._task_channels.items()
            if ch.done and ch.finished_at is not None and (now - ch.finished_at) > self.CHANNEL_TTL_SECONDS
        ]
        for tid in expired:
            self._task_channels.pop(tid, None)
            self._task_configs.pop(tid, None)
            self._running_tasks.pop(tid, None)

    def interrupt(self, task_id: str) -> bool:
        """中断任务：同时置位中断标志并取消正在运行的后台协程，确保服务端真正停止"""
        stopped = False
        if task_id in self._interrupt_flags:
            self._interrupt_flags[task_id].set()
            stopped = True
        running_task = self._running_tasks.get(task_id)
        if running_task and not running_task.done():
            running_task.cancel()
            stopped = True
        if stopped:
            logger.info(f"[AgentLoop] 任务 {task_id} 已触发中断并取消后台执行")
        return stopped

    async def run_in_background(
        self,
        goal: str,
        task_id: str = None,
        max_loops: int = None,
        model: str = "smart",
        tool_group: str = "full",
        context_strategy: str = "sliding_window",
        research_mode: Optional[str] = None,
        arxiv_ids: Optional[List[str]] = None,
        user_id: Optional[str] = None,
    ):
        """后台执行 Agent Loop，将事件发布到可回放通道供 SSE 消费"""
        self._cleanup_expired_channels()
        task_id = task_id or str(uuid.uuid4())[:8]
        channel = _TaskStreamChannel()
        self._task_channels[task_id] = channel
        self._task_configs[task_id] = {
            "model": model,
            "tool_group": tool_group,
            "research_mode": research_mode,
            "user_id": user_id,
        }

        async def _runner():
            try:
                async with self._task_semaphore:
                    async for event in self.run(
                        goal=goal, task_id=task_id, max_loops=max_loops,
                        model=model, tool_group=tool_group,
                        context_strategy=context_strategy,
                        research_mode=research_mode,
                        arxiv_ids=arxiv_ids,
                        user_id=user_id,
                    ):
                        channel.publish(("step", event))
            except asyncio.CancelledError:
                logger.info(f"[AgentLoop] 后台任务 {task_id} 已取消")
                channel.publish(("step", LoopEvent(loop=0, type="done", result="任务已被用户停止", status="interrupted")))
            except Exception as e:
                logger.error(f"[AgentLoop] 后台任务异常: {e}")
                channel.publish(("error", str(e)))
            finally:
                self._running_tasks.pop(task_id, None)
                channel.publish(("done", None))

        self._running_tasks[task_id] = asyncio.create_task(_runner())
        return task_id

    async def run_file_report_in_background(
        self,
        task_id: str,
        topic: str,
        file_path: Optional[str] = None,
        include_search: bool = False,
        format: str = "markdown",
        additional_requirements: str = "",
        file_paths: Optional[List[str]] = None,
        arxiv_ids: Optional[List[str]] = None,
        research_mode: Optional[str] = None,
        user_id: Optional[str] = None,
    ):
        """后台执行论文/文档确定性流水线，将事件发布到可回放通道供 SSE 消费"""
        self._cleanup_expired_channels()
        channel = _TaskStreamChannel()
        self._task_channels[task_id] = channel
        self._task_configs[task_id] = {
            "model": "file_report",
            "tool_group": "full",
            "research_mode": research_mode,
            "user_id": user_id,
        }

        async def _runner():
            try:
                async with self._task_semaphore:
                    async for event in self.run_file_report(
                        task_id=task_id, topic=topic, file_path=file_path,
                        include_search=include_search, format=format,
                        additional_requirements=additional_requirements,
                        file_paths=file_paths,
                        arxiv_ids=arxiv_ids,
                        research_mode=research_mode,
                        user_id=user_id,
                    ):
                        channel.publish(("step", event))
            except asyncio.CancelledError:
                logger.info(f"[FileReport] 后台任务 {task_id} 已取消")
                channel.publish(("step", LoopEvent(loop=0, type="done", result="任务已被用户停止", status="interrupted")))
            except Exception as e:
                logger.error(f"[FileReport] 后台任务异常: {e}")
                channel.publish(("error", str(e)))
            finally:
                self._running_tasks.pop(task_id, None)
                channel.publish(("done", None))

        self._running_tasks[task_id] = asyncio.create_task(_runner())
        return task_id

    async def run_file_report(
        self,
        task_id: str,
        topic: str,
        file_path: Optional[str] = None,
        include_search: bool = False,
        format: str = "markdown",
        additional_requirements: str = "",
        file_paths: Optional[List[str]] = None,
        arxiv_ids: Optional[List[str]] = None,
        research_mode: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> AsyncIterator[LoopEvent]:
        """论文/文档流水线：多文档/arXiv双栏结构化解析 → SearchAgent(可选) → ReportAgent → Citation Grounding"""
        start_time = time.time()
        self._interrupt_flags[task_id] = asyncio.Event()
        final_status = "completed"
        started_at = now_shanghai_iso()
        pipeline_steps: List[Dict] = []

        all_files: List[str] = []
        if file_path:
            all_files.append(file_path)
        for fp in file_paths or []:
            if fp and fp not in all_files:
                all_files.append(fp)
        all_arxiv_ids: List[str] = [aid.strip() for aid in (arxiv_ids or []) if aid and aid.strip()]

        total_sources = len(all_files) + len(all_arxiv_ids)
        effective_mode = (research_mode or "").strip().lower()
        if not effective_mode:
            if total_sources >= 2:
                effective_mode = "paper_compare"
            elif all_arxiv_ids or any(f.lower().endswith(".pdf") for f in all_files):
                effective_mode = "single_paper"

        logger.info(f"[FileReport] ========== 论文/文档流水线任务开始 ==========")
        logger.info(f"[FileReport] task_id={task_id} | mode={effective_mode or 'document'} | files={len(all_files)} | arxiv={len(all_arxiv_ids)}")

        yield LoopEvent(loop=0, type="start", stage="论文解析流水线", content="论文/文档解析任务已启动")

        try:
            if self._interrupt_flags[task_id].is_set():
                final_status = "interrupted"
                yield LoopEvent(loop=0, stage="论文解析流水线", type="done", result="任务已被用户中断", status="interrupted", duration=0.0)
                return

            from agents import DocumentAgent
            from services.paper_service import paper_service, normalize_arxiv_id, strip_arxiv_version
            doc_agent = DocumentAgent()
            source_blocks: List[str] = []
            resolved_arxiv_ids: List[str] = []

            # ── Step 1a: 拉取并双栏结构化解析 arXiv 论文 ──
            per_paper_budget = 16000 if total_sources >= 2 else 28000
            for raw_aid in all_arxiv_ids:
                if self._interrupt_flags[task_id].is_set():
                    final_status = "interrupted"
                    yield LoopEvent(loop=0, stage="拉取论文", type="done", result="任务已被用户中断", status="interrupted", duration=round(time.time() - start_time, 1))
                    return
                clean_id = strip_arxiv_version(normalize_arxiv_id(raw_aid))
                resolved_arxiv_ids.append(clean_id)
                yield LoopEvent(
                    loop=0, stage="拉取论文", type="tool_call", tool="fetch_arxiv_paper",
                    tool_input={"arxiv_id": clean_id},
                    content=f"正在拉取并结构化解析 arXiv:{clean_id}...",
                )
                pdf_path, meta = await paper_service.download_arxiv_pdf(clean_id)
                parsed = await doc_agent.parse_academic_pdf(str(pdf_path), strip_references=True)
                stats = parsed.get("stats") or {}
                text = (parsed.get("structured_text") or "")[:per_paper_budget]
                authors = ", ".join((meta.get("authors") or [])[:5])
                block = (
                    f"=== 论文 [arXiv:{clean_id}] {meta.get('title', clean_id)} ===\n"
                    f"作者: {authors or '未知'} | 日期: {meta.get('published', '未知')} | 链接: {meta.get('abs_url', '')}\n"
                    f"版式: {'双栏已重排' if parsed.get('is_two_column') else '单栏'} | 页数: {parsed.get('page_count', 0)} | 降噪率: {stats.get('compression_ratio', 0)*100:.1f}%\n\n"
                    f"{text}"
                )
                source_blocks.append(block)
                pipeline_steps.append({"role": "tool", "content": f"fetch_arxiv_paper({clean_id}): {len(text)} chars, comp={stats.get('compression_ratio', 0):.2%}"})
                yield LoopEvent(
                    loop=0, stage="拉取论文", type="tool_call", tool="fetch_arxiv_paper",
                    tool_output=f"arXiv:{clean_id} 解析完成（{parsed.get('page_count', 0)} 页，降噪 {stats.get('compression_ratio', 0)*100:.1f}%）",
                    content=f"arXiv:{clean_id} 解析完成",
                )

            # ── Step 1b: 解析本地上传文件（PDF 自动启用双栏学术解析）──
            for fp in all_files:
                if self._interrupt_flags[task_id].is_set():
                    final_status = "interrupted"
                    yield LoopEvent(loop=0, stage="解析文档", type="done", result="任务已被用户中断", status="interrupted", duration=round(time.time() - start_time, 1))
                    return
                fname = os.path.basename(fp)
                yield LoopEvent(
                    loop=0, stage="解析文档", type="tool_call", tool="read_file",
                    tool_input={"path": fp},
                    content=f"正在解析文档 {fname}...",
                )
                if fp.lower().endswith(".pdf"):
                    parsed = await doc_agent.parse_academic_pdf(fp, strip_references=True)
                    stats = parsed.get("stats") or {}
                    text = (parsed.get("structured_text") or "")[:per_paper_budget]
                    summary_msg = (
                        f"解析完成：{len(text)} 字符（{parsed.get('page_count', 0)} 页，"
                        f"{'双栏重排，' if parsed.get('is_two_column') else ''}降噪 {stats.get('compression_ratio', 0)*100:.1f}%）"
                    )
                else:
                    text = (await doc_agent._read_document(fp, ""))[:per_paper_budget]
                    summary_msg = f"读取完成，{len(text)} 字符"

                if text and text.strip():
                    source_blocks.append(f"=== 上传文档: {fname} ===\n\n{text}")
                pipeline_steps.append({"role": "tool", "content": f"read_file({fname}): {len(text)} chars"})
                yield LoopEvent(
                    loop=0, stage="解析文档", type="tool_call", tool="read_file",
                    tool_output=summary_msg,
                    content=f"{fname} 解析完成",
                )

            file_content = "\n\n---\n\n".join(source_blocks)
            if not file_content or not file_content.strip():
                final_status = "failed"
                yield LoopEvent(loop=0, stage="解析文档", type="error", content="论文/文档内容为空或无法解析")
                return

            if self._interrupt_flags[task_id].is_set():
                final_status = "interrupted"
                yield LoopEvent(loop=0, stage="解析文档", type="done", result="任务已被用户中断", status="interrupted", duration=round(time.time() - start_time, 1))
                return

            # ── Step 2: 搜索补充（可选）──
            search_context = ""
            if include_search:
                logger.info(f"[FileReport] Step 2: 搜索补充信息")
                yield LoopEvent(loop=0, stage="搜索补充", type="tool_call", tool="web_search",
                                content="正在提炼学术补充检索词...")

                doc_excerpt = file_content[:3000]
                search_query = topic
                try:
                    extracted = await self.llm.generate_text_fast(
                        prompt=(
                            f"以下是一份学术论文/文档的内容摘录：\n\n{doc_excerpt}\n\n"
                            f"请基于核心研究主题，生成 1 条最适合检索最新相关工作、开源代码或评测基准的检索词。"
                            f"只输出关键词本身，不要解释、不要标点或引号，长度不超过 40 字。"
                        ),
                        system_prompt="你是学术检索词提取助手，擅长从论文中提炼核心检索词。"
                    )
                    extracted = (extracted or "").strip().strip('"\'' + '“”‘’').splitlines()[0].strip()
                    if extracted:
                        search_query = extracted
                except Exception as e:
                    logger.warning(f"[FileReport] 检索词提取失败，回退到用户主题: {e}")

                yield LoopEvent(loop=0, stage="搜索补充", type="tool_call", tool="web_search",
                                tool_input={"query": search_query},
                                content=f"正在检索补充资料：{search_query}")

                from agents import SearchAgent, Task as AgentTask, TaskType
                search_agent = SearchAgent()
                search_result = await search_agent.execute(AgentTask(
                    id=str(uuid.uuid4())[:8],
                    type=TaskType.SEARCH,
                    input={"query": search_query, "max_results": 8}
                ))
                search_context = search_result.get("summary", "")
                yield LoopEvent(loop=0, stage="搜索补充", type="tool_call", tool="web_search",
                                tool_output=search_context,
                                content="补充检索完成")

            if self._interrupt_flags[task_id].is_set():
                final_status = "interrupted"
                yield LoopEvent(loop=0, stage="生成报告", type="done", result="任务已被用户中断", status="interrupted", duration=round(time.time() - start_time, 1))
                return

            # ── Step 3: 生成学术精读/对比/综述报告 ──
            yield LoopEvent(loop=0, stage="生成报告", type="tool_call", tool="generate_report",
                            content=f"正在按 {effective_mode or 'document'} 模式生成结构化报告...")

            combined_content = file_content
            if search_context:
                combined_content += f"\n\n---\n\n以下是外部补充检索资料：\n\n{search_context}"

            from agents import ReportAgent, Task as AgentTask, TaskType
            report_agent = ReportAgent()
            report_input = {
                "mode": "document",
                "research_mode": effective_mode or None,
                "arxiv_ids": resolved_arxiv_ids,
                "content": combined_content,
                "topic": topic,
                "format": format,
            }
            if additional_requirements:
                report_input["additional_requirements"] = additional_requirements

            result = await report_agent.execute(AgentTask(
                id=str(uuid.uuid4())[:8],
                type=TaskType.REPORT,
                input=report_input
            ))

            report_content = result.get("content", "")
            citation_report = result.get("citation_report")
            yield LoopEvent(loop=0, stage="生成报告", type="tool_call", tool="generate_report",
                            tool_output=report_content,
                            content="报告生成完成")

            # ── Step 4: 引用溯源核验（Citation Grounding）──
            if citation_report:
                rate_pct = f"{citation_report.get('grounding_rate', 0) * 100:.1f}%"
                yield LoopEvent(
                    loop=0,
                    stage="引用核验",
                    type="tool_call",
                    tool="verify_citations",
                    tool_output=(
                        f"引用溯源率: {rate_pct} | 已核验 {citation_report.get('verified_count', 0)} 篇"
                        f" | 页码锚点 {citation_report.get('page_anchors_count', 0)} 处"
                        f" | 疑似未核验 {citation_report.get('unverified_count', 0)} 处"
                    ),
                    content=f"引用溯源核验完成（{rate_pct}）",
                )

            duration = round(time.time() - start_time, 1)
            logger.info(f"[FileReport] ========== 任务完成 | 耗时: {duration}s ==========")
            yield LoopEvent(loop=0, stage="生成报告", type="done", result=report_content,
                            status="completed", duration=duration)

        except asyncio.CancelledError:
            final_status = "interrupted"
            logger.info(f"[FileReport] 任务 {task_id} 已被取消")
            raise
        except Exception as e:
            final_status = "failed"
            logger.error(f"[FileReport] 任务异常: {e}", exc_info=True)
            yield LoopEvent(type="error", content=f"论文/文档报告生成失败: {self.llm._classify_llm_error(e)}")
        finally:
            self._interrupt_flags.pop(task_id, None)
            self._save_trace(
                task_id,
                f"论文流水线({effective_mode or 'document'}): {topic}",
                {"started_at": started_at, "messages": pipeline_steps, "token_budget": {"used": 0}},
                final_status,
                user_id=user_id,
            )

    async def stream_events(self, task_id: str, heartbeat_interval: float = 15.0) -> AsyncIterator[Optional[LoopEvent]]:
        """从可回放通道消费事件（超时返回 None 供 SSE 层发送心跳保活）"""
        self._cleanup_expired_channels()
        channel = self._task_channels.get(task_id)
        if not channel:
            yield LoopEvent(type="error", content=f"任务不存在: {task_id}")
            return

        cursor = 0
        while True:
            while cursor < len(channel.events):
                msg_type, payload = channel.events[cursor]
                cursor += 1
                if msg_type == "step":
                    yield payload
                elif msg_type == "error":
                    yield LoopEvent(type="error", content=payload)
                    return
                elif msg_type == "done":
                    return

            if channel.done:
                return

            got_update = await channel.wait_for_index(cursor, timeout=heartbeat_interval)
            if not got_update:
                yield None  # 心跳信号

    async def run(
        self,
        goal: str,
        task_id: str = None,
        max_loops: int = None,
        model: str = "smart",
        tool_group: str = "full",
        context_strategy: str = "sliding_window",
        research_mode: Optional[str] = None,
        arxiv_ids: Optional[List[str]] = None,
        user_id: Optional[str] = None,
    ) -> AsyncIterator[LoopEvent]:
        """执行 Agent Loop（内部实现）"""
        task_id = task_id or str(uuid.uuid4())[:8]
        max_loops = max_loops or MAX_LOOPS

        # 选择模型
        if model == "fast":
            config = LLMConfig(
                model=self.llm.fast_model,
                temperature=0.7,
                max_tokens=2000
            )
        else:
            config = self.llm.config

        # 初始化上下文
        context = ContextManager(
            max_turns=CONTEXT_WINDOW,
            summary_threshold=SUMMARY_THRESHOLD,
            max_tokens=MAX_TOKENS
        )
        tools = self.tool_registry.get_group_tools(tool_group)
        system_prompt = context._build_system_prompt(tools, research_mode=research_mode)
        effective_goal = goal
        if arxiv_ids:
            clean_list = ", ".join(str(x).strip() for x in arxiv_ids if str(x).strip())
            if clean_list and clean_list not in effective_goal:
                effective_goal = f"{effective_goal}\n\n指定关联 arXiv 论文列表: {clean_list}"
        context.init(system_prompt, effective_goal)

        # 预加载：如果 goal 中包含上传文件路径（兼容 Windows 反斜杠与 Unix 正斜杠），自动读取文件内容并注入上下文
        file_path_match = re.search(r'((?:\.[\\/])?data[\\/]uploads[\\/][^\s,，。！？\n]+)', goal)
        if file_path_match:
            file_path = file_path_match.group(1)
            logger.info(f"[AgentLoop] 检测到文件路径，预加载: {file_path}")
            try:
                from tools.file_ops import ReadFileTool
                read_tool = ReadFileTool()
                file_content = await read_tool.execute(file_path)
                if file_content and not file_content.startswith("错误"):
                    # 将文件内容作为上下文注入，让 LLM 直接可用
                    file_msg = f"以下是已读取的文件内容（路径：{file_path}）：\n\n{file_content}"
                    context.messages.append(LLMMessage(role="user", content=file_msg))
                    logger.info(f"[AgentLoop] 文件预加载成功 | 内容长度: {len(file_content)} 字符")
                else:
                    logger.warning(f"[AgentLoop] 文件预加载失败: {file_content}")
            except Exception as e:
                logger.error(f"[AgentLoop] 文件预加载异常: {e}")

        # 中断信号
        self._interrupt_flags[task_id] = asyncio.Event()
        consecutive_failures = 0
        final_status = "completed"
        loop_start_time = time.time()

        # 任务开始日志
        tool_names = [t.name for t in tools]
        logger.info(f"[AgentLoop] ========== 任务开始 ==========")
        logger.info(f"[AgentLoop] task_id: {task_id}")
        logger.info(f"[AgentLoop] 目标: {goal}")
        logger.info(f"[AgentLoop] 配置: max_loops={max_loops}, model={model}, 工具分组={tool_group}")
        logger.info(f"[AgentLoop] 已注册工具: {', '.join(tool_names)} ({len(tools)}个)")
        logger.info(f"[AgentLoop] ==============================")

        try:
            for loop_num in range(1, max_loops + 1):
                # 检查中断
                if self._interrupt_flags[task_id].is_set():
                    logger.info(f"[AgentLoop] 用户中断 | Loop {loop_num}")
                    final_status = "interrupted"
                    yield LoopEvent(
                        loop=loop_num, type="done",
                        result="任务已被用户中断", status="interrupted",
                        duration=round(time.time() - loop_start_time, 1)
                    )
                    return

                loop_start = time.time()
                logger.info(f"[AgentLoop] ===== Loop {loop_num}/{max_loops} 开始 =====")
                logger.info(f"[AgentLoop] 上下文 token 数: {context.get_token_count()} / {MAX_TOKENS}")

                # --- Token 预算检查 ---
                if context.get_token_count() > MAX_TOKENS * 0.8:
                    await context.compress_if_needed(self.llm)
                if context.get_token_count() > MAX_TOKENS:
                    logger.warning(f"[AgentLoop] Token 耗尽，强制终止")
                    final_status = "token_exhausted"
                    yield LoopEvent(
                        loop=loop_num, type="done",
                        result="已达 Token 上限，返回已有结果", status="token_exhausted",
                        duration=round(time.time() - loop_start_time, 1)
                    )
                    return

                # --- LLM 调用（流式）---
                model_name = config.model
                messages = context.get_messages()

                # 最后一轮禁止调用工具，强制模型输出最终文本
                is_last_loop = (loop_num >= max_loops)
                if is_last_loop:
                    openai_tools = []
                    logger.info(f"[LLM] 最后一轮，禁用工具调用，强制输出最终回复")
                else:
                    openai_tools = self.tool_registry.get_group_openai_tools(tool_group)

                logger.info(f"[LLM] 调用模型: {model_name} | 消息数: {len(messages)} | 工具数: {len(openai_tools)}")

                full_content = ""
                tool_calls = []
                total_chunks = 0
                llm_ok = False
                last_llm_err: Optional[Exception] = None

                for attempt in range(MAX_LLM_RETRIES + 1):
                    full_content = ""
                    tool_calls = []
                    total_chunks = 0
                    try:
                        async for chunk in self.llm.chat_stream_with_tools(
                            messages, config, openai_tools, role=("fast" if model == "fast" else "smart")
                        ):
                            total_chunks += 1
                            if chunk.type == "content":
                                full_content += chunk.content
                                yield LoopEvent(
                                    loop=loop_num, type="think_chunk", content=chunk.content
                                )
                            elif chunk.type == "tool_calls":
                                tool_calls.append(chunk.tool_call)
                        llm_ok = True
                        break
                    except asyncio.CancelledError:
                        final_status = "interrupted"
                        raise
                    except Exception as e:
                        last_llm_err = e
                        logger.error(f"[AgentLoop] LLM 调用失败（尝试 {attempt+1}/{MAX_LLM_RETRIES+1}）: {e}")
                        if total_chunks > 0:
                            # 已向用户流出部分内容，重试会重复输出，直接失败
                            logger.error("[AgentLoop] 已流出部分内容，不再重试")
                            break
                        if attempt < MAX_LLM_RETRIES:
                            wait = 2 ** attempt
                            logger.info(f"[AgentLoop] {wait}s 后重试 LLM 调用...")
                            await asyncio.sleep(wait)

                if not llm_ok:
                    final_status = "llm_error"
                    friendly_msg = (
                        self.llm._classify_llm_error(last_llm_err)
                        if last_llm_err is not None
                        else "模型服务暂时不可用，请检查配置或稍后重试。"
                    )
                    yield LoopEvent(
                        loop=loop_num, type="done",
                        result=friendly_msg, content=friendly_msg, status="llm_error",
                        duration=round(time.time() - loop_start_time, 1)
                    )
                    return

                logger.info(f"[LLM] 流式输出完成 | chunks: {total_chunks} | 总字符: {len(full_content)}")
                if tool_calls:
                    for i, tc in enumerate(tool_calls):
                        logger.info(f"[LLM]   [{i+1}] {tc['function']['name']}({tc['function']['arguments']})")

                # 记录思考
                context.add_assistant_message(full_content, tool_calls if tool_calls else None)
                context.add_think_tokens(len(full_content) // 4 + 500)

                # --- 无工具调用 → 任务完成 ---
                if not tool_calls:
                    sanitized_final = sanitize_output_references(full_content)
                    logger.info(f"[AgentLoop] 任务完成 | 最终回复长度: {len(sanitized_final)}")
                    final_status = "completed"
                    yield LoopEvent(
                        loop=loop_num, type="done",
                        result=sanitized_final, status="completed",
                        duration=round(time.time() - loop_start_time, 1)
                    )
                    return

                # --- 并行工具调用 ---
                tool_call_names = [tc["function"]["name"] for tc in tool_calls]
                logger.info(f"[Tool] >>> 并行调用 {len(tool_calls)} 个工具: {', '.join(tool_call_names)}")

                # 通知前端：工具开始执行（立即发送，不等工具完成）
                for tc in tool_calls:
                    try:
                        tool_args = json.loads(tc["function"].get("arguments", "{}"))
                    except json.JSONDecodeError:
                        logger.warning(f"[AgentLoop] tool_call arguments JSON 解析失败，使用默认参数: {tc['function'].get('arguments', '')[:80]}")
                        tool_args = {}
                    yield LoopEvent(
                        loop=loop_num, type="tool_call",
                        tool=tc["function"]["name"], tool_call_id=tc["id"],
                        tool_input=tool_args, content=f"正在执行 {tc['function']['name']}..."
                    )

                # 设置当前协程隔离的 task_id 与事件发射器上下文（供 ask_user 实时推送 SSE）
                task_channel = self._task_channels.get(task_id)

                def _emit_tool_event(ev: LoopEvent):
                    if task_channel is not None:
                        task_channel.publish(("step", ev))

                self.tool_registry.set_task_context(
                    task_id,
                    event_emitter=_emit_tool_event if task_channel is not None else None,
                )

                async def _execute_with_retry(tc: Dict) -> Optional[Dict]:
                    """执行单个工具调用（含针对错误返回的重试逻辑，ContextVar 独立传递 tool_call_id）"""
                    self.tool_registry.set_tool_call_id(tc.get("id"))
                    tool_name = tc["function"]["name"]
                    try:
                        tool_args = json.loads(tc["function"].get("arguments", "{}"))
                    except json.JSONDecodeError:
                        logger.warning(f"[AgentLoop] {tool_name} arguments JSON 解析失败，使用默认参数")
                        tool_args = {}
                    tool = self.tool_registry.get_tool(tool_name)
                    timeout = tool.timeout if tool else 60

                    logger.info(f"[Tool] >>> 开始调用 {tool_name}")
                    logger.info(f"[Tool] 模型: {model_name} | 轮次: Loop {loop_num} | 参数: {json.dumps(tool_args, ensure_ascii=False)}")

                    tool_start = time.time()
                    last_result = ""
                    for attempt in range(MAX_TOOL_RETRIES + 1):
                        try:
                            result = await self.tool_registry.execute(tool_name, tool_args, timeout)
                            last_result = result
                            is_error_payload = isinstance(result, str) and result.startswith('{"error":')
                            if not is_error_payload:
                                logger.info(f"[Tool] {tool_name} 完成 | 耗时: {round(time.time() - tool_start, 2)}s | 结果长度: {len(result)}")
                                return {"tool_call_id": tc["id"], "name": tool_name, "result": result, "input": tool_args, "success": True}
                            logger.warning(f"[Tool] {tool_name} 返回错误结果（尝试 {attempt+1}/{MAX_TOOL_RETRIES+1}）: {result[:120]}")
                            if attempt < MAX_TOOL_RETRIES and tool_name != "ask_user":
                                wait = 1 * (2 ** attempt)
                                await asyncio.sleep(wait)
                            else:
                                return {"tool_call_id": tc["id"], "name": tool_name, "result": result, "input": tool_args, "success": False}
                        except Exception as e:
                            logger.error(f"[Tool] {tool_name} 执行失败 | 错误: {e}")
                            last_result = json.dumps({"error": str(e)})
                            if attempt < MAX_TOOL_RETRIES:
                                wait = 1 * (2 ** attempt)
                                logger.info(f"[Tool] 重试 {attempt+1}/{MAX_TOOL_RETRIES} 等待 {wait}s...")
                                await asyncio.sleep(wait)
                            else:
                                return {"tool_call_id": tc["id"], "name": tool_name, "result": last_result, "input": tool_args, "success": False}
                    return {"tool_call_id": tc["id"], "name": tool_name, "result": last_result, "input": tool_args, "success": False}

                results = await asyncio.gather(*[_execute_with_retry(tc) for tc in tool_calls])

                # 按轮次检查连续失败：本轮所有工具调用均失败才 +1，任一成功则重置
                turn_has_success = any(
                    r is not None
                    and r.get("success") is not False
                    and not r.get("result", "").startswith('{"error":')
                    for r in results
                )
                if turn_has_success:
                    consecutive_failures = 0
                else:
                    consecutive_failures += 1

                if consecutive_failures >= 3:
                    logger.error(f"[AgentLoop] 连续 {consecutive_failures} 次工具调用失败，终止")
                    final_status = "consecutive_failures"
                    yield LoopEvent(
                        loop=loop_num, type="done",
                        result="连续工具调用失败，任务终止", status="consecutive_failures",
                        duration=round(time.time() - loop_start_time, 1)
                    )
                    return

                # 回填工具结果
                for r in results:
                    if r is None:
                        continue
                    context.add_tool_result(r["tool_call_id"], r["result"])
                    yield LoopEvent(
                        loop=loop_num, type="tool_call",
                        tool=r["name"], tool_call_id=r["tool_call_id"],
                        tool_input=r.get("input"), tool_output=r["result"]
                    )
                    yield LoopEvent(
                        loop=loop_num, type="observe",
                        tool=r["name"],
                        content=f"工具 {r['name']} 返回了结果（{len(r['result'])} 字符）"
                    )

                loop_elapsed = round(time.time() - loop_start, 2)
                logger.info(f"[AgentLoop] ===== Loop {loop_num}/{max_loops} 结束 | 耗时: {loop_elapsed}s | 累计 token: {context.get_token_count()} =====")

            # 达到最大轮次
            logger.warning(f"[AgentLoop] 达到最大轮次 {max_loops}")
            final_status = "max_loops_reached"
            yield LoopEvent(
                loop=max_loops, type="done",
                result="已达最大轮次限制，以下是当前结果", status="max_loops_reached",
                duration=round(time.time() - loop_start_time, 1)
            )

        except asyncio.CancelledError:
            final_status = "interrupted"
            logger.info(f"[AgentLoop] 任务 {task_id} 已被取消")
            raise
        finally:
            total_elapsed = round(time.time() - loop_start_time, 2)
            trace = context.to_trace()
            logger.info(f"[AgentLoop] ========== 任务结束 ==========")
            logger.info(f"[AgentLoop] task_id: {task_id} | status: {final_status}")
            logger.info(f"[AgentLoop] 总耗时: {total_elapsed}s | 总 token: {context.get_token_count()}")
            logger.info(f"[AgentLoop] ================================")

            self._interrupt_flags.pop(task_id, None)
            self.tool_registry.clear_task_context()
            self._save_trace(task_id, goal, trace, final_status, user_id=user_id)

    def _save_trace(
        self,
        task_id: str,
        goal: str,
        trace: Dict,
        status: str = "completed",
        user_id: Optional[str] = None,
    ):
        """持久化执行轨迹（附带 user_id 归属与 Asia/Shanghai 时间戳）"""
        try:
            traces_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "traces")
            os.makedirs(traces_dir, exist_ok=True)

            trace_data = {
                "trace_id": task_id,
                "user_id": user_id,
                "goal": goal,
                "status": status,
                "total_tokens": trace.get("token_budget", {}).get("used", 0),
                "started_at": trace.get("started_at") or now_shanghai_iso(),
                "finished_at": now_shanghai_iso(),
                "steps": trace.get("messages", [])
            }

            trace_path = os.path.join(traces_dir, f"{task_id}.json")
            with open(trace_path, "w", encoding="utf-8") as f:
                json.dump(trace_data, f, ensure_ascii=False, indent=2)

            logger.info(f"[AgentLoop] Trace 已保存: {trace_path}")

            self._cleanup_old_traces(traces_dir)

        except Exception as e:
            logger.error(f"[AgentLoop] Trace 保存失败: {e}")

    def _cleanup_old_traces(self, traces_dir: str):
        """清理旧 Trace，保留最近 100 条"""
        try:
            files = sorted(
                [f for f in os.listdir(traces_dir) if f.endswith(".json")],
                key=lambda f: os.path.getmtime(os.path.join(traces_dir, f)),
                reverse=True
            )
            for old_file in files[100:]:
                os.remove(os.path.join(traces_dir, old_file))
                logger.info(f"[AgentLoop] 清理旧 Trace: {old_file}")
        except Exception as e:
            logger.warning(f"[AgentLoop] Trace 清理失败: {e}")


# 全局引擎实例
engine = AgentLoopEngine()