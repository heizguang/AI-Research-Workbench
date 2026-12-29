# PaperPilot（AI Research Workbench）

面向学术论文精读、多论文实验对比、文献综述撰写与组会 PPT 制作的 **垂直领域 AI Agent 工作台**。基于 FastAPI + React 18 + TypeScript + Ant Design v5 构建，围绕 **ReAct Agent Loop + 双栏学术 PDF 结构化解析 + 引用溯源防幻觉核验（Citation Grounding）+ 自动化工程评测套件（Eval Harness）** 打造端到端科研工作流。

> 在线演示环境（Nginx 同源无缓冲 SSE 反代 + systemd 单 Worker 部署）：`http://120.48.136.242:3081`

## 核心垂直能力

- **arXiv 检索与论文篮** — 直连官方 `export.arxiv.org` Atom XML API，支持按关键词/arXiv ID/学科分类（`cs.AI / cs.CL / cs.LG / cs.CV / cs.SE / cs.IR`）检索、6 小时 TTL 缓存与多选加购；OpenAlex 引用数增强内置 **429 熔断自动降级**，防止云服务器共享 IP 限流阻塞主链路。
- **双栏学术 PDF 结构化解析** — 基于 PyMuPDF `blocks` 几何坐标重排恢复 NeurIPS/ICLR/IEEE 双栏阅读顺序，自动切分章节（`Abstract / Introduction / Related Work / Method / Experiments / Limitations / Conclusion`），注入 `[P页码]` 锚点并剔除尾部 `References` 与眉标噪音（实测平均降噪 **34.5%**，单篇最高 **61.0%**）。
- **三种学术研究模式** —
  1. **单篇深度精读（`single_paper`）**：核心总结 → 痛点与贡献 → 方法架构 → 实验与消融表 → 复现要点 → 局限与启发。
  2. **多论文横向对比（`paper_compare`）**：支持导入多篇 arXiv 论文或本地 PDF，自动生成横向对比矩阵并可调用受限 Python 沙箱精确计算相对提升率。
  3. **领域文献综述（`literature_review`）**：Agent 自主多源检索、归纳技术路线分类树与代表工作对比表。
- **引用溯源防幻觉核验（Citation Grounding）+ BibTeX** — 自动交叉核对正文中的所有 `[arXiv:ID]` 与 `[P页码]` 标注是否真实存在于本轮检索/解析证据池，实时展示 **引用溯源真实率徽章**、标出疑似幻觉引用告警，并一键复制/导出标准 `.bib` 文件。
- **组会 PPT 与论文多轮追问** — 内置「组会论文精读」「文献综述汇报」「开题与答辩汇报」学术 PPT 模板；问答页内置方法拆解、消融分析、复现难点与局限性快捷追问胶囊，支持历史会话续聊。
- **全链路可观测与暗黑终端日志** — 实时 SSE 展示 Agent 推理轨迹、工具耗时、Stop 即时中断、工具动态开关与 `ask_user` 弹窗闭环；归档页支持按学术模式与 arXiv ID 筛选、完整 Markdown 预览与 Agent Traces 回溯。

## 系统架构

```text
Frontend (React 18 + TypeScript + Ant Design v5 · PaperPilot UI)
        │  Same-Origin Nginx Reverse Proxy (SSE proxy_buffering off)
Backend (FastAPI + Lifespan + Rotating Log + Security Layer)
        │
Agent Loop 引擎 (ReAct 模式 + ContextVar 并发隔离 + 15s SSE 心跳/回放)
   Think → Act (Parallel + Retry) → Observe → Safe Context Compress → Verify
        │
   ┌────┴────────────────────────────────────────────────────────┐
   │  11 个内置结构化工具 (ToolRegistry)                            │
   │  学术垂类: arxiv_search, fetch_arxiv_paper, verify_citations │
   │  通用研究: web_search, read_file, write_file, run_code(AST)  │
   │  生成交互: generate_report, modify_report, generate_ppt,     │
   │           ask_user                                          │
   └────┬────────────────────────────────────────────────────────┘
        │
   ┌────┴────────────────────────────────────────────────────────┐
   │  Services & Agents 能力层                                     │
   │  PaperService (arXiv/TTL/429熔断) │ DocumentAgent (双栏解析) │
   │  ReportAgent (3 学术模板)         │ PPTService (组会模板)    │
   └─────────────────────────────────────────────────────────────┘
```

