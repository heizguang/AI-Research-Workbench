# AI Research Workbench

基于 **Agent Loop** 自主推理引擎的 AI 研究工作台，支持智能报告生成、文档深度分析、多轮知识问答、PPT 自动创建与全链路执行追踪。LLM 在 ReAct 循环中自主思考、调用工具、观察结果并迭代优化，直至完成目标。

## 功能特性

- **工作台首页** — 快速研究启动栏、核心能力入口与实时后端健康状态监测（`/health`）。
- **智能报告生成** — 支持联网检索开关、文档拖拽上传（PDF/DOCX/TXT/MD）、额外要求注入，自动生成带引用来源的结构化 Markdown 报告，支持在线二次修改持久化及 MD/Word/PDF 导出。
- **智能问答（Q&A）** — 支持从历史报告一键导入上下文、多轮对话与移动端历史抽屉、中文输入法防误触，Agent 自主决定基于报告回答或联网补充信息。
- **PPT 一键生成** — 支持从历史报告导入、模板/风格/画布比例/配色方案完整配置、实时计时与可取消轮询，兼容 Windows 与 Linux 下载路径。
- **历史记录与执行轨迹** — 站内完整 Markdown 报告预览抽屉、关键字筛选、多轮 QA 展开并一键跳转继续对话、独立语义记忆检索，以及 **Agent 执行轨迹（Traces）** 详情回溯。
- **暗黑终端日志查看器** — 高对比度 `#0f172a` 终端风格，支持关键词过滤、级别分段筛选（`ALL / ERROR / WARN / INFO / DEBUG`）、行数切换、自动换行与自动刷新。
- **实时流式交互与人工介入** — SSE 实时推送思考流、工具调用、执行耗时与结果，支持工具开关配置、运行中即时中断（Stop）以及 `ask_user` 实时弹窗提问闭环。
- **多源聚合搜索** — 整合 Tavily、Exa 及 Agent Reach（GitHub、Bilibili、百度、360、搜狗等），支持多源回退。

## 系统架构

```text
Frontend (React 18 + TypeScript + Ant Design v5)
        │  SSE Stream (Heartbeat + Replay) + REST API
Backend (FastAPI + Lifespan + Rotating Log)
        │
Security & Middleware Layer
   path_security │ AST code_runner │ httpx/argv agent_reach │ JWT/CORS
        │
Agent Loop 引擎 (ReAct 模式 + ContextVar 并发隔离)
   Think → Act (Parallel + Retry) → Observe → Safe Context Compress → 循环...
        │
   ┌────┴────┐
   │  Tools  │  web_search, read_file, write_file, run_code,
   │ (8内置) │  generate_report, modify_report, generate_ppt, ask_user
   └────┬────┘
        │
   ┌────┴────────────────────────────┐
   │  Agents（可复用能力层）            │
   │  Search / Document / Report /   │
   │  PPT / TopicAnalysis            │
   └─────────────────────────────────┘
```

### 两条执行路径

1. **标准 Agent Loop（ReAct 模式）** — LLM 自主决定调用哪些工具、以何种顺序执行；通过 `ContextVar` 实现并发任务隔离、真实 `tool_call_id` 驱动的 `ask_user` 交互闭环、15s SSE 心跳与事件回放缓冲（60s TTL）。适用于开放式研究和智能问答。
2. **文件报告流水线** — 确定性流水线：非阻塞文档解析（`asyncio.to_thread` + RapidOCR 单例缓存）→ 报告生成与落盘，同样支持中断信号检查与 Trace 记录。

## 安全与工程加固

