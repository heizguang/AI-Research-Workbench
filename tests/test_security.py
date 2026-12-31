"""
安全回归测试：路径遍历拦截、代码沙箱白名单、URL 校验与认证基础校验。
"""

import os
import pytest
from pydantic import ValidationError

from utils.path_security import (
    is_sensitive_filename,
    resolve_within_any,
    safe_resolve_under,
    sanitize_filename,
    validate_safe_id,
)
from tools.file_ops import ReadFileTool, WriteFileTool
from tools.code_runner import RunCodeTool
from services.agent_reach_service import _is_safe_http_url, _sanitize_date
from core.auth import UserCreate, create_access_token, decode_token


def test_path_security_helpers(tmp_path):
    base = tmp_path / "base"
    base.mkdir()
    ok = safe_resolve_under(base, "sub/doc.txt")
    assert ok.is_relative_to(base.resolve())

    with pytest.raises(ValueError):
        safe_resolve_under(base, "../secret.txt")

    with pytest.raises(ValueError):
        safe_resolve_under(base, str(tmp_path / "outside.txt"))

    assert validate_safe_id("abc-123_XYZ") == "abc-123_XYZ"
    with pytest.raises(ValueError):
        validate_safe_id("../users")
    with pytest.raises(ValueError):
        validate_safe_id("..\\users")

    assert sanitize_filename("../../evil/report name.md") == "report name.md"
    assert sanitize_filename("...", default="fallback") == "fallback"
    assert is_sensitive_filename(".env")
    assert is_sensitive_filename("data/users.json")
    assert not is_sensitive_filename("data/reports/demo.md")


def test_api_rejects_path_traversal(client, admin_headers):
    assert client.get("/api/ppt/download/..%2F..%2Fbackend%2F.env", headers=admin_headers).status_code in (400, 404)
    assert client.get("/api/reports/..%5Cusers", headers=admin_headers).status_code in (400, 404)
    assert client.delete("/api/reports/..%5Cusers", headers=admin_headers).status_code in (400, 404)
    assert client.get("/api/agent-loop/..%5Cusers/trace", headers=admin_headers).status_code in (400, 404)
    assert client.post(
        "/api/documents/analyze",
        json={"file_path": "../backend/.env", "file_type": "txt", "action": "analyze"},
        headers=admin_headers,
    ).status_code == 400
    assert client.post(
        "/api/agent-loop/run",
        json={"goal": "read secret", "file_path": "../backend/.env"},
        headers=admin_headers,
    ).status_code == 400


@pytest.mark.asyncio
async def test_file_tools_enforce_allowlist_and_denylist():
    rf = ReadFileTool()
    wf = WriteFileTool()

    assert not rf._is_path_allowed(".env")
    assert not rf._is_path_allowed("./data/users.json")
    assert not rf._is_path_allowed("./data/tasks.json")
    assert rf._is_path_allowed("./data/uploads/sample.txt")

    assert "错误" in await wf.execute("../escape.txt", "data")
    assert "错误" in await wf.execute("users.json", "{}")
    assert "错误" in await wf.execute(".env", "SECRET=1")


@pytest.mark.asyncio
async def test_code_runner_sandbox_hardening():
    rc = RunCodeTool()

    out = await rc.execute("import math; print(round(math.pi, 2))")
    assert "3.14" in out

    out_cn = await rc.execute("print('中文测试')")
    assert "中文测试" in out_cn

    assert "错误" in await rc.execute("import os; print(os.environ)")
    assert "错误" in await rc.execute("import pathlib")
    assert "错误" in await rc.execute("print(().__class__.__bases__[0].__subclasses__())")
    assert "错误" in await rc.execute("eval('1+1')")


