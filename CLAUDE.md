# CLAUDE.md

给 AI 编程助手使用的项目开发与架构指南。

## 架构概览

项目以 **Agent Loop（ReAct 模式）** 为核心执行路径，后端基于 FastAPI + Python 3.10+（推荐 `venv` 管理），前端基于 React 18 + TypeScript + Ant Design v5。

### 核心运行时与安全模块

- `backend/main.py`: FastAPI `lifespan` 生命周期管理（启动注册内置工具、回收中断任务）、UTF-8 `RotatingFileHandler` 日志、脱敏密钥输出、严格锚定的 CORS 配置与结构化 `/health` 端点
- `backend/core/agent_loop.py`: 统一 ReAct 循环引擎、文件报告流水线（支持中断与 Trace）、工具失败重试、SSE 事件回放缓存与 60s TTL 清理
- `backend/core/tool_registry.py`: 工具注册与分组管理，基于 `contextvars.ContextVar` 实现并发任务的 `task_id` / `tool_call_id` / `emit_event` 隔离
- `backend/core/context_manager.py`: 对话上下文、Token 预算与安全边界压缩（保留原始用户目标 `messages[1]`，绝不拆分 `assistant(tool_calls)` 与对应 `role="tool"` 消息）
- `backend/core/llm.py`: 多厂商 OpenAI 兼容客户端（故障转移、显式 `httpx.Timeout`、空响应与 `usage=None` 防护、可配置 `OPENAI_EMBEDDING_MODEL`）
- `backend/core/auth.py`: JWT 认证（生产环境强制强 `SECRET_KEY`、`timezone.utc`、原子写入 `users.json`）
- `backend/utils/path_security.py`: 统一路径安全校验（`safe_resolve_under`、`validate_safe_id`、`sanitize_filename`），覆盖文件读写、下载、导出、报告存储与 Trace 查询

### API 层

- `backend/api/router.py`: FastAPI 路由（Agent Loop 任务/SSE 流/中断/回复/Trace、文档上传分析、报告存取导出、PPT 生成下载、历史/记忆/日志）
  - SSE 端点使用 `asyncio.wait_for(..., timeout=15.0)` 发送 `: heartbeat\n\n` 保活，并检测客户端断连

### Agent 层

位于 `backend/agents/`:
- `base.py`: `Task`、`TaskType`、`TaskStatus`、`Agent`
- `search.py`: `SearchAgent`（Tavily 同步调用已封装至 `asyncio.to_thread`）
- `document.py`: `DocumentAgent`（PDF/Word/OCR 解析在 `asyncio.to_thread` 运行，RapidOCR 模块级单例缓存 + 临时目录隔离）
- `report.py`: `ReportAgent`（支持 `additional_requirements` 透传）
- `ppt.py`: `PPTAgent`
- `topic.py`: `TopicAnalysisAgent`

推荐导入方式:
```python
from agents import SearchAgent, DocumentAgent, ReportAgent, PPTAgent, TopicAnalysisAgent, Task, TaskType
```

### 工具层与服务层

- `backend/tools/`:
  - `web_search.py`、`file_ops.py`（严格白名单防穿越，禁止访问 `.env`/`users.json`/`tasks.json`）、`code_runner.py`（AST 模块白名单 + 禁止双下划线属性 + 剥离敏感环境变量的隔离执行）、`report_gen.py`（`generate_report` / `modify_report`）、`ppt_gen.py`、`ask_user.py`（真实 `tool_call_id` + SSE 闭环）
- `backend/services/`:
  - `agent_reach_service.py`: 已消除 `bash -c` 命令注入，HTTP 抓取统一用 `httpx` 并校验 scheme，CLI 调用使用 `subprocess.run(argv, shell=False)`
  - `report_service.py` / `report_storage.py`: 非阻塞导出、路径校验、列表预览截断与原子化 JSON 持久化

### 前端架构

