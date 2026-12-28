"""
核心引擎单元测试：LLM 容错、ContextManager 安全压缩、SSE 回放与心跳、ask_user 闭环、任务恢复与 PDF 导出。
"""

import asyncio
import json
import os
from types import SimpleNamespace
import pytest

from core.llm import LLM, LLMMessage, _Provider
from core.context_manager import ContextManager
from core.agent_loop import AgentLoopEngine, LoopEvent, _TaskStreamChannel
from core.tool_registry import registry
from tools.ask_user import AskUserTool, set_user_answer
from services.report_service import ReportService
from api.router import _extract_pptx_path


@pytest.mark.asyncio
async def test_llm_handles_null_usage_and_fixes_truncated_json():
    class FakeCompletions:
        async def create(self, **kwargs):
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="hello", tool_calls=None), finish_reason="stop")],
                model="mock-model",
                usage=None,
            )

    llm = LLM()
    llm.providers = [_Provider("mock", SimpleNamespace(chat=SimpleNamespace(completions=FakeCompletions())), "mock-model", "mock-model", "mock-model")]
    resp = await llm.chat([LLMMessage(role="user", content="ping")])
    assert resp.content == "hello"
    assert resp.usage["total_tokens"] == 0

    fixed = llm._try_fix_truncated_json('{"query": "AI research')
    assert json.loads(fixed) == {"query": "AI research"}


@pytest.mark.asyncio
async def test_context_manager_preserves_goal_and_tool_pairs():
    cm = ContextManager(max_turns=10, summary_threshold=10, max_tokens=50000)
    cm.init("SYS_PROMPT", "KEEP_THIS_GOAL")
    assert cm.get_token_count() > 0

    for i in range(5):
        cm.add_assistant_message(
            f"step {i}",
            [{"id": f"tc_{i}", "type": "function", "function": {"name": "web_search", "arguments": "{}"}}],
        )
        cm.add_tool_result(f"tc_{i}", "content " * 80)

    class FakeLLM:
        async def chat(self, messages):
            return SimpleNamespace(content="summary of earlier turns")

    await cm.compress_if_needed(FakeLLM())
    msgs = cm.get_messages()
    assert msgs[0].role == "system"
    assert msgs[1].role == "user" and msgs[1].content == "KEEP_THIS_GOAL"
    assert not any(m.role == "system" for m in msgs[1:])
    for idx, m in enumerate(msgs):
        if m.role == "tool":
            assert msgs[idx - 1].role in ("assistant", "tool")

    trace = cm.to_trace()
    assert "steps" in trace and len(trace["steps"]) > 0


@pytest.mark.asyncio
async def test_stream_channel_replay_and_heartbeat():
    engine = AgentLoopEngine()
    ch = _TaskStreamChannel()
    engine._task_channels["fast_task"] = ch
    ch.publish(("step", LoopEvent(loop=1, type="think_chunk", content="chunk1")))
    ch.publish(("done", None))

    events = [ev async for ev in engine.stream_events("fast_task", heartbeat_interval=0.1)]
    assert len(events) == 1
    assert events[0].content == "chunk1"

    ch2 = _TaskStreamChannel()
    engine._task_channels["idle_task"] = ch2
    gen = engine.stream_events("idle_task", heartbeat_interval=0.05)
    heartbeat = await gen.__anext__()
    assert heartbeat is None
    await gen.aclose()


@pytest.mark.asyncio
async def test_ask_user_matches_real_tool_call_id_and_emits_sse():
    emitted = []
    registry.set_task_context("task_u1", no_interactive=False, event_emitter=lambda ev: emitted.append(ev))
    registry.set_tool_call_id("call_exact_99")
    tool = AskUserTool()

    async def reply_soon():
        await asyncio.sleep(0.05)
        assert set_user_answer("task_u1", "call_exact_99", "保留图表") is True

    reply_task = asyncio.create_task(reply_soon())
    raw = await tool.execute("是否保留图表？")
    await reply_task
    registry.clear_task_context()

    assert json.loads(raw)["answer"] == "保留图表"
    assert len(emitted) == 1
    assert emitted[0].type == "ask_user"
    assert emitted[0].tool_call_id == "call_exact_99"


def test_extract_pptx_path_cross_platform():
    assert _extract_pptx_path(r"已保存至 H:\AI-Research-Workbench\data\ppt\demo deck.pptx 完成") == r"H:\AI-Research-Workbench\data\ppt\demo deck.pptx"
    assert _extract_pptx_path("输出文件 /app/data/ppt/slides.pptx") == "/app/data/ppt/slides.pptx"
    assert _extract_pptx_path('{"pptx_path": "./data/ppt/a.pptx"}') == "./data/ppt/a.pptx"


@pytest.mark.asyncio
async def test_pdf_export_handles_special_xml_chars(tmp_path):
    svc = ReportService(export_dir=str(tmp_path))
    pdf_path = await svc.export_report("# Title\n\n- x < y & **bold** and <b>raw", "pdf", "xml_safe")
    assert os.path.exists(pdf_path)
    assert os.path.getsize(pdf_path) > 0