- **路径穿越防护（`backend/utils/path_security.py`）** — 统一提供 `safe_resolve_under`、`validate_safe_id`、`sanitize_filename`，覆盖 PPT 下载、报告导出、报告存取、文档上传/分析、Trace 查询及 `read_file`/`write_file` 工具，禁止访问或覆写 `.env`、`users.json`、`tasks.json`。
- **消除命令注入（`backend/services/agent_reach_service.py`）** — 移除 `bash -c` 拼接，HTTP 抓取统一改用 `httpx` 并校验 `http/https` scheme，CLI 调用采用 `subprocess.run(argv, shell=False)`。
- **受限代码沙箱（`backend/tools/code_runner.py`）** — AST 模块白名单校验 + 禁止双下划线属性访问（`__.*__`），在临时目录与剥离宿主机密钥的最小环境变量中执行，支持 `ENABLE_CODE_RUNNER` 开关。
- **认证与 CORS 加固** — 生产环境（`APP_ENV=production`）禁止弱默认 `SECRET_KEY`，采用 `timezone.utc` 与原子写盘；CORS 正则严格锚定 Codespaces 域名并支持 `CORS_ORIGINS` 环境变量配置。
- **高可靠运行态** — FastAPI `lifespan` 启动自动注册工具并回收意外中断任务；UTF-8 轮转日志与脱敏密钥输出；上下文压缩保留原始目标且不拆散 `tool_calls` 与 `tool` 消息对。

## 技术栈

| 层级 | 技术 |
|------|------|
| 前端 | React 18、TypeScript、Ant Design v5、React Router v6、React Markdown + remark-gfm |
| 后端 | Python 3.10+、FastAPI（Lifespan）、uvicorn、httpx、asyncio |
| LLM 集成 | OpenAI 兼容 API（多厂商故障转移、显式超时、流式工具调用） |
| 搜索 | Tavily、Exa、Agent Reach（多引擎聚合） |
| 文档解析 | RapidOCR + PP-OCRv6（单例缓存）、python-docx、PyPDF2 |
| PPT 生成 | python-pptx、自定义 Skill 管线 |
| 存储与测试 | 原子化本地 JSON、Chroma 向量记忆、pytest、Jest + Testing Library |

## 项目结构

```text
├── backend/
│   ├── agents/          # Agent 类（Search、Document、Report、PPT、Topic）
│   ├── api/             # FastAPI 路由与 SSE 端点
│   ├── core/            # Agent Loop 引擎、ContextVar 工具注册、安全上下文压缩、LLM 客户端、认证
│   ├── models/          # Pydantic 模型定义 + PP-OCRv6 ONNX 模型
│   ├── prompts/         # LLM 提示词模板
│   ├── services/        # 业务逻辑（搜索、报告、PPT、存储、Agent Reach）
│   ├── tools/           # 8 个内置工具实现（web_search、file_ops、code_runner、report_gen、ppt_gen、ask_user）
│   └── utils/           # 路径安全校验（path_security.py）等工具函数
├── frontend/
│   ├── public/          # 静态资源与 SVG Favicon
│   └── src/
│       ├── components/  # MarkdownRenderer、ErrorBoundary、AgentLoopTrace、ToolConfigPanel、AskUserModal、MainLayout
│       ├── hooks/       # 统一响应式 Hook（useResponsive）
│       ├── pages/       # HomePage、ReportPage、QAPage、PPTPage、HistoryPage、LogPage
│       ├── services/    # API 客户端（REST + 可中断轮询 + SSE 事件流解析）
│       ├── types/       # 完整 TypeScript 类型定义
│       └── utils/       # 通用工具函数
├── skills/              # PPT Skill 管线
├── tests/               # 后端 pytest 自动化测试套件（test_api / test_core / test_security）
├── pytest.ini           # pytest 配置（pythonpath=backend, asyncio_mode=auto）
├── start.bat            # Windows 一键启动脚本（自动创建 venv 并启动 8081 / 3081）
├── run.sh               # Linux / macOS 一键管理脚本
└── Dockerfile / docker-compose.yml
```

## 快速开始

### 环境要求

- Python 3.10+（推荐 3.12）
- Node.js 18+
- OpenAI 兼容 LLM API 端点及密钥（可选配置 Tavily / Exa 搜索密钥）

### 环境变量配置

复制模板并填入密钥（`backend/.env` 已被 `.gitignore` 忽略，请勿提交）：

```bash
cp backend/.env.example backend/.env
```

