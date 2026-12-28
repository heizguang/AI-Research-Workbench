"""
Pytest 公共夹具：隔离运行目录并提供完整生命周期的 FastAPI TestClient。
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
def client():
    """带完整 lifespan（工具注册、任务恢复）的 FastAPI 测试客户端"""
    prev_cwd = os.getcwd()
    os.chdir(BACKEND_DIR)
    try:
        from main import app
        with TestClient(app) as c:
            yield c
    finally:
        os.chdir(prev_cwd)
