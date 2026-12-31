"""
Pytest 公共夹具：隔离运行目录与用户存储，提供完整生命周期的 FastAPI TestClient 与鉴权头。
"""

import os
import sys
from pathlib import Path
import pytest
from fastapi.testclient import TestClient

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


@pytest.fixture(scope="session")
def client(tmp_path_factory):
    """带完整 lifespan（工具注册、任务恢复）与隔离用户数据库的 FastAPI 测试客户端"""
    prev_cwd = os.getcwd()
    os.chdir(BACKEND_DIR)
    try:
        from core import auth as auth_mod
        from core.llm import get_llm

        tmp_dir = tmp_path_factory.mktemp("paperpilot_test_auth")
        orig_db_path = auth_mod.user_db.db_path
        orig_users = auth_mod.user_db.users
        auth_mod.user_db.db_path = str(tmp_dir / "users.json")
        auth_mod.user_db.users = {}

        # 离线单测中默认 stub LLM 真实探活，避免沙箱断网阻塞；专门单测可自行覆盖测试降级逻辑
        llm = get_llm()
        orig_check_health = llm.check_health

        async def _mock_check_health(force: bool = False, cache_ttl: float = 60.0):
            return {
                "configured": True,
                "reachable": True,
                "provider": "mock-test",
                "error": None,
                "checked_at": "2026-12-31T17:30:00+08:00",
            }

        llm.check_health = _mock_check_health

        from main import app
        with TestClient(app) as c:
            yield c

        llm.check_health = orig_check_health
        auth_mod.user_db.db_path = orig_db_path
        auth_mod.user_db.users = orig_users
    finally:
        os.chdir(prev_cwd)


@pytest.fixture(scope="session")
def admin_auth(client):
    """首位注册用户自动获得管理员权限"""
    resp = client.post(
        "/api/auth/register",
        json={"username": "admin_tester", "password": "Password123!", "nickname": "管理员测试"},
    )
    assert resp.status_code == 200, resp.text
    payload = resp.json()["data"]
    assert payload["user"]["role"] == "admin"
    return {
        "headers": {"Authorization": f"Bearer {payload['access_token']}"},
        "user": payload["user"],
    }


@pytest.fixture(scope="session")
def user_auth(client, admin_auth):
    """第二个注册用户为普通用户"""
    resp = client.post(
        "/api/auth/register",
        json={"username": "normal_tester", "password": "Password123!", "nickname": "普通用户测试"},
    )
    assert resp.status_code == 200, resp.text
    payload = resp.json()["data"]
    assert payload["user"]["role"] == "user"
    return {
        "headers": {"Authorization": f"Bearer {payload['access_token']}"},
        "user": payload["user"],
    }


@pytest.fixture(scope="session")
def admin_headers(admin_auth):
    return admin_auth["headers"]


@pytest.fixture(scope="session")
def user_headers(user_auth):
    return user_auth["headers"]