## 工程化自动化评测结果（Eval Harness v2.0）

运行 `python evals/build_dataset.py` 与 `python evals/run_eval.py` 可完整复现大规模基准评测（详见 [evals/EVAL_REPORT.md](evals/EVAL_REPORT.md)）：

| 评测维度 | 样本规模 | 基线 / 说明 | 实测结果 |
|---|---|---|---|
| 真实 arXiv PDF 章节切分召回率 | **100 篇**（400 核心精读槽位：Abstract/Intro/Method/Conclusion） | 初版单行正则基线 **25.8%**（103/400） | 优化后 **86.8%**（347/400） |
| 真实 arXiv PDF 上下文降噪 | **100 篇**跨学科论文（96 篇双栏，1,661 页） | 剥离 8,679 条参考文献与眉标噪音 | 平均降幅 **18.5%**，峰值 **63.5%** |
| PDF 本地缓存解析延迟 | **100 篇**（1,661 页） | 双栏几何重排 + 章节切分 + 页码锚点 | 均值 **0.108s**，P50 **0.083s**，P95 **0.258s** |
| 引用防幻觉对抗核验 | **300 条**（6 大对抗类 × 50 条，含 12% 长尾难例） | 修复多引用同句串扰前基线 **73.0%**（219/300） | 优化后 **88.0%**（264/300） |
| 工具与输入安全对抗 | **50 条**（4 大攻击面） | arXiv SSRF / 路径穿越 / AST 沙箱逃逸 / URL 注入 | **50/50** 全量拦截 |
| 高并发隔离与 SSE 断线回放 | **50 并发**（1,000 事件） | ContextVar 零串扰 + 快结束回放零丢流 | 串扰 **0** 次，丢流 **0** 条，P95 **51.7ms** |
| 端到端实时论文精读 & 多论文对比 | Live LLM 完整学术流 | 真实 PDF 拉取 + 生成 + 自动引用核验 | 引用溯源率 **100%**（单篇 53 / 对比 74 页码锚点） |
| 后端自动化测试 & 前端静态质量 | `pytest` / `tsc` / `eslint` / Jest | 0 警告门禁 | **24/24 PASS · 0 警告** |

## 安全与工程加固

- **路径穿越与 SSRF 防护** — `backend/utils/path_security.py` 统一校验所有下载/导出/上传/存储/Trace 路径；`paper_service.py` 严格正则校验 arXiv ID 并固定官方 `arxiv.org` 域名、50MB 下载上限与 `%PDF-` 魔数校验。
- **消除命令注入与受限代码沙箱** — `agent_reach_service.py` 移除 `bash -c`，统一改用 `httpx` 与 `subprocess.run(argv, shell=False)`；`code_runner.py` 采用 AST 导入白名单、禁止双下划线属性并在剥离敏感环境变量的临时目录执行。
- **生产级认证与运行态** — `APP_ENV=production` 强制校验强随机 `SECRET_KEY`；FastAPI `lifespan` 启动自动注册 11 个内置工具并回收中断任务；上下文压缩保留原始目标且绝不拆散 `tool_calls` 与 `tool` 消息对。

## 项目结构

