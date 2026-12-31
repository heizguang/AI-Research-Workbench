"""
Multi-Agent Report Generator - 主应用入口
"""

from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
import os
import sys
import time
import logging

from utils.helpers import SHANGHAI_TZ, now_shanghai, now_shanghai_iso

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

class ShanghaiFormatter(logging.Formatter):
    """统一日志时间戳为 Asia/Shanghai (UTC+8)"""
    def formatTime(self, record, datefmt=None):
        dt = datetime.fromtimestamp(record.created, tz=SHANGHAI_TZ)
        if datefmt:
            return dt.strftime(datefmt)
        return dt.isoformat(timespec="seconds")


_log_formatter = ShanghaiFormatter(
    "%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
for _h in _log_handlers:
    _h.setFormatter(_log_formatter)

logging.basicConfig(
    level=logging.INFO,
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

from api.router import router, load_tasks, _get_agent_loop_engine, _get_default_llm

_APP_STARTED_AT = time.monotonic()
_IS_PRODUCTION = os.getenv("APP_ENV", "development").lower() == "production"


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
    logger.info(f"启动时间: {now_shanghai().strftime('%Y-%m-%d %H:%M:%S')} (Asia/Shanghai)")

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
    if not _IS_PRODUCTION:
        logger.info("API文档: http://0.0.0.0:8081/docs")
    else:
        logger.info("生产模式：已关闭 /docs、/redoc 与 /openapi.json")
    logger.info("=" * 50)

    yield

    logger.info("=" * 50)
    logger.info("应用关闭中...")
    logger.info(f"关闭时间: {now_shanghai().strftime('%Y-%m-%d %H:%M:%S')} (Asia/Shanghai)")
    logger.info("=" * 50)


# 创建FastAPI应用（生产环境关闭 Swagger / ReDoc / OpenAPI 暴露）
app = FastAPI(
    title="PaperPilot Academic Research Workbench",
    description="学术论文精读、多论文对比与文献综述多智能体工作台",
    version="1.2.0",
    lifespan=lifespan,
    docs_url=None if _IS_PRODUCTION else "/docs",
    redoc_url=None if _IS_PRODUCTION else "/redoc",
    openapi_url=None if _IS_PRODUCTION else "/openapi.json",
)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    """为所有响应注入标准安全响应头（防御点击劫持、MIME 嗅探与 XSS）"""
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if not _IS_PRODUCTION and request.url.path in ("/docs", "/redoc"):
        csp = (
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
            "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
            "img-src 'self' data: https://fastapi.tiangolo.com; "
            "frame-ancestors 'none'"
        )
    else:
        csp = "default-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
    response.headers.setdefault("Content-Security-Policy", csp)
    return response


# 配置CORS（从环境变量读取允许的域名，禁止通配符 + credentials 组合）
_cors_origins_env = os.getenv("CORS_ORIGINS", "")
if _cors_origins_env:
    _cors_origins = [o.strip() for o in _cors_origins_env.split(",") if o.strip() and o.strip() != "*"]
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
    ]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_origin_regex=r"^https://[a-zA-Z0-9-]+\.app\.github\.dev$",
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept", "X-Requested-With"],
    expose_headers=["Content-Disposition"],
    max_age=600,
)

# 挂载数据目录
os.makedirs("./data", exist_ok=True)
os.makedirs("./data/uploads", exist_ok=True)
os.makedirs("./data/exports", exist_ok=True)
os.makedirs("./data/memory", exist_ok=True)
os.makedirs("./data/qa_history", exist_ok=True)

# 注册路由
app.include_router(router)


@app.get("/robots.txt", response_class=PlainTextResponse)
async def robots_txt():
    """爬虫访问协议，禁止抓取 API 与用户数据路由"""
    return "User-agent: *\nDisallow: /api/\nDisallow: /logs\nDisallow: /history\n"


@app.get("/")
async def root():
    """根路径"""
    payload = {
        "message": "Welcome to PaperPilot Academic Research Workbench",
        "version": app.version,
    }
    if not _IS_PRODUCTION:
        payload["docs"] = "/docs"
    return payload


@app.get("/health")
async def health(probe: bool = False):
    """结构化健康检查（含带缓存的 LLM 真实连通性探活）"""
    engine = _get_agent_loop_engine()
    llm = _get_default_llm()
    llm_health = await llm.check_health(force=probe)
    tavily_key = os.getenv("TAVILY_API_KEY", "").strip()
    tavily_ok = bool(tavily_key and not tavily_key.startswith("your_"))
    data_writable = os.access("./data", os.W_OK)
    overall = "healthy" if (data_writable and llm_health.get("reachable")) else "degraded"
    return {
        "status": overall,
        "version": app.version,
        "timestamp": now_shanghai_iso(),
        "uptime_seconds": round(time.monotonic() - _APP_STARTED_AT, 1),
        "checks": {
            "llm_configured": llm_health.get("configured", False),
            "llm_reachable": llm_health.get("reachable", False),
            "llm_provider": llm_health.get("provider"),
            "llm_error": llm_health.get("error"),
            "llm_checked_at": llm_health.get("checked_at"),
            "tavily_configured": tavily_ok,
            "tools_registered": len(engine.tool_registry.get_all_tools()),
            "data_dir_writable": data_writable,
        },
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8081, reload=True)
