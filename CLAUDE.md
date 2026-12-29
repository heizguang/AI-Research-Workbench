# CLAUDE.md

给 AI 编程助手使用的 **PaperPilot（AI Research Workbench）** 架构与开发指南。

## 架构概览

项目已垂直落地为 **PaperPilot — 学术论文精读、多论文对比与文献综述 AI Agent 工作台**，基于 FastAPI + Python 3.10+ 与 React 18 + TypeScript + Ant Design v5，采用 ReAct Agent Loop 与多论文确定性流水线双路径执行。

### 核心运行时、安全与学术垂类模块

- `backend/main.py`: FastAPI `lifespan` 启动注册 11 个内置工具、回收中断任务、UTF-8 `RotatingFileHandler` 日志、脱敏密钥输出、锚定 CORS 与结构化 `/health`
- `backend/services/paper_service.py`: arXiv Atom XML 解析、严格正则校验防 SSRF/路径穿越、6h TTL 检索缓存、流式 50MB 安全 PDF 缓存下载（`%PDF-` 魔数校验）、标准 BibTeX 生成与 OpenAlex 429 熔断降级
- `backend/agents/document.py`: `DocumentAgent` + `parse_academic_pdf_sync` 双栏 PDF 几何坐标重排、NeurIPS/ICLR 编号换行与 run-in 标题识别、`[P页码]` 锚点注入与 References 降噪统计
- `backend/tools/arxiv_tools.py` & `backend/tools/citation_verifier.py`: `arxiv_search`、`fetch_arxiv_paper`、`verify_citations` 三大垂类工具与 `verify_report_citations()` 引用溯源防幻觉核验器
- `backend/core/agent_loop.py`: ReAct 循环 + 支持多 PDF / 多 arXiv ID 的论文确定性流水线、工具重试、SSE 心跳/回放通道与 Trace 持久化
- `backend/core/tool_registry.py`: 基于 `contextvars.ContextVar` 的并发任务上下文隔离（11 个内置工具）
- `backend/core/context_manager.py`: PaperPilot 学术系统提示词（支持 `single_paper` / `paper_compare` / `literature_review`）与不拆散 `tool_calls/tool` 对的安全上下文压缩
- `backend/prompts/report.py` & `backend/agents/report.py`: 单篇精读、多论文横向对比矩阵、领域文献综述三套防幻觉模板，自动附带 `citation_report` 与 `bibtex`
- `backend/services/ppt_service.py`: 内置 `group_meeting`（组会论文精读）、`survey_talk`（文献综述汇报）、`proposal_defense`（开题与答辩）模板
- `backend/utils/path_security.py` & `backend/tools/code_runner.py` & `backend/core/auth.py`: 路径穿越防护、AST 白名单受限代码沙箱与生产环境强 `SECRET_KEY` 校验

### 前端页面与组件

- `frontend/src/services/api.ts`: 支持 `REACT_APP_API_BASE=/` 同源 Nginx 反代，提供 `paperAPI`（`search` / `fetch` / `verifyCitations`）、SSE `event:` 错误解析与可中断轮询
- `frontend/src/pages/HomePage.tsx`: PaperPilot 首页，自动识别 arXiv ID 分流至单篇精读/多篇对比，内置三模式示例
- `frontend/src/pages/ReportPage.tsx`: 三模式切换、arXiv 在线检索抽屉与双栏结构化解析预览、待读论文篮、多 PDF 上传、引用溯源可信度徽章（Citation Grounding）与一键导出 `.bib`
- `frontend/src/pages/QAPage.tsx`: 论文多轮追问 + 科研快捷追问胶囊 + 历史会话恢复
- `frontend/src/pages/PPTPage.tsx`: 学术组会/综述/答辩 PPT 模板配置与历史报告导入
- `frontend/src/pages/HistoryPage.tsx`: 按学术模式/arXiv ID 筛选、溯源率标签、一键导出 `.bib`、报告预览与 Agent Traces 回溯
- `frontend/src/pages/LogPage.tsx`: 高对比度 `#0f172a` 暗黑终端日志查看器

### 评测与测试

- `evals/build_dataset.py`、`evals/dataset.json`、`evals/run_eval.py`、`evals/EVAL_REPORT.md`: 大规模自动化工程评测套件（100 篇真实 arXiv PDF 基线 vs 优化对照、300 条 6 类引用对抗、50 条 4 类安全对抗、50 并发 ContextVar/SSE 回放压测及 `--live` 端到端实测）
- `tests/`: `test_api.py`、`test_core.py`、`test_security.py`、`test_papers.py`（共 24 个测试，配置在 `pytest.ini`）

## 开发与校验命令

- 后端测试：`pytest -v`（24 passed）
- 工程评测：`python evals/run_eval.py`（或 `--live`）
- 前端校验（`frontend/`）：
  - `npx tsc --noEmit`
  - `npx eslint src --ext .ts,.tsx --max-warnings 0`
  - `npm test -- --watchAll=false`
  - `REACT_APP_API_BASE=/ npm run build`（同源生产构建）
- 约束：保留完整数据流，不截断 LLM 输出；严禁提交 `backend/.env`、`venv/`、`frontend/node_modules/`、`data/papers/*.pdf` 与日志文件。
