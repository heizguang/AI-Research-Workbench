"""代码执行工具 — 加固 Python 沙箱执行（AST 模块白名单 + 剥离宿主机环境变量）"""
import asyncio
import ast
import logging
import os
import sys
import tempfile
from typing import Optional

from core.tool_registry import Tool

logger = logging.getLogger(__name__)

# 严格导入白名单（仅允许纯计算、科研绘图/数据分析、文本、日期、JSON 等受限库）
ALLOWED_MODULES = frozenset({
    "math",
    "cmath",
    "statistics",
    "json",
    "datetime",
    "re",
    "collections",
    "itertools",
    "decimal",
    "fractions",
    "random",
    "string",
    "functools",
    "operator",
    "bisect",
    "heapq",
    "dataclasses",
    "enum",
    "typing",
    "numbers",
    "textwrap",
    "unicodedata",
    # 科研数值分析与绘图白名单（文件 IO 属性已由 FORBIDDEN_ATTRIBUTES 封锁）
    "numpy",
    "pandas",
    "matplotlib",
})

# 禁止的危险内置函数
FORBIDDEN_BUILTINS = frozenset({
    "eval",
    "exec",
    "compile",
    "__import__",
    "open",
    "input",
    "globals",
    "locals",
    "vars",
    "getattr",
    "setattr",
    "delattr",
    "breakpoint",
    "help",
    "memoryview",
    "type",
    "super",
    "object",
})

# 禁止的反射、格式化字符串属性越权、系统执行与白名单库文件 IO 属性
FORBIDDEN_ATTRIBUTES = frozenset({
    # 格式化字符串属性遍历逃逸（如 "{0.__class__}".format(...)）
    "format",
    "format_map",
    # 反射与栈帧逃逸
    "mro",
    "subclasses",
    "globals",
    "builtins",
    "func_globals",
    "gi_frame",
    "cr_frame",
    "ag_frame",
    "f_globals",
    "f_locals",
    "f_builtins",
    "f_back",
    # OS / 进程 / 网络
    "system",
    "popen",
    "spawn",
    "execv",
    "execve",
    "fork",
    "kill",
    "remove",
    "unlink",
    "rmdir",
    "rename",
    "chmod",
    "chown",
    "socket",
    "connect",
    "urlopen",
    "request",
    # 白名单科学计算库（numpy/pandas/matplotlib）磁盘文件 IO 属性封锁
    "open",
    "read_csv",
    "to_csv",
    "read_excel",
    "to_excel",
    "read_json",
    "to_json",
    "read_pickle",
    "to_pickle",
    "read_parquet",
    "to_parquet",
    "read_feather",
    "to_feather",
    "read_hdf",
    "to_hdf",
    "read_sql",
    "to_sql",
    "read_table",
    "read_fwf",
    "read_html",
    "read_xml",
    "read_stata",
    "read_sas",
    "read_spss",
    "read_orc",
    "read_clipboard",
    "to_clipboard",
    "HDFStore",
    "ExcelFile",
    "ExcelWriter",
    "savefig",
    "imsave",
    "imread",
    "load",
    "save",
    "savez",
    "savez_compressed",
    "loadtxt",
    "savetxt",
    "genfromtxt",
    "fromfile",
    "tofile",
    "memmap",
})


