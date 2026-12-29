# PaperPilot 自动化工程评测报告（Eval Report）

> 生成时间：`2026-12-29 16:24:51` | 评测脚本：`evals/run_eval.py`

## 核心量化总览

| 评测维度 | 核心指标 | 实测结果 |
|---|---|---|
| 真实 arXiv PDF 结构化降噪 | 平均上下文降噪压缩率（去 References/眉标） | **34.5%** |
| 学术章节切分召回率 | Abstract/Intro/Conclusion 命中率 | **100.0%** |
| 引用防幻觉核验（离线基准） | 幻觉检测与溯源分级准确率 | **5/5 (100%)** |
| 输入安全防护 | arXiv ID 路径穿越 / SSRF 注入拦截率 | **5/5 (100%)** |
| 端到端实时论文精读/对比（Live） | 平均引用溯源真实率（Citation Grounding） | **100.0%** |
| 端到端结构完整度（Live） | 必需章节与对比表覆盖率 | **87.5%** |
| 端到端平均耗时（Live） | 含 PDF 解析、LLM 生成与引用核验 | **84.45s** |

## Track A：真实 arXiv PDF 结构化解析与降噪基准

| arXiv ID | 论文 | 页数 | 原始估算 Token | 去噪后 Token | 降噪率 | 剔除参考文献数 | 耗时 |
|---|---|---:|---:|---:|---:|---:|---:|
| `1706.03762` | Attention Is All You Need (NeurIPS 2017) | 15 | 10,394 | 8,221 | **20.9%** | 365 | 0.31s |
| `2210.03629` | ReAct: Synergizing Reasoning and Acting in Language Models (ICLR 2023) | 33 | 29,014 | 11,311 | **61.0%** | 353 | 0.14s |
| `2305.10601` | Tree of Thoughts: Deliberate Problem Solving with Large Language Models (NeurIPS 2023) | 14 | 14,442 | 11,337 | **21.5%** | 122 | 0.08s |

## Track B：引用溯源防幻觉核验基准

| 用例 ID | 场景 | 状态 | 溯源率 | 未核验数 | 结果 |
|---|---|---|---:|---:|---|
| `cg_01_clean_grounded` | 全部引用均在证据池内且含页码锚点 | `verified` | 100% | 0 | PASS |
| `cg_02_mixed_hallucination` | 混入 1 个未检索过的伪造 arXiv ID | `warning` | 50% | 1 | PASS |
| `cg_03_all_hallucinated` | 全部引用均为模型幻觉编造 ID | `warning` | 0% | 2 | PASS |
| `cg_04_local_pdf_page_anchors` | 本地 PDF 无 arXiv ID 但带页码锚点 | `verified` | 100% | 0 | PASS |
| `cg_05_uncited_draft` | 无任何引用与页码标注的空泛报告 | `uncited` | 0% | 0 | PASS |

## Track D：端到端实时学术流水线评测（Live LLM）

| 用例 | 模式 | 论文 | 调用工具链 | 输出字数 | 溯源率 | 页码锚点数 | 含对比表 | 耗时 |
|---|---|---|---|---:|---:|---:|---|---:|
| `live_01_single_paper` | `single_paper` | `2210.03629` | `fetch_arxiv_paper → generate_report → verify_citations` | 6,568 | **100.0%** | 53 | 是 | 71.38s |
| `live_02_paper_compare` | `paper_compare` | `2210.03629, 2305.10601` | `fetch_arxiv_paper → generate_report → verify_citations` | 5,964 | **100.0%** | 74 | 是 | 97.53s |
