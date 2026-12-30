"""
工具注册系统 — 管理 Agent Loop 的所有可用工具
"""
import asyncio
from contextvars import ContextVar
import json
import logging
import time
from typing import Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

_current_task_id: ContextVar[Optional[str]] = ContextVar("tool_task_id", default=None)
_current_tool_call_id: ContextVar[Optional[str]] = ContextVar("tool_call_id", default=None)
_current_no_interactive: ContextVar[bool] = ContextVar("tool_no_interactive", default=False)
_current_event_emitter: ContextVar[Optional[Callable]] = ContextVar("tool_event_emitter", default=None)


class Tool:
    """工具定义"""

    def __init__(
        self,
        name: str,
        description: str,
        parameters: dict,  # JSON Schema
        execute: Callable,  # async function
        timeout: int = 60,
        enabled: bool = True,
        group: str = "full"
    ):
        self.name = name
        self.description = description
        self.parameters = parameters
        self.execute = execute
        self.timeout = timeout
        self.enabled = enabled
        self.group = group

    def to_openai_format(self) -> Dict:
        """转为 OpenAI tools 格式"""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters
            }
        }


# 工具分组映射 — 每个工具属于哪些分组
TOOL_GROUP_MAP = {
    "full": {
        "web_search", "read_file", "write_file", "run_code",
        "generate_report", "modify_report", "generate_ppt", "ask_user",
        "arxiv_search", "fetch_arxiv_paper", "verify_citations",
    },
    "search_only": {"web_search", "read_file", "arxiv_search", "fetch_arxiv_paper"},
    "report": {
        "web_search", "read_file", "write_file", "generate_report", "modify_report",
        "arxiv_search", "fetch_arxiv_paper", "verify_citations",
    },
    "ppt": {"web_search", "read_file", "generate_report", "generate_ppt", "arxiv_search", "fetch_arxiv_paper"},
    "code": {"web_search", "read_file", "write_file", "run_code", "arxiv_search", "fetch_arxiv_paper"},
    "qa": {"web_search", "read_file", "arxiv_search", "fetch_arxiv_paper", "verify_citations"},
}