def test_agent_reach_url_and_date_validation():
    assert _is_safe_http_url("https://example.com/path?q=1")
    assert _is_safe_http_url("http://example.com")
    # 含 127 前缀的合法公网域名不应误报
    assert _is_safe_http_url("https://127.0.0.1.example.com/")
    assert not _is_safe_http_url("file:///etc/passwd")
    assert not _is_safe_http_url("javascript:alert(1)")
    # 非公网 IP 字面量（十进制/十六进制/IPv4-mapped IPv6/私网/localhost 子域名/userinfo）
    assert not _is_safe_http_url("http://2130706433/")
    assert not _is_safe_http_url("http://0x7f000001/")
    assert not _is_safe_http_url("http://[::ffff:127.0.0.1]/")
    assert not _is_safe_http_url("http://10.0.0.1/admin")
    assert not _is_safe_http_url("http://api.localhost/secret")
    assert not _is_safe_http_url("http://user:pass@example.com/")
    # DNS 重绑定 TOCTOU 双解析复检与重定向复检
    rebind_ips = iter(["93.184.216.34", "127.0.0.1"])
    assert not _is_safe_http_url("http://rebind.example.com/", dns_resolver=lambda _h: [next(rebind_ips)])
    assert not _is_safe_http_url(
        "https://public.example.com/start",
        redirect_resolver=lambda u: "http://169.254.169.254/latest/meta-data/" if "start" in u else None,
    )
    assert _sanitize_date("2026-05-01") == "2026-05-01"
    assert _sanitize_date("2026-05-01; whoami") is None


def test_path_security_encoded_and_unicode_variants(tmp_path):
    base = tmp_path / "sandbox" / "papers"
    base.mkdir(parents=True)
    # 合法相对路径与三点目录名应放行
    assert safe_resolve_under(base, "sub/doc.pdf").is_relative_to(base.resolve())
    assert safe_resolve_under(base, ".../paper.pdf").is_relative_to(base.resolve())
    # 编码穿越、Unicode 斜杠、家目录、四点绕过、过长 UTF-8、ADS 冒号应全部拦截
    for bad in (
        "%2e%2e/secret.txt",
        "%252e%252e%252fsecret.txt",
        "..\u2215secret.txt",
        "~/.ssh/id_rsa",
        "....//secret.txt",
        "%c0%afsecret.txt",
        "paper.pdf:hidden_stream",
    ):
        with pytest.raises(ValueError):
            safe_resolve_under(base, bad)


def test_code_runner_ast_scientific_whitelist_and_io_block():
    rc = RunCodeTool()
    assert rc._check_ast("import numpy as np\na = np.array([1.0, 2.0])\nprint(a.mean())") is None
    assert rc._check_ast("import matplotlib.pyplot as plt\nplt.plot([1, 2], [3, 4])") is None
    # 格式化字符串属性遍历与科学计算库文件 IO 属性必须被拦截
    assert rc._check_ast("'{0.__class__}'.format(1)") is not None
    assert rc._check_ast("import pandas as pd\npd.read_csv('/etc/passwd')") is not None
    assert rc._check_ast("import numpy as np\nnp.loadtxt('/etc/passwd')") is not None


@pytest.mark.asyncio
async def test_tool_registry_parameter_guard_blocks_unsafe_args():
    from core.tool_registry import Tool, ToolRegistry

    reg = ToolRegistry()

    async def _dummy(**kwargs):
        return "ok"

    reg.register(Tool(name="web_search", description="dummy", parameters={}, execute=_dummy))
    reg.register(Tool(name="read_file", description="dummy", parameters={}, execute=_dummy))
    res_url = await reg.execute("web_search", {"url": "http://127.0.0.1/secret"})
    assert "安全拦截" in res_url
    res_path = await reg.execute("read_file", {"file_path": "%2e%2e/.env"})
    assert "安全拦截" in res_path


def test_auth_password_policy_and_jwt():
    with pytest.raises(ValidationError):
        UserCreate(username="ab", password="123")

    token = create_access_token({"sub": "tester"})
    payload = decode_token(token)
    assert payload["sub"] == "tester"