```text
├── backend/
│   ├── agents/          # DocumentAgent(双栏学术 PDF 解析)、ReportAgent(3 学术模式)、Search/PPT/Topic
│   ├── api/             # FastAPI 路由（/api/papers/*、/api/agent-loop/*、报告/PPT/历史/日志）
│   ├── core/            # Agent Loop 引擎、ContextVar 工具注册、安全上下文压缩、LLM 故障转移、JWT 认证
│   ├── models/          # Pydantic 模型（ResearchMode/PaperFetch/VerifyCitations）+ PP-OCRv6 模型
│   ├── prompts/         # 单篇精读 / 多论文对比 / 文献综述防幻觉提示词模板
│   ├── services/        # PaperService(arXiv/TTL/熔断)、ReportStorage、ReportService、PPTService(组会模板)
│   ├── tools/           # 11 个内置工具（含 arxiv_tools.py、citation_verifier.py）
│   └── utils/           # path_security.py 路径安全工具
├── frontend/
│   └── src/
│       ├── components/  # MarkdownRenderer、ErrorBoundary、AgentLoopTrace、ToolConfigPanel、AskUserModal、MainLayout
│       ├── hooks/       # 统一响应式 Hook（useResponsive）
│       ├── pages/       # HomePage、ReportPage(论文篮/三模式/BibTeX)、QAPage、PPTPage、HistoryPage、LogPage
│       └── services/    # REST + 可中断轮询 + SSE 解析 + paperAPI
├── evals/               # 自动化评测套件（dataset.json、run_eval.py、EVAL_REPORT.md）
├── tests/               # 24 个后端测试（test_api / test_core / test_security / test_papers）
├── pytest.ini           # pytest 配置
└── start.bat / run.sh / Dockerfile / docker-compose.yml
```

## 快速开始

### 1. 环境准备与配置

```bash
python -m venv venv
# Windows: venv\Scripts\activate  |  Linux/macOS: source venv/bin/activate
pip install -r backend/requirements.txt

cp backend/.env.example backend/.env
# 编辑 backend/.env 填入 OPENAI_API_KEY / OPENAI_BASE_URL / TAVILY_API_KEY
```

### 2. 启动服务

- **Windows 一键启动**：双击或运行 `start.bat`（自动创建 `venv` 并启动后端 `8081` + 前端 `3081`）
- **Linux / macOS**：`bash run.sh start`
- **生产部署（Nginx 同源单端口 + systemd）**：
  - 本地以 `REACT_APP_API_BASE=/ npm run build` 构建静态产物并由 Nginx 托管，将 `/api`、`/health`、`/docs` 及 SSE 流（关闭 `proxy_buffering`）反代至 `127.0.0.1:8081`。

### 3. 测试与评测

```bash
# 后端单元测试、安全测试与 API 集成测试（24 用例）
pytest -v

# 自动化工程评测套件（离线确定性基准 / 含实时 LLM 端到端评测）
python evals/run_eval.py
python evals/run_eval.py --live

# 前端静态校验、单测与生产构建
cd frontend
npx tsc --noEmit
npx eslint src --ext .ts,.tsx --max-warnings 0
npm test -- --watchAll=false
npm run build
```

## 核心 API

| 端点 | 说明 |
|------|------|
| `GET /health` / `GET /api/health` | 结构化健康检查（工具数、LLM/Tavily 配置状态） |
| `GET /api/papers/search` | 检索 arXiv 学术论文库（支持分类/排序/6h TTL 缓存） |
| `POST /api/papers/fetch` | 安全下载 arXiv PDF 并返回双栏章节结构与降噪统计 |
| `POST /api/papers/verify-citations` | 引用溯源防幻觉核验，返回 Grounding Rate 与 BibTeX |
| `POST /api/agent-loop/run` | 启动 Agent Loop 或多论文/PDF 流水线（支持 `research_mode` / `arxiv_ids` / `file_paths`） |
| `GET /api/agent-loop/{id}/stream` | SSE 实时事件流（15s 心跳 + 断线重放缓冲） |
| `POST /api/agent-loop/{id}/interrupt` / `reply` | 即时中断任务 / 回复 `ask_user` 提问 |
| `GET /api/agent-loop/tools` / `traces` | 查询 11 个内置工具列表与执行轨迹 |
| `POST /api/reports/save` / `export` / `GET /api/reports/list` | 报告持久化（含学术元数据/BibTeX）与 MD/Word/PDF 导出 |
| `POST /api/ppt/generate` / `GET /api/ppt/templates` | 生成组会/综述/答辩 PPTX |

## License

MIT