class RunCodeTool:
    """Python 代码执行工具"""

    def __init__(self):
        self.name = "run_code"
        self.description = (
            "执行 Python 代码（受限沙箱环境，仅允许数学/统计/JSON/正则/日期等纯计算标准库）。"
            "禁止文件系统操作、网络请求、环境变量访问与反射逃逸。超时 30s。"
        )
        self.parameters = {
            "type": "object",
            "properties": {
                "code": {
                    "type": "string",
                    "description": "要执行的 Python 代码",
                },
                "language": {
                    "type": "string",
                    "description": "编程语言，目前仅支持 python",
                    "default": "python",
                    "enum": ["python"],
                },
            },
            "required": ["code"],
        }
        self.timeout = 30

    def _check_ast(self, code: str) -> Optional[str]:
        """使用 AST 解析进行白名单导入校验、反射/格式化属性封锁与白名单库文件 IO 属性拦截"""
        try:
            tree = ast.parse(code)
        except SyntaxError as e:
            return f"错误: 语法错误: {e}"

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    if top not in ALLOWED_MODULES:
                        return f"错误: 禁止导入模块 {alias.name}（仅允许受限科学计算白名单）"
            elif isinstance(node, ast.ImportFrom):
                if node.level and node.level > 0:
                    return "错误: 禁止相对导入"
                top = (node.module or "").split(".")[0]
                if top not in ALLOWED_MODULES:
                    return f"错误: 禁止从模块 {node.module} 导入（仅允许受限科学计算白名单）"
                for alias in node.names:
                    if alias.name == "*" or alias.name.startswith("_") or alias.name in FORBIDDEN_BUILTINS or alias.name in FORBIDDEN_ATTRIBUTES:
                        return f"错误: 禁止导入受限属性或私有成员 {alias.name}"
            elif isinstance(node, ast.Name):
                if node.id in FORBIDDEN_BUILTINS:
                    return f"错误: 禁止使用内置标识 {node.id}"
                if node.id.startswith("__") and node.id.endswith("__"):
                    return f"错误: 禁止访问双下划线标识 {node.id}"
            elif isinstance(node, ast.Attribute):
                if node.attr.startswith("__") and node.attr.endswith("__"):
                    return f"错误: 禁止访问双下划线属性 {node.attr}"
                if node.attr.startswith("_"):
                    return f"错误: 禁止调用受限属性 {node.attr}"
                if node.attr in FORBIDDEN_BUILTINS or node.attr in FORBIDDEN_ATTRIBUTES:
                    return f"错误: 禁止调用受限属性 {node.attr}"

        return None

    def _build_safe_env(self) -> dict:
        """构建剥离密钥的最小子进程环境变量"""
        safe_env = {
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        # Windows 下加载 Python/CRT DLL 所需的系统目录（不含任何业务密钥）
        for key in ("SYSTEMROOT", "WINDIR"):
            if key in os.environ:
                safe_env[key] = os.environ[key]
        return safe_env

    async def execute(self, code: str, language: str = "python") -> str:
        """在隔离临时目录与脱敏环境中执行 Python 代码"""
        logger.info(f"[run_code] 执行代码 | 长度: {len(code)}")

        if os.getenv("ENABLE_CODE_RUNNER", "true").lower() in ("0", "false", "no", "off"):
            return "错误: 代码执行工具已被管理员禁用（ENABLE_CODE_RUNNER=false）"

        if language != "python":
            return f"错误: 不支持的语言: {language}"

        ast_error = self._check_ast(code)
        if ast_error:
            return ast_error

        proc = None
        try:
            with tempfile.TemporaryDirectory(prefix="workbench_sandbox_") as tmpdir:
                proc = await asyncio.create_subprocess_exec(
                    sys.executable, "-I", "-X", "utf8", "-c", code,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    cwd=tmpdir,
                    env=self._build_safe_env(),
                    limit=1024 * 64,
                )

                stdout, stderr = await asyncio.wait_for(
                    proc.communicate(),
                    timeout=self.timeout,
                )

            output = ""
            if stdout:
                output += stdout.decode("utf-8", errors="replace")[:10 * 1024]
            if stderr:
                output += "\n[stderr]\n" + stderr.decode("utf-8", errors="replace")[:5 * 1024]

            if not output.strip():
                output = "代码执行完成，无输出。"

            return output.strip()

        except asyncio.TimeoutError:
            if proc is not None:
                try:
                    proc.kill()
                    await proc.wait()
                except Exception:
                    pass
            return f"错误: 代码执行超时（{self.timeout}s）"
        except Exception as e:
            return f"错误: 代码执行失败: {e}"


def create_run_code_tool() -> Tool:
    t = RunCodeTool()
    return Tool(name=t.name, description=t.description, parameters=t.parameters, execute=t.execute, timeout=t.timeout)