- `frontend/src/App.tsx`: Ant Design v5 主题配置（`ConfigProvider`）、`ErrorBoundary`、路由与 404 兜底
- `frontend/src/services/api.ts`: 统一 REST 与 SSE 客户端（支持 `REACT_APP_API_BASE`、解析 SSE `event:` 头部错误、`AbortSignal` 可取消轮询、归一化 PPT 模板接口）
- `frontend/src/components/`:
  - `MarkdownRenderer.tsx`: 统一 Markdown 渲染（GFM 表格 + 可复制代码块）
  - `ErrorBoundary.tsx`: 全局渲染错误兜底
  - `AgentLoopTrace.tsx`: 实时 Agent 推理轨迹、耗时与 Stop 中断控件
  - `ToolConfigPanel.tsx`: Agent 工具启用/禁用配置面板
  - `AskUserModal.tsx`: 响应后端 `ask_user` 事件的人机交互弹窗
  - `Layout/MainLayout.tsx`: 响应式导航壳层 + 后端实时 `/health` 状态指示
- `frontend/src/hooks/useResponsive.ts`: 统一响应式断点 Hook
- `frontend/src/pages/`:
  - `HomePage.tsx`: 工作台首页与快速研究启动栏
  - `ReportPage.tsx`: 智能报告生成（拖拽上传、联网开关、文件模式落盘、在线修改持久化、PPT 生成与下载）
  - `QAPage.tsx`: Agent Loop 多轮问答（移动端历史抽屉、历史报告导入、IME 中文输入防误触）
  - `PPTPage.tsx`: PPT 模板/风格/版式/配色配置、历史报告导入与可取消轮询
  - `HistoryPage.tsx`: 报告完整预览抽屉、搜索筛选、QA 继续对话、记忆检索与 Agent Traces 回溯
  - `LogPage.tsx`: 高对比度暗黑终端日志查看器（关键词/级别筛选、行数切换、自动换行）

## 核心 API

### 健康检查与 Agent Loop
- `GET /health`、`GET /api/health` — 结构化健康检查
- `POST /api/agent-loop/run` — 启动任务
- `GET /api/agent-loop/{task_id}/stream` — SSE 事件流（含心跳与回放）
- `POST /api/agent-loop/{task_id}/interrupt` — 中断任务
- `POST /api/agent-loop/{task_id}/reply` — 回复 `ask_user` 提问
- `GET /api/agent-loop/tools` — 查看可用工具列表
- `GET /api/agent-loop/traces`、`GET /api/agent-loop/{task_id}/trace` — 执行轨迹查询

### 业务与运维 API
- `POST /api/reports/export`、`POST /api/reports/save`、`GET /api/reports/list`、`GET /api/reports/{id}`
- `POST /api/ppt/generate`、`GET /api/ppt/templates`、`GET /api/ppt/download/{filename}`
- `POST /api/documents/upload`、`POST /api/documents/analyze`
- `GET /api/history`、`GET /api/memory/search`、`GET /api/logs`

## 开发与测试命令

- 后端端口：`8081`（启动：`cd backend && uvicorn main:app --reload --host 0.0.0.0 --port 8081`）
- 前端端口：`3081`（默认连接 `http://localhost:8081`，可通过 `REACT_APP_API_BASE` 覆盖）
- Windows 一键启动：`start.bat`；Linux/macOS：`bash run.sh start`
- 后端自动化测试（项目根目录）：`pytest -v`（配置见 `pytest.ini`，覆盖 `tests/test_api.py`、`tests/test_core.py`、`tests/test_security.py`）
- 前端校验与测试（`frontend/` 目录）：
  - `npx tsc --noEmit`
  - `npx eslint src --ext .ts,.tsx --max-warnings 0`
  - `npm test -- --watchAll=false`
  - `npm run build`
- 约束：保留完整数据流，不要用切片截断 LLM 输出；严禁提交 `backend/.env`、`venv/`、`frontend/node_modules/` 与日志文件。

## 推荐阅读顺序

1. `frontend/src/App.tsx` 与 `frontend/src/services/api.ts`
2. `frontend/src/pages/ReportPage.tsx` 与 `frontend/src/components/AgentLoopTrace.tsx`
3. `backend/main.py` 与 `backend/api/router.py`
4. `backend/core/agent_loop.py`、`backend/core/tool_registry.py`、`backend/core/context_manager.py`
5. `backend/utils/path_security.py` 与 `backend/tools/__init__.py`
6. `tests/test_security.py`、`tests/test_core.py`、`tests/test_api.py`