class ToolRegistry:
    """工具注册中心"""

    def __init__(self):
        self._tools: Dict[str, Tool] = {}
        self._semaphore = asyncio.Semaphore(5)  # 工具级最大并发 5

    def set_task_context(
        self,
        task_id: str,
        *,
        no_interactive: Optional[bool] = None,
        event_emitter: Optional[Callable] = None,
    ):
        """设置当前异步协程任务隔离的上下文（基于 ContextVar，并发安全）"""
        _current_task_id.set(task_id)
        if no_interactive is not None:
            _current_no_interactive.set(no_interactive)
        if event_emitter is not None:
            _current_event_emitter.set(event_emitter)

    def get_task_context(self) -> Optional[str]:
        """获取当前任务 ID"""
        return _current_task_id.get()

    def set_tool_call_id(self, tool_call_id: Optional[str]):
        """设置当前工具调用 ID（供 ask_user 与前端 SSE/reply 精确匹配）"""
        _current_tool_call_id.set(tool_call_id)

    def get_tool_call_id(self) -> Optional[str]:
        """获取当前工具调用 ID"""
        return _current_tool_call_id.get()

    def is_non_interactive(self) -> bool:
        """当前任务是否处于非交互兼容模式"""
        return _current_no_interactive.get()

    def get_event_emitter(self) -> Optional[Callable]:
        """获取当前任务的实时 SSE 事件推送回调"""
        return _current_event_emitter.get()

    def clear_task_context(self):
        """清除当前任务的 ContextVar 上下文"""
        _current_task_id.set(None)
        _current_tool_call_id.set(None)
        _current_no_interactive.set(False)
        _current_event_emitter.set(None)

    def register(self, tool: Tool):
        """注册工具"""
        self._tools[tool.name] = tool
        logger.info(f"[ToolRegistry] 注册工具: {tool.name} (超时={tool.timeout}s, 分组={tool.group})")

    def unregister(self, name: str):
        """注销工具"""
        if name in self._tools:
            del self._tools[name]
            logger.info(f"[ToolRegistry] 注销工具: {name}")

    def get_tool(self, name: str) -> Optional[Tool]:
        """获取单个工具"""
        return self._tools.get(name)

    def get_all_tools(self) -> List[Tool]:
        """获取所有已注册工具"""
        return list(self._tools.values())

    def get_enabled_tools(self) -> List[Tool]:
        """获取所有已启用的工具"""
        return [t for t in self._tools.values() if t.enabled]

    def get_openai_tools(self) -> List[Dict]:
        """获取 OpenAI 格式的工具列表（仅已启用）"""
        return [t.to_openai_format() for t in self.get_enabled_tools()]

    def get_group_tools(self, group: str) -> List[Tool]:
        """按分组获取工具（仅已启用）"""
        enabled = self.get_enabled_tools()
        if group == "full":
            return enabled
        allowed = TOOL_GROUP_MAP.get(group, set())
        return [t for t in enabled if t.name in allowed]

    def get_group_openai_tools(self, group: str) -> List[Dict]:
        """按分组获取 OpenAI 格式的工具列表"""
        return [t.to_openai_format() for t in self.get_group_tools(group)]

    def get_group_names(self) -> List[str]:
        """获取所有工具分组名称"""
        groups = set()
        for t in self._tools.values():
            groups.add(t.group)
        return sorted(groups)

    def toggle(self, name: str, enabled: bool):
        """启用/禁用工具"""
        if name in self._tools:
            self._tools[name].enabled = enabled
            logger.info(f"[ToolRegistry] 工具 {name} {'启用' if enabled else '禁用'}")

    def _validate_tool_arguments(self, name: str, arguments: dict) -> Optional[str]:
        """工具参数级安全校验：对路径、URL、arXiv ID 与代码参数执行统一归一化护栏"""
        if not isinstance(arguments, dict):
            return "参数必须为字典对象"

        # 1) URL 参数 SSRF 复检
        url_keys = ("url", "target_url", "endpoint", "link")
        for key in url_keys:
            val = arguments.get(key)
            if isinstance(val, str) and val.strip():
                try:
                    from services.agent_reach_service import _is_safe_http_url
                    if not _is_safe_http_url(val):
                        return f"安全拦截: 参数 {key} 包含非法或非公网 URL"
                except Exception:
                    pass

        # 2) 路径参数归一化防穿越校验（检测编码穿越、空字节、敏感文件名等）
        path_keys = ("file_path", "path", "save_path", "output_path")
        for key in path_keys:
            val = arguments.get(key)
            if isinstance(val, str) and val.strip():
                try:
                    from utils.path_security import _normalize_and_validate_raw_path, is_sensitive_filename
                    norm_p, _ = _normalize_and_validate_raw_path(val)
                    if is_sensitive_filename(norm_p):
                        return f"安全拦截: 禁止访问敏感文件 {key}"
                except ValueError as exc:
                    return f"安全拦截: 参数 {key} 路径校验失败 ({exc})"
                except Exception:
                    pass

        # 3) arXiv ID 严格白名单校验
        if name in ("fetch_arxiv_paper", "arxiv_search"):
            aid = arguments.get("arxiv_id")
            if isinstance(aid, str) and aid.strip():
                try:
                    from services.paper_service import normalize_arxiv_id
                    normalize_arxiv_id(aid)
                except ValueError as exc:
                    return f"安全拦截: 非法 arXiv ID ({exc})"
                except Exception:
                    pass

        # 4) 代码执行工具参数级 AST 预检
        if name == "run_code":
            code = arguments.get("code")
            if isinstance(code, str):
                try:
                    from tools.code_runner import RunCodeTool
                    err = RunCodeTool()._check_ast(code)
                    if err:
                        return f"安全拦截: {err}"
                except Exception:
                    pass

        return None

    async def execute(self, name: str, arguments: dict, timeout: int = None) -> str:
        """执行工具调用（含参数级安全校验、超时和并发控制）"""
        tool = self._tools.get(name)
        if not tool:
            return json.dumps({"error": f"工具不存在: {name}"})

        if not tool.enabled:
            return json.dumps({"error": f"工具已禁用: {name}"})

        guard_err = self._validate_tool_arguments(name, arguments)
        if guard_err:
            logger.warning(f"[ToolRegistry] 参数级安全拦截 | tool={name} | reason={guard_err}")
            return json.dumps({"error": guard_err}, ensure_ascii=False)

        effective_timeout = timeout or tool.timeout
        start_time = time.time()

        logger.info(f"[Tool] >>> 开始调用 {name}")
        logger.info(f"[Tool] 参数: {json.dumps(arguments, ensure_ascii=False)}")

        try:
            async with self._semaphore:
                result = await asyncio.wait_for(
                    tool.execute(**arguments),
                    timeout=effective_timeout
                )

            elapsed = round(time.time() - start_time, 2)
            result_str = str(result)
            logger.info(f"[Tool] {name} 完成 | 耗时: {elapsed}s | 结果长度: {len(result_str)} 字符")
            return result_str

        except asyncio.TimeoutError:
            elapsed = round(time.time() - start_time, 2)
            logger.warning(f"[Tool] {name} 超时 | 超时限制: {effective_timeout}s | 耗时: {elapsed}s")
            return json.dumps({"error": f"工具执行超时（{effective_timeout}s）"})

        except Exception as e:
            elapsed = round(time.time() - start_time, 2)
            logger.error(f"[Tool] {name} 执行失败 | 耗时: {elapsed}s | 错误: {e}")
            return json.dumps({"error": str(e)})


# 全局注册中心
registry = ToolRegistry()