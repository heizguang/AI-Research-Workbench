"""
Multi-Agent Report Generator - 主应用入口
"""

from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
import os
import sys
import time
import logging

# Windows 控制台强制 UTF-8，避免日志含 emoji/中文时报错
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


class FlushStreamHandler(logging.StreamHandler):
    def emit(self, record):
        super().emit(record)
        self.flush()


PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_LOG_FILE = PROJECT_ROOT / "backend.log"

_log_handlers: list[logging.Handler] = [FlushStreamHandler(sys.stdout)]
try:
    _log_handlers.append(
        RotatingFileHandler(
            BACKEND_LOG_FILE,
            maxBytes=10 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
    )
except Exception:
    pass

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=_log_handlers,
)
logger = logging.getLogger(__name__)


# 配置uvicorn访问日志 - 轮询请求降频（有界字典防止内存泄漏）
class PollingFilter(logging.Filter):
    """轮询请求每5次记录一次"""
    _counter: dict = {}
    _MAX_KEYS: int = 500

    def filter(self, record):
        message = record.getMessage()
        if "/task/" in message and "GET" in message:
            parts = message.split("/task/")
            key = parts[1].split(" ")[0] if len(parts) > 1 else "unknown"
            if len(self._counter) >= self._MAX_KEYS and key not in self._counter:
                self._counter.clear()
            self._counter[key] = self._counter.get(key, 0) + 1
            if self._counter[key] % 5 != 0:
                return False
        return True


uvicorn_logger = logging.getLogger("uvicorn.access")
uvicorn_logger.addFilter(PollingFilter())

from api.router import router, load_tasks, _get_agent_loop_engine

_APP_STARTED_AT = time.monotonic()


def _mask_secret(value: str) -> str:
    """脱敏显示密钥，避免日志泄露敏感前缀"""
    cleaned = (value or "").strip()
    if not cleaned:
        return "未配置"
    if len(cleaned) <= 8:
        return "****"
    return f"{cleaned[:4]}****{cleaned[-4:]}"


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期管理（替代已弃用的 on_event）"""
    logger.info("=" * 50)
    logger.info("Multi-Agent Report Generator 启动中...")
    logger.info("=" * 50)
    logger.info(f"启动时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if api_key and not api_key.startswith("your_"):
        logger.info(f"OPENAI_API_KEY: {_mask_secret(api_key)}")
    else:
        logger.warning("OPENAI_API_KEY: 未配置或仍为占位值!")

    base_url = os.getenv("OPENAI_BASE_URL", "").strip() or "未设置"
    logger.info(f"OPENAI_BASE_URL: {base_url}")

    # 启动时预注册所有 Agent Loop 工具，确保 /api/agent-loop/tools 立即可用
    engine = _get_agent_loop_engine()
    tool_count = len(engine.tool_registry.get_all_tools())
    logger.info(f"Agent Loop 工具已注册: {tool_count} 个")

    # 恢复任务状态，将重启前未完成的任务标记为失败
    load_tasks()

    logger.info("=" * 50)
    logger.info("应用启动完成!")
    logger.info("API文档: http://0.0.0.0:8081/docs")
    logger.info("=" * 50)

    yield

    logger.info("=" * 50)
    logger.info("应用关闭中...")
    logger.info(f"关闭时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    logger.info("=" * 50)


# 创建FastAPI应用
app = FastAPI(
    title="Multi-Agent Report Generator",
    description="多智能体报告生成系统",
    version="1.1.0",
    lifespan=lifespan,
)

# 配置CORS（从环境变量读取允许的域名，默认允许本地开发 + 生产地址）
_cors_origins_env = os.getenv("CORS_ORIGINS", "")
if _cors_origins_env:
    _cors_origins = [o.strip() for o in _cors_origins_env.split(",") if o.strip()]
else:
    _cors_origins = [
        "http://localhost:3000",
        "http://localhost:3080",
        "http://localhost:3081",
        "http://localhost:8081",
        "http://127.0.0.1:3000",
        "http://127.0.0.1:3080",
        "http://127.0.0.1:3081",
        "http://127.0.0.1:8081",
        "http://120.48.136.242:3080",
        "http://120.48.136.242:3081",
        "http://120.48.136.242:8081",
    ]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_origin_regex=r'https://.*\.app\.github\.dev',
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["*"],
    expose_headers=["*"],
    max_age=600,
)

# 挂载静态文件目录
os.makedirs("./data", exist_ok=True)
os.makedirs("./data/uploads", exist_ok=True)
os.makedirs("./data/exports", exist_ok=True)
os.makedirs("./data/ppt", exist_ok=True)
os.makedirs("./data/memory", exist_ok=True)

# 注册路由
app.include_router(router)


@app.get("/")
async def root():
    """根路径"""
    return {
        "message": "Welcome to Multi-Agent Report Generator",
        "version": app.version,
        "docs": "/docs",
    }


@app.get("/health")
async def health():
    """结构化健康检查"""
    engine = _get_agent_loop_engine()
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    tavily_key = os.getenv("TAVILY_API_KEY", "").strip()
    return {
        "status": "healthy",
        "version": app.version,
        "uptime_seconds": round(time.monotonic() - _APP_STARTED_AT, 1),
        "checks": {
            "llm_configured": bool(api_key and not api_key.startswith("your_")),
            "tavily_configured": bool(tavily_key and not tavily_key.startswith("your_")),
            "tools_registered": len(engine.tool_registry.get_all_tools()),
            "data_dir_writable": os.access("./data", os.W_OK),
        },
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8081, reload=True)
