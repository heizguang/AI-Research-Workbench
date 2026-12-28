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


def test_api_rejects_path_traversal(client):
    assert client.get("/api/ppt/download/..%2F..%2Fbackend%2F.env").status_code in (400, 404)
    assert client.get("/api/reports/..%5Cusers").status_code in (400, 404)
    assert client.delete("/api/reports/..%5Cusers").status_code in (400, 404)
    assert client.get("/api/agent-loop/..%5Cusers/trace").status_code in (400, 404)
    assert client.post(
        "/api/documents/analyze",
        json={"file_path": "../backend/.env", "file_type": "txt", "action": "analyze"},
    ).status_code == 400
    assert client.post(
        "/api/agent-loop/run",
        json={"goal": "read secret", "file_path": "../backend/.env"},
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
    assert not _is_safe_http_url("file:///etc/passwd")
    assert not _is_safe_http_url("javascript:alert(1)")
    assert _sanitize_date("2026-05-01") == "2026-05-01"
    assert _sanitize_date("2026-05-01; whoami") is None


def test_auth_password_policy_and_jwt():
    with pytest.raises(ValidationError):
        UserCreate(username="ab", password="123")

    token = create_access_token({"sub": "tester"})
    payload = decode_token(token)
    assert payload["sub"] == "tester"