常用配置项：
- `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL` / `LLM_TIMEOUT`（或 `OPENAI_API_KEY`）
- `RETRIEVER=tavily` 与 `TAVILY_API_KEY`（或 `EXA_API_KEY`）
- `CORS_ORIGINS`（可选，逗号分隔的额外允许来源）
- `SECRET_KEY`（生产环境 `APP_ENV=production` 时必填）
- `ENABLE_CODE_RUNNER=true`（是否启用受限 Python 代码沙箱）

### 一键启动

**Windows（推荐）**

```bat
start.bat
```

> `start.bat` 会自动检测 Python/Node、创建 `venv`、安装前后端依赖、初始化数据目录，并在独立窗口启动后端（`8081`）与前端（`3081`）。

**Linux / macOS**

```bash
bash run.sh start    # 启动（自动创建 venv、安装依赖并启动 8081 / 3081）
bash run.sh restart  # 重启
bash run.sh stop     # 停止
bash run.sh status   # 查看状态
```

### 手动启动（使用 venv）

**后端（端口 `8081`）**

```bash
python -m venv venv
# Windows: venv\Scripts\activate
# Linux/macOS: source venv/bin/activate
pip install -r backend/requirements.txt

cd backend
uvicorn main:app --reload --host 0.0.0.0 --port 8081
```

**前端（端口 `3081`）**

```bash
cd frontend
npm install
# Windows PowerShell: $env:PORT="3081"; npm start
# Linux/macOS: PORT=3081 npm start
```

访问地址：
- 前端工作台：`http://localhost:3081`
- 后端 API 文档：`http://localhost:8081/docs`
- 健康检查：`http://localhost:8081/health`

> 前端支持通过 `REACT_APP_API_BASE` 自定义后端地址，未配置时自动适配本地 `8081` 与 GitHub Codespaces 环境。

### Docker 部署

```bash
docker-compose up -d
```

## 测试与质量校验

### 后端测试（pytest）

```bash
# 激活 venv 后在项目根目录执行
pytest -v
```

覆盖核心模块单测（LLM 容错、ContextManager 边界压缩、ToolRegistry 并发隔离）、安全测试（路径穿越拦截、AST 代码沙箱）及 FastAPI 路由集成测试。

### 前端校验与测试

```bash
cd frontend
npx tsc --noEmit                               # TypeScript 类型检查
npx eslint src --ext .ts,.tsx --max-warnings 0 # ESLint 零警告检查
npm test -- --watchAll=false                   # Jest + Testing Library 单元测试
npm run build                                  # 生产包构建校验
```

## 核心 API

| 端点 | 说明 |
|------|------|
| `GET /health` / `GET /api/health` | 结构化健康检查（工具数、LLM/搜索配置状态） |
| `POST /api/agent-loop/run` | 启动 Agent Loop 或文件报告任务 |
| `GET /api/agent-loop/{id}/stream` | SSE 实时事件流（含 15s 心跳与断线重放） |
| `POST /api/agent-loop/{id}/interrupt` | 中断运行中的任务 |
| `POST /api/agent-loop/{id}/reply` | 回复 Agent 发起的 `ask_user` 提问 |
| `GET /api/agent-loop/tools` | 查看已注册的工具列表 |
| `GET /api/agent-loop/traces` / `GET /api/agent-loop/{id}/trace` | 查询 Agent 执行轨迹 |
| `POST /api/documents/upload` / `POST /api/documents/analyze` | 上传与分析文档 |
| `POST /api/reports/save` / `POST /api/reports/export` | 保存报告 / 导出 MD、Word、PDF |
| `GET /api/reports/list` / `GET /api/reports/{id}` | 获取历史报告列表与详情 |
| `POST /api/ppt/generate` / `GET /api/ppt/templates` / `GET /api/ppt/download/{filename}` | 生成、查询模板与安全下载 PPT |
| `GET /api/history` / `GET /api/memory/search` | 对话历史与语义记忆检索 |
| `GET /api/logs` | 读取后端轮转日志尾部 |

## License

MIT
