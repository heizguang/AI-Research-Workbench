import React, { useState, useEffect, useRef } from 'react';
import {
  Alert,
  Badge,
  Button,
  Card,
  Col,
  Drawer,
  Dropdown,
  Empty,
  Form,
  Input,
  List,
  Modal,
  Row,
  Segmented,
  Select,
  Space,
  Spin,
  Switch,
  Tabs,
  Tag,
  Tooltip,
  Typography,
  Upload,
  message,
} from 'antd';
import {
  BookOutlined,
  CheckCircleOutlined,
  CopyOutlined,
  DeleteOutlined,
  DownloadOutlined,
  EditOutlined,
  ExperimentOutlined,
  FilePptOutlined,
  FileTextOutlined,
  InboxOutlined,
  LayoutOutlined,
  PlusOutlined,
  QuestionCircleOutlined,
  SafetyCertificateOutlined,
  SearchOutlined,
  SettingOutlined,
  StopOutlined,
  ThunderboltOutlined,
  WarningOutlined,
} from '@ant-design/icons';
import MarkdownRenderer from '../components/MarkdownRenderer';
import AgentLoopTrace, { TraceStatus } from '../components/AgentLoopTrace';
import AskUserModal from '../components/AskUserModal';
import ToolConfigPanel from '../components/ToolConfigPanel';
import {
  agentLoopAPI,
  documentAPI,
  getBackendBase,
  paperAPI,
  pptAPI,
  reportAPI,
} from '../services/api';
import {
  ArxivPaper,
  CanvasFormat,
  CitationReport,
  LoopEvent,
  PPTConfig,
  PPTTemplateItem,
  Report,
  ReportFormat,
  ReportMode,
  ResearchMode,
  ToolInfo,
} from '../types';
import { copyToClipboard } from '../utils';
import { useLocation, useNavigate } from 'react-router-dom';
import { useResponsive } from '../hooks/useResponsive';

const { Paragraph, Text } = Typography;
const { TextArea } = Input;

interface LocationNavState {
  initialTopic?: string;
  initialResearchMode?: ResearchMode;
  initialArxivIds?: string[];
}

interface SelectedPaperItem {
  arxiv_id: string;
  title?: string;
  published?: string;
  primary_category?: string;
}

const ARXIV_CATEGORIES = [
  { value: '', label: '全部学科' },
  { value: 'cs.AI', label: 'cs.AI (人工智能)' },
  { value: 'cs.CL', label: 'cs.CL (自然语言处理)' },
  { value: 'cs.LG', label: 'cs.LG (机器学习)' },
  { value: 'cs.CV', label: 'cs.CV (计算机视觉)' },
  { value: 'cs.SE', label: 'cs.SE (软件工程)' },
  { value: 'cs.IR', label: 'cs.IR (信息检索/RAG)' },
];

const MODE_DESCRIPTIONS: Record<ResearchMode, string> = {
  single_paper: '单篇深度精读：输出核心总结、方法架构拆解、实验/消融表、复现要点与局限性分析（带 [P页码] 溯源）。',
  paper_compare: '多论文横向对比：导入 2–5 篇 arXiv 论文或 PDF，自动构建统一维度对比矩阵与工程选型建议。',
  literature_review: '领域文献综述：Agent 自主检索 arXiv 与开源社区，梳理演进脉络、技术分类树、对比表与 BibTeX。',
  general: '通用自主研究模式。',
};

const normalizeIdInput = (raw: string): string[] => {
  const matches = raw.match(/\b\d{4}\.\d{4,5}(?:v\d+)?\b/gi) || [];
  return Array.from(new Set(matches.map((m) => m.replace(/v\d+$/i, ''))));
};

const ReportPage: React.FC = () => {
  const { isMobile } = useResponsive();
  const navigate = useNavigate();
  const location = useLocation();
  const [form] = Form.useForm();

  const [researchMode, setResearchMode] = useState<ResearchMode>('single_paper');
  const [selectedPapers, setSelectedPapers] = useState<SelectedPaperItem[]>([]);
  const [arxivIdInput, setArxivIdInput] = useState('');
  const [arxivDrawerOpen, setArxivDrawerOpen] = useState(false);
  const [arxivQuery, setArxivQuery] = useState('');
  const [arxivCategory, setArxivCategory] = useState('');
  const [arxivSortBy, setArxivSortBy] = useState<'relevance' | 'submittedDate'>('relevance');
  const [arxivSearching, setArxivSearching] = useState(false);
  const [arxivResults, setArxivResults] = useState<ArxivPaper[]>([]);
  const [previewingPaperId, setPreviewingPaperId] = useState<string | null>(null);

  const [loading, setLoading] = useState(false);
  const [report, setReport] = useState<Report | null>(null);
  const [citationReport, setCitationReport] = useState<CitationReport | null>(null);
  const [verifyingCitations, setVerifyingCitations] = useState(false);
  const [citationModalOpen, setCitationModalOpen] = useState(false);

  const [progressStatus, setProgressStatus] = useState('');
  const [modifying, setModifying] = useState(false);
  const [showModify, setShowModify] = useState(false);
  const [editContent, setEditContent] = useState('');
  const [pptLoading, setPptLoading] = useState(false);
  const [showPPTConfig, setShowPPTConfig] = useState(false);
  const [pptConfig, setPptConfig] = useState<PPTConfig>({
    template: 'group_meeting',
    style: 'professional',
    canvasFormat: 'ppt169',
    imageGeneration: false,
    imageStyle: 'realistic',
    colorScheme: 'blue',
  });
  const [templateItems, setTemplateItems] = useState<PPTTemplateItem[]>([]);
  const [templates, setTemplates] = useState<{
    layouts: Record<string, { summary?: string; canvas_format?: string; page_count?: number; primary_color?: string }>;
    brands: Record<string, { summary?: string; primary_color?: string }>;
  }>({ layouts: {}, brands: {} });

  // 支持多份本地论文 PDF/Word 上传
  const [uploadedFiles, setUploadedFiles] = useState<Array<{ name: string; path: string }>>([]);
  const [uploadingFile, setUploadingFile] = useState(false);
  const [includeSearchWithFile, setIncludeSearchWithFile] = useState(false);

  // Agent Loop 实时轨迹、任务控制、工具配置与 AskUser 追问状态
  const [traceEvents, setTraceEvents] = useState<LoopEvent[]>([]);
  const [traceStatus, setTraceStatus] = useState<TraceStatus>('idle');
  const [currentTaskId, setCurrentTaskId] = useState<string>('');
  const [toolGroup, setToolGroup] = useState<string>('full');
  const [availableTools, setAvailableTools] = useState<ToolInfo[]>([]);
  const [toolDrawerOpen, setToolDrawerOpen] = useState(false);
  const [togglingTool, setTogglingTool] = useState<string | null>(null);
  const [askUserState, setAskUserState] = useState<{
    visible: boolean;
    question: string;
    toolCallId: string;
    taskId: string;
  }>({ visible: false, question: '', toolCallId: '', taskId: '' });

  // 接收首页快捷启动状态
  useEffect(() => {
    const navState = (location.state as LocationNavState | null) || null;
    if (!navState) return;
    if (navState.initialResearchMode) {
      setResearchMode(navState.initialResearchMode);
    }
    if (navState.initialTopic) {
      form.setFieldsValue({ topic: navState.initialTopic });
    }
    if (navState.initialArxivIds && navState.initialArxivIds.length > 0) {
      setSelectedPapers(
        navState.initialArxivIds.map((aid) => ({
          arxiv_id: aid.replace(/v\d+$/i, ''),
        })),
      );
    }
  }, [location.state, form]);

  const loadTools = async () => {
    try {
      const res = await agentLoopAPI.getTools();
      if (res.success && res.data?.tools) {
        setAvailableTools(res.data.tools);
      }
    } catch (err) {
      console.error('加载工具列表失败:', err);
    }
  };

  useEffect(() => {
    loadTools();
  }, []);

  useEffect(() => {
    const loadTemplates = async () => {
      try {
        const response = await pptAPI.getTemplates();
        if (response.success && response.data) {
          setTemplateItems(response.data.items || []);
          setTemplates({
            layouts: response.data.layouts || {},
            brands: response.data.brands || {},
          });
        }
      } catch (err) {
        console.error('加载模板失败:', err);
      }
    };
    loadTemplates();
  }, []);

  // SSE 与长轮询控制器
  const abortControllerRef = useRef<AbortController | null>(null);
  const modifyAbortRef = useRef<AbortController | null>(null);
  const pptAbortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    return () => {
      abortControllerRef.current?.abort();
      modifyAbortRef.current?.abort();
      pptAbortRef.current?.abort();
    };
  }, []);

  const handleToggleTool = async (toolName: string) => {
    setTogglingTool(toolName);
    try {
      const res = await agentLoopAPI.toggleTool(toolName);
      if (res.success && res.data) {
        setAvailableTools((prev) =>
          prev.map((t) => (t.name === toolName ? { ...t, enabled: res.data!.enabled } : t)),
        );
        message.success(`工具 ${toolName} 已${res.data.enabled ? '开启' : '关闭'}`);
      }
    } catch {
      message.error(`切换工具 ${toolName} 失败`);
    } finally {
      setTogglingTool(null);
    }
  };

  const handleAddArxivIdDirect = () => {
    const ids = normalizeIdInput(arxivIdInput);
    if (ids.length === 0) {
      message.warning('请输入有效的 arXiv ID 或链接（例如 1706.03762 或 2305.10601）');
      return;
    }
    setSelectedPapers((prev) => {
      const existing = new Set(prev.map((p) => p.arxiv_id));
      const added = ids
        .filter((id) => !existing.has(id))
        .map((id) => ({ arxiv_id: id }));
      const next = [...prev, ...added];
      if (next.length >= 2 && researchMode === 'single_paper') {
        setResearchMode('paper_compare');
      }
      return next;
    });
    if (!form.getFieldValue('topic')) {
      form.setFieldsValue({
        topic: ids.length >= 2 ? `多论文对比: ${ids.join(' vs ')}` : `arXiv:${ids[0]} 深度精读`,
      });
    }
    setArxivIdInput('');
    message.success(`已添加 ${ids.length} 篇 arXiv 论文至待读论文篮`);
  };

  const handleSearchArxiv = async (overrideQuery?: string) => {
    const q = (overrideQuery ?? arxivQuery).trim();
    if (!q) {
      message.warning('请输入检索关键词或 arXiv ID');
      return;
    }
    setArxivSearching(true);
    try {
      const res = await paperAPI.search(q, {
        category: arxivCategory || undefined,
        max_results: 10,
        sort_by: arxivSortBy,
      });
      if (res.success && res.data?.papers) {
        setArxivResults(res.data.papers);
        if (res.data.papers.length === 0) {
          message.info('未找到匹配论文，建议更换英文关键词');
        }
      } else {
        message.error(res.error || 'arXiv 检索失败');
      }
    } catch (err: any) {
      message.error(err?.response?.data?.detail || 'arXiv 检索出错，请稍后重试');
    } finally {
      setArxivSearching(false);
    }
  };

  const handleTogglePaperInCart = (paper: ArxivPaper) => {
    setSelectedPapers((prev) => {
      const exists = prev.some((p) => p.arxiv_id === paper.arxiv_id);
      if (exists) {
        return prev.filter((p) => p.arxiv_id !== paper.arxiv_id);
      }
      const next = [
        ...prev,
        {
          arxiv_id: paper.arxiv_id,
          title: paper.title,
          published: paper.published,
          primary_category: paper.primary_category,
        },
      ];
      if (next.length >= 2 && researchMode === 'single_paper') {
        setResearchMode('paper_compare');
      }
      if (!form.getFieldValue('topic')) {
        form.setFieldsValue({
          topic: next.length === 1 ? `${paper.title} 精读笔记` : `多论文对比: ${next.map((i) => i.arxiv_id).join(' vs ')}`,
        });
      }
      return next;
    });
  };

  const handlePreviewPaperStructure = async (arxivId: string) => {
    setPreviewingPaperId(arxivId);
    try {
      const res = await paperAPI.fetch(arxivId);
      if (res.success && res.data) {
        const d = res.data;
        const pct = ((d.stats?.compression_ratio || 0) * 100).toFixed(1);
        Modal.info({
          title: `arXiv:${arxivId} 双栏结构化解析预览`,
          width: 680,
          content: (
            <div style={{ marginTop: 12 }}>
              <Space wrap size={[6, 6]} style={{ marginBottom: 12 }}>
                <Tag color="blue">{d.page_count} 页</Tag>
                <Tag color={d.is_two_column ? 'purple' : 'default'}>
                  {d.is_two_column ? '双栏坐标已重排' : '单栏版式'}
                </Tag>
                <Tag color="green">降噪压缩 {pct}%</Tag>
                <Tag color="geekblue">剔除约 {d.references_count} 条参考文献</Tag>
              </Space>
              <div style={{ marginBottom: 8 }}>
                <Text strong>识别章节：</Text>
                <Text type="secondary">{d.section_names.join(' / ') || '全文'}</Text>
              </div>
              <pre
                style={{
                  maxHeight: 280,
                  overflow: 'auto',
                  background: '#f8fafc',
                  padding: 12,
                  borderRadius: 8,
                  fontSize: 12,
                  whiteSpace: 'pre-wrap',
                }}
              >
                {d.preview}
              </pre>
            </div>
          ),
        });
      } else {
        message.error(res.error || '解析预览失败');
      }
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '拉取论文 PDF 失败');
    } finally {
      setPreviewingPaperId(null);
    }
  };

  const handleStopGenerate = async () => {
    const tid = currentTaskId;
    abortControllerRef.current?.abort();
    abortControllerRef.current = null;
    if (tid) {
      try {
        await agentLoopAPI.interrupt(tid);
      } catch (err) {
        console.error('发送中断请求失败:', err);
      }
    }
    setLoading(false);
    setTraceStatus('interrupted');
    setProgressStatus('');
    message.info('已停止任务');
  };

  const handleAskUserReply = async (toolCallId: string, answer: string) => {
    if (!askUserState.taskId) return;
    try {
      const res = await agentLoopAPI.reply(askUserState.taskId, toolCallId, answer);
      if (!res.success) {
        message.warning(res.error || '提交回复失败');
      }
    } catch {
      message.error('提交回复出错');
    }
  };

  const handleAskUserSkip = (toolCallId: string) => {
    handleAskUserReply(toolCallId, '跳过，请自行判断');
  };

  const runCitationVerification = async (
    content: string,
    knownIds: string[],
  ): Promise<CitationReport | null> => {
    if (!content) return null;
    setVerifyingCitations(true);
    try {
      const res = await paperAPI.verifyCitations(content, knownIds);
      if (res.success && res.data) {
        setCitationReport(res.data);
        return res.data;
      }
    } catch (err) {
      console.error('引用核验失败:', err);
    } finally {
      setVerifyingCitations(false);
    }
    return null;
  };

  const handleDownloadBibtex = () => {
    if (!citationReport?.bibtex) {
      message.warning('当前报告暂无可导出的 BibTeX 条目');
      return;
    }
    const blob = new Blob([citationReport.bibtex], { type: 'application/x-bibtex;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `paperpilot_refs_${Date.now()}.bib`;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    URL.revokeObjectURL(url);
    message.success('BibTeX (.bib) 已开始下载');
  };

  const handleCopyBibtex = async () => {
    if (!citationReport?.bibtex) return;
    const ok = await copyToClipboard(citationReport.bibtex);
    if (ok) {
      message.success('BibTeX 已复制到剪贴板');
    } else {
      message.error('复制失败');
    }
  };

  const handleGenerate = async (values: any) => {
    const filePaths = uploadedFiles.map((f) => f.path);
    const arxivIds = selectedPapers.map((p) => p.arxiv_id);

    if (researchMode === 'paper_compare' && filePaths.length + arxivIds.length < 2) {
      message.warning('多篇对比模式建议至少选择 2 篇论文（可通过 arXiv 检索或上传 PDF），也可以直接让 Agent 自动检索对比');
    }

    const requestData: any = {
      ...values,
      format: 'markdown',
      research_mode: researchMode,
      file_paths: filePaths,
      arxiv_ids: arxivIds,
      include_search: filePaths.length > 0 || arxivIds.length > 0 ? includeSearchWithFile : true,
    };
    delete requestData.file;
    await executeGenerate(requestData);
  };

  const executeGenerate = async (requestData: any) => {
    abortControllerRef.current?.abort();
    abortControllerRef.current = null;

    setLoading(true);
    setReport(null);
    setCitationReport(null);
    setTraceEvents([]);
    setTraceStatus('running');
    setCurrentTaskId('');

    const reportContentRef = { current: '' as string };
    const reportSavedRef = { current: false };
    const terminalHandledRef = { current: false };

    const activeResearchMode: ResearchMode = requestData.research_mode || 'single_paper';
    const reportMode: ReportMode = activeResearchMode as ReportMode;
    const arxivIds: string[] = requestData.arxiv_ids || [];
    const filePaths: string[] = requestData.file_paths || [];

    const persistReportWithVerification = async (topic: string, content: string) => {
      if (reportSavedRef.current || !content) return;
      reportSavedRef.current = true;
      const verified = await runCitationVerification(content, arxivIds);
      try {
        const res = await reportAPI.save(topic, content, 'markdown', reportMode, {
          research_mode: activeResearchMode,
          paper_ids: verified?.verified_ids?.length ? verified.verified_ids : arxivIds,
          citation_report: verified || undefined,
          bibtex: verified?.bibtex || '',
        });
        if (res.success) {
          if (res.data?.report_id) {
            setReport((prev) => (prev ? { ...prev, id: res.data?.report_id } : prev));
          }
          window.dispatchEvent(new CustomEvent('report-saved'));
        } else {
          reportSavedRef.current = false;
          message.error('报告保存失败');
        }
      } catch (err) {
        reportSavedRef.current = false;
        console.error('保存报告失败:', err);
        message.error('报告保存失败');
      }
    };

    const reqText = requestData.additional_requirements
      ? `\n额外要求：${requestData.additional_requirements}`
      : '';

    let goal: string;
    if (filePaths.length > 0 || (arxivIds.length > 0 && activeResearchMode !== 'literature_review')) {
      goal = `按 ${activeResearchMode} 模式分析论文并生成关于「${requestData.topic}」的结构化报告。${reqText}`;
    } else if (activeResearchMode === 'single_paper') {
      goal = `请使用 arxiv_search 和 fetch_arxiv_paper 工具检索并深度精读关于「${requestData.topic}」的目标论文，输出包含核心总结、痛点贡献、方法架构、实验与消融表、复现要点与局限性的结构化精读笔记，文中标注 [arXiv:ID] 与 [P页码]，最后调用 verify_citations 核验引用后直接返回完整 Markdown 正文。${reqText}`;
    } else if (activeResearchMode === 'paper_compare') {
      goal = `请使用 arxiv_search 与 fetch_arxiv_paper 检索「${requestData.topic}」涉及的 2-4 篇代表论文，输出标准 Markdown 横向对比矩阵（核心问题/方法/数据集与指标/工程开销/局限性）与选型建议，涉及指标提升计算请调用 run_code，最后调用 verify_citations 自检并返回完整正文。${reqText}`;
    } else {
      goal = `请使用 arxiv_search（必要时辅以 fetch_arxiv_paper 和 web_search）围绕「${requestData.topic}」撰写结构严谨的领域文献综述（含研究脉络、技术路线分类、代表论文横向对比表、开放挑战与参考文献），所有引用使用 [arXiv:ID] 标注，输出前调用 verify_citations 核验引用真实率。${reqText}`;
    }

    try {
      const response = await agentLoopAPI.run({
        goal,
        tool_group: toolGroup,
        model: 'smart',
        max_loops: 8,
        research_mode: activeResearchMode,
        file_path: filePaths[0] || undefined,
        file_paths: filePaths.length > 0 ? filePaths : undefined,
        arxiv_ids: arxivIds.length > 0 ? arxivIds : undefined,
        include_search: requestData.include_search ?? undefined,
        topic: requestData.topic,
        additional_requirements: requestData.additional_requirements || undefined,
      });

      if (!response.task_id) {
        setLoading(false);
        setTraceStatus('failed');
        message.error('启动任务失败');
        return;
      }

      const taskId = response.task_id;
      setCurrentTaskId(taskId);
      setProgressStatus('任务已提交，正在初始化 PaperPilot Agent...');

      const controller = agentLoopAPI.stream(
        taskId,
        (event) => {
          setTraceEvents((prev) => [...prev, event]);
          if (event.type === 'ask_user' && event.tool_call_id) {
            setAskUserState({
              visible: true,
              question: event.content || (event.tool_input?.question as string) || '请补充更多信息',
              toolCallId: event.tool_call_id,
              taskId,
            });
            setProgressStatus('等待您的确认回复...');
            return;
          }
          if (event.type === 'start') {
            setProgressStatus(event.content || '论文解析流水线已启动...');
          } else if (event.type === 'think_chunk') {
            setProgressStatus((prev) => (prev?.includes('思考') ? prev : 'PaperPilot 正在深度阅读与推理...'));
          } else if (event.type === 'tool_call') {
            if (event.tool === 'arxiv_search') {
              setProgressStatus(event.tool_output ? 'arXiv 论文检索完成，正在筛选精读...' : '正在检索 arXiv 论文库...');
            } else if (event.tool === 'fetch_arxiv_paper') {
              setProgressStatus(event.tool_output ? event.tool_output : event.content || '正在拉取并解析双栏 PDF...');
            } else if (event.tool === 'verify_citations') {
              setProgressStatus(event.tool_output ? `引用溯源核验完成：${event.tool_output}` : '正在执行引用防幻觉核验...');
            } else if (event.tool === 'read_file') {
              setProgressStatus(event.tool_output ? event.tool_output : '正在执行双栏学术 PDF 解析...');
            } else if (event.tool === 'web_search') {
              setProgressStatus(event.tool_output ? '补充检索完成，正在整合证据...' : '正在搜索开源代码与补充资料...');
            } else if (event.tool === 'generate_report') {
              if (event.tool_output) {
                setProgressStatus('结构化报告已生成，正在核验引用并保存...');
                reportContentRef.current = event.tool_output;
                setReport({
                  topic: requestData.topic,
                  content: event.tool_output,
                  mode: reportMode,
                  format: 'markdown',
                  sections: [],
                  created_at: new Date().toISOString(),
                });
                persistReportWithVerification(requestData.topic, event.tool_output);
              } else {
                setProgressStatus('正在撰写结构化精读/综述报告...');
              }
            } else if (event.tool === 'write_file' && event.tool_input?.content) {
              reportContentRef.current = event.tool_input.content;
              setReport({
                topic: requestData.topic,
                content: event.tool_input.content,
                mode: reportMode,
                format: 'markdown',
                sections: [],
                created_at: new Date().toISOString(),
              });
            }
          } else if (event.type === 'observe') {
            if (event.tool) {
              setProgressStatus(`${event.tool} 执行完成，继续推进...`);
            }
          } else if (event.type === 'done') {
            terminalHandledRef.current = true;
            const content = reportContentRef.current || event.result || '';
            if (content) {
              setReport((prev) => ({
                id: prev?.id,
                topic: requestData.topic,
                content,
                mode: reportMode,
                format: 'markdown',
                sections: [],
                created_at: prev?.created_at || new Date().toISOString(),
              }));
              persistReportWithVerification(requestData.topic, content);
            }
            if (event.status === 'max_loops_reached') {
              setTraceStatus('completed');
              message.warning('已达到推理轮次上限，返回当前结果');
            } else if (event.status === 'interrupted') {
              setTraceStatus('interrupted');
              message.info('已停止任务');
            } else if (content) {
              setTraceStatus('completed');
              message.success('论文精读/综述生成完成！');
            } else {
              setTraceStatus('completed');
            }
            setLoading(false);
            setProgressStatus('');
          } else if (event.type === 'error') {
            terminalHandledRef.current = true;
            setLoading(false);
            setTraceStatus('failed');
            setProgressStatus('');
            message.error(event.content || '任务执行失败');
          }
        },
        () => {
          setLoading(false);
          setProgressStatus('');
          setTraceStatus((prev) => (prev === 'running' ? 'completed' : prev));
          if (!terminalHandledRef.current && reportContentRef.current) {
            persistReportWithVerification(requestData.topic, reportContentRef.current);
            message.success('论文精读/综述生成完成！');
          }
        },
        (error: string) => {
          terminalHandledRef.current = true;
          setLoading(false);
          setTraceStatus('failed');
          setProgressStatus('');
          message.error(error || '流式连接出错');
        },
      );

      abortControllerRef.current = controller;
    } catch (err: any) {
      setLoading(false);
      setTraceStatus('failed');
      setProgressStatus('');
      message.error(err?.response?.data?.detail || err.message || '启动任务失败');
    }
  };

  const handleModify = async (values: any) => {
    if (!report) return;

    modifyAbortRef.current?.abort();
    modifyAbortRef.current = null;
    setModifying(true);
    const modifiedContentRef = { current: '' };

    try {
      const goal = `请调用 modify_report 工具根据以下要求修改这份学术报告，保留 [arXiv:ID] 与 [P页码] 溯源标注，完成后返回完整修改后的 Markdown 正文：\n${values.modifications}\n\n原报告内容：\n${report.content}`;

      const response = await agentLoopAPI.run({
        goal,
        tool_group: 'report',
        model: 'smart',
        max_loops: 10,
      });

      if (!response.task_id) {
        setModifying(false);
        message.error('启动修改任务失败');
        return;
      }

      const taskId = response.task_id;
      const currentReport = report;
      const knownIds = selectedPapers.map((p) => p.arxiv_id);

      const controller = agentLoopAPI.stream(
        taskId,
        (event) => {
          if (event.type === 'tool_call') {
            if (event.tool === 'modify_report' && event.tool_output) {
              modifiedContentRef.current = event.tool_output;
            } else if (event.tool === 'write_file' && event.tool_input?.content) {
              modifiedContentRef.current = event.tool_input.content;
            }
          } else if (event.type === 'done') {
            const updatedContent = modifiedContentRef.current || event.result || '';
            if (updatedContent) {
              setReport({ ...currentReport, content: updatedContent, sections: [] });
              runCitationVerification(updatedContent, knownIds).then((verified) => {
                reportAPI
                  .save(
                    currentReport.topic,
                    updatedContent,
                    currentReport.format || 'markdown',
                    currentReport.mode || researchMode,
                    {
                      research_mode: researchMode,
                      paper_ids: verified?.verified_ids?.length ? verified.verified_ids : knownIds,
                      citation_report: verified || undefined,
                      bibtex: verified?.bibtex || '',
                    },
                  )
                  .then((res) => {
                    if (res.success) {
                      window.dispatchEvent(new CustomEvent('report-saved'));
                    }
                  })
                  .catch((err) => console.error('保存修改后的报告失败:', err));
              });
              message.success('修改成功并已重新核验保存！');
              setShowModify(false);
            } else {
              message.warning('未获取到修改后的内容');
            }
            setModifying(false);
          } else if (event.type === 'error') {
            setModifying(false);
            message.error(event.content || '修改失败');
          }
        },
        () => setModifying(false),
        (error: string) => {
          setModifying(false);
          message.error(error || '修改失败');
        },
      );

      modifyAbortRef.current = controller;
      message.info('正在按意见修订报告，请稍候...');
    } catch (error) {
      message.error('修改报告时出错，请重试');
      console.error(error);
      setModifying(false);
    }
  };

  const handleExport = async (format: ReportFormat) => {
    if (!report) return;
    try {
      const response = await reportAPI.export(report.content, format);
      if (response.success && response.data) {
        const downloadUrl = reportAPI.download(response.data.filename);
        const backendUrl = getBackendBase();
        const link = document.createElement('a');
        link.href = downloadUrl.startsWith('http') ? downloadUrl : `${backendUrl}${downloadUrl}`;
        link.download = response.data.filename;
        document.body.appendChild(link);
        link.click();
        document.body.removeChild(link);
        message.success(`已导出为 ${format.toUpperCase()} 格式`);
      } else {
        message.error(response.error || '导出失败');
      }
    } catch (error) {
      message.error('导出时出错，请重试');
      console.error(error);
    }
  };

  const handleGoToQA = () => {
    if (!report) return;
    navigate('/qa', { state: { reportContent: report.content, reportTopic: report.topic } });
  };

  const handleGeneratePPT = async () => {
    if (!report) return;

    pptAbortRef.current?.abort();
    const controller = new AbortController();
    pptAbortRef.current = controller;
    setPptLoading(true);
    try {
      const response = await pptAPI.generateAndWait(
        {
          report_content: report.content,
          template: pptConfig.template,
          style: pptConfig.style,
          options: {
            canvas_format: pptConfig.canvasFormat,
            color_scheme: pptConfig.colorScheme,
            custom_colors: pptConfig.customColors,
          },
        },
        undefined,
        controller.signal,
      );

      if (controller.signal.aborted) return;

      if (response.success && response.data) {
        const backendUrl = getBackendBase();
        const rawPath = response.data.pptx_path || '';
        const filename = rawPath.split(/[/\\]/).pop() || rawPath;
        const downloadUrl = response.data.download_url || pptAPI.download(filename);
        const link = document.createElement('a');
        link.href = downloadUrl.startsWith('http') ? downloadUrl : `${backendUrl}${downloadUrl}`;
        link.download = filename || `paperpilot_${pptConfig.template}.pptx`;
        document.body.appendChild(link);
        link.click();
        document.body.removeChild(link);
        message.success('组会 PPT 生成成功！');
        setShowPPTConfig(false);
      } else {
        message.error(response.error || 'PPT 生成失败');
      }
    } catch (error) {
      if (!controller.signal.aborted) {
        message.error('生成 PPT 时出错，请重试');
        console.error(error);
      }
    } finally {
      setPptLoading(false);
    }
  };

  const handleCopyReport = async () => {
    if (!report?.content) return;
    const ok = await copyToClipboard(report.content);
    if (ok) {
      message.success('Markdown 已复制到剪贴板');
    } else {
      message.error('复制失败');
    }
  };

  const handleUpload = async (file: any) => {
    setUploadingFile(true);
    try {
      const response = await documentAPI.upload(file);
      if (response.success && response.data) {
        setUploadedFiles((prev) => {
          const next = [...prev, { name: file.name, path: response.data!.file_path }];
          if (next.length + selectedPapers.length >= 2 && researchMode === 'single_paper') {
            setResearchMode('paper_compare');
          }
          return next;
        });
        if (!form.getFieldValue('topic')) {
          form.setFieldsValue({ topic: `${file.name.replace(/\.[^.]+$/, '')} 精读笔记` });
        }
        message.success(`已上传 ${file.name}`);
      } else {
        message.error(response.error || '文件上传失败');
      }
    } catch (error) {
      message.error('上传文件时出错，请重试');
      console.error(error);
    } finally {
      setUploadingFile(false);
    }
    return false;
  };

  const handleRemoveUploadedFile = (path: string) => {
    setUploadedFiles((prev) => prev.filter((item) => item.path !== path));
  };

  const renderCitationBadge = () => {
    if (verifyingCitations) {
      return <Tag color="processing">核验引用中...</Tag>;
    }
    if (!citationReport) return null;
    const pct = Math.round(citationReport.grounding_rate * 100);
    if (citationReport.status === 'verified') {
      return (
        <Tooltip title="点击查看已核验论文与 BibTeX">
          <Tag
            icon={<CheckCircleOutlined />}
            color="success"
            style={{ cursor: 'pointer', margin: 0 }}
            onClick={() => setCitationModalOpen(true)}
          >
            引用溯源 {pct}% ({citationReport.verified_count} 篇 / {citationReport.page_anchors_count} 页码)
          </Tag>
        </Tooltip>
      );
    }
    if (citationReport.status === 'warning') {
      return (
        <Tooltip title="发现未在证据池中的疑似幻觉引用，点击查看详情">
          <Tag
            icon={<WarningOutlined />}
            color="warning"
            style={{ cursor: 'pointer', margin: 0 }}
            onClick={() => setCitationModalOpen(true)}
          >
            溯源 {pct}% · {citationReport.unverified_count} 处待核验
          </Tag>
        </Tooltip>
      );
    }
    return (
      <Tooltip title="点击查看引用核验详情">
        <Tag
          icon={<SafetyCertificateOutlined />}
          color="default"
          style={{ cursor: 'pointer', margin: 0 }}
          onClick={() => setCitationModalOpen(true)}
        >
          无 arXiv/页码标注
        </Tag>
      </Tooltip>
    );
  };

  const hasPaperSources = selectedPapers.length > 0 || uploadedFiles.length > 0;

  return (
    <div style={{ padding: isMobile ? '4px 0' : '8px 0' }}>
      {/* 模式选择栏 */}
      <div
        style={{
          display: 'flex',
          flexWrap: 'wrap',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 12,
          marginBottom: 14,
          padding: '10px 14px',
          background: '#f8fafc',
          border: '1px solid #e2e8f0',
          borderRadius: 10,
        }}
      >
        <Segmented
          value={researchMode}
          onChange={(val) => setResearchMode(val as ResearchMode)}
          options={[
            {
              label: (
                <Space size={4}>
                  <BookOutlined />
                  <span>单篇精读</span>
                </Space>
              ),
              value: 'single_paper',
            },
            {
              label: (
                <Space size={4}>
                  <ExperimentOutlined />
                  <span>多篇对比</span>
                </Space>
              ),
              value: 'paper_compare',
            },
            {
              label: (
                <Space size={4}>
                  <SearchOutlined />
                  <span>文献综述</span>
                </Space>
              ),
              value: 'literature_review',
            },
          ]}
        />
        <Text type="secondary" style={{ fontSize: 12, flex: 1, minWidth: 220 }}>
          {MODE_DESCRIPTIONS[researchMode]}
        </Text>
      </div>

      <Row gutter={isMobile ? 12 : 20}>
        <Col xs={24} md={10}>
          <Card
            title="研究配置与论文篮"
            style={{ marginBottom: isMobile ? 12 : 0 }}
            extra={
              <Space size={4}>
                <Button
                  type="primary"
                  ghost
                  size="small"
                  icon={<SearchOutlined />}
                  onClick={() => setArxivDrawerOpen(true)}
                >
                  检索 arXiv
                </Button>
                <Button
                  type="text"
                  size="small"
                  icon={<SettingOutlined />}
                  onClick={() => {
                    loadTools();
                    setToolDrawerOpen(true);
                  }}
                >
                  工具
                </Button>
              </Space>
            }
          >
            <Form form={form} layout="vertical" onFinish={handleGenerate}>
              <Form.Item
                name="topic"
                label={
                  researchMode === 'single_paper'
                    ? '精读课题 / 论文标题'
                    : researchMode === 'paper_compare'
                      ? '对比研究主题'
                      : '文献综述主题'
                }
                rules={[{ required: true, message: '请输入研究课题或论文标题' }]}
              >
                <Input
                  placeholder={
                    researchMode === 'single_paper'
                      ? '例如：Attention Is All You Need 架构与实验精读'
                      : researchMode === 'paper_compare'
                        ? '例如：ReAct vs Tree of Thoughts Agent 推理框架对比'
                        : '例如：LLM Agent Long-Term Memory and Tool Calling Survey'
                  }
                  allowClear
                />
              </Form.Item>

              {/* arXiv 论文快速添加与待读论文篮 */}
              <Form.Item
                label={
                  <Space size={6}>
                    <span>arXiv 论文篮（可选）</span>
                    <Badge count={selectedPapers.length} color="#4f46e5" size="small" />
                  </Space>
                }
              >
                <Space.Compact style={{ width: '100%' }}>
                  <Input
                    value={arxivIdInput}
                    onChange={(e) => setArxivIdInput(e.target.value)}
                    onPressEnter={(e) => {
                      e.preventDefault();
                      handleAddArxivIdDirect();
                    }}
                    placeholder="粘贴 arXiv ID 或链接，如 1706.03762, 2305.10601"
                  />
                  <Button icon={<PlusOutlined />} onClick={handleAddArxivIdDirect}>
                    加入
                  </Button>
                </Space.Compact>

                {selectedPapers.length > 0 && (
                  <div
                    style={{
                      marginTop: 8,
                      padding: 10,
                      background: '#eef2ff',
                      border: '1px solid #c7d2fe',
                      borderRadius: 8,
                    }}
                  >
                    <div
                      style={{
                        display: 'flex',
                        justifyContent: 'space-between',
                        alignItems: 'center',
                        marginBottom: 6,
                        fontSize: 12,
                        color: '#4338ca',
                      }}
                    >
                      <span>已选 {selectedPapers.length} 篇 arXiv 论文（自动启用双栏结构化解析）</span>
                      <Button
                        type="link"
                        size="small"
                        danger
                        style={{ padding: 0, height: 'auto', fontSize: 12 }}
                        onClick={() => setSelectedPapers([])}
                      >
                        清空
                      </Button>
                    </div>
                    <Space wrap size={[6, 6]}>
                      {selectedPapers.map((p) => (
                        <Tag
                          key={p.arxiv_id}
                          color="geekblue"
                          closable
                          onClose={() =>
                            setSelectedPapers((prev) => prev.filter((item) => item.arxiv_id !== p.arxiv_id))
                          }
                          style={{ margin: 0, maxWidth: '100%' }}
                        >
                          <Tooltip title={p.title || `arXiv:${p.arxiv_id}`}>
                            <span>
                              arXiv:{p.arxiv_id}
                              {p.title ? ` · ${p.title.slice(0, 22)}${p.title.length > 22 ? '…' : ''}` : ''}
                            </span>
                          </Tooltip>
                        </Tag>
                      ))}
                    </Space>
                  </div>
                )}
              </Form.Item>

              {/* 本地多 PDF 上传 */}
              <Form.Item name="file" label="上传本地论文 PDF / 文档（支持多篇）">
                <Upload.Dragger
                  beforeUpload={handleUpload}
                  accept=".pdf,.docx,.doc,.txt,.md"
                  showUploadList={false}
                  disabled={uploadingFile}
                  style={{ padding: '8px 6px' }}
                >
                  <p style={{ margin: '0 0 4px', fontSize: 22, color: '#4f46e5' }}>
                    <InboxOutlined />
                  </p>
                  <p style={{ margin: 0, fontSize: 13, color: '#334155' }}>
                    {uploadingFile ? '正在上传...' : '点击或拖拽上传论文 PDF（可连续添加多篇对比）'}
                  </p>
                  <p style={{ margin: '2px 0 0', fontSize: 12, color: '#94a3b8' }}>
                    自动双栏重排 + 章节切分 + 剔除 References 噪音（最大 50MB）
                  </p>
                </Upload.Dragger>
              </Form.Item>

              {uploadedFiles.length > 0 && (
                <div
                  style={{
                    marginTop: -8,
                    marginBottom: 12,
                    padding: '8px 10px',
                    background: '#f0fdf4',
                    border: '1px solid #bbf7d0',
                    borderRadius: 8,
                    fontSize: 13,
                  }}
                >
                  {uploadedFiles.map((file) => (
                    <div
                      key={file.path}
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        gap: 8,
                        marginBottom: 4,
                      }}
                    >
                      <FileTextOutlined style={{ color: '#16a34a' }} />
                      <span
                        style={{
                          flex: 1,
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                          whiteSpace: 'nowrap',
                        }}
                      >
                        {file.name}
                      </span>
                      <Button
                        type="text"
                        danger
                        size="small"
                        icon={<DeleteOutlined />}
                        aria-label={`移除 ${file.name}`}
                        onClick={() => handleRemoveUploadedFile(file.path)}
                      />
                    </div>
                  ))}
                </div>
              )}

              {hasPaperSources && (
                <div
                  style={{
                    marginBottom: 14,
                    padding: '8px 12px',
                    background: '#f8fafc',
                    border: '1px solid #e2e8f0',
                    borderRadius: 8,
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    fontSize: 12,
                    color: '#475569',
                  }}
                >
                  <span>同时联网补充开源代码 / 社区评测资料</span>
                  <Switch
                    size="small"
                    checked={includeSearchWithFile}
                    onChange={setIncludeSearchWithFile}
                  />
                </div>
              )}

              <Form.Item name="additional_requirements" label="额外分析要求（可选）">
                <TextArea
                  rows={2}
                  placeholder="例如：重点拆解核心公式与显存复杂度、补充与 vLLM/SGLang 的对比表..."
                />
              </Form.Item>

              <Form.Item style={{ marginBottom: 0 }}>
                <Space direction="vertical" style={{ width: '100%' }} size={8}>
                  <Button type="primary" htmlType="submit" loading={loading} block size="large">
                    {loading
                      ? 'PaperPilot 正在深度分析...'
                      : researchMode === 'single_paper'
                        ? '开始单篇论文精读'
                        : researchMode === 'paper_compare'
                          ? '生成多论文横向对比'
                          : '生成领域文献综述'}
                  </Button>
                  {loading && (
                    <Button danger block icon={<StopOutlined />} onClick={handleStopGenerate}>
                      停止任务
                    </Button>
                  )}
                </Space>
              </Form.Item>
            </Form>
          </Card>
        </Col>

        <Col xs={24} md={14}>
          <Card
            title={
              <Space wrap size={8}>
                <span>研究成果</span>
                {report?.content && (
                  <Tag color="geekblue" style={{ margin: 0, fontWeight: 400 }}>
                    约 {report.content.replace(/\s+/g, '').length} 字
                  </Tag>
                )}
                {renderCitationBadge()}
              </Space>
            }
            extra={
              report && (
                <Space wrap size={6}>
                  <Tooltip title="复制 Markdown">
                    <Button
                      icon={<CopyOutlined />}
                      onClick={handleCopyReport}
                      size={isMobile ? 'small' : 'middle'}
                      aria-label="复制 Markdown"
                    >
                      {isMobile ? '' : '复制'}
                    </Button>
                  </Tooltip>
                  {citationReport?.bibtex && (
                    <Tooltip title="下载标准 BibTeX (.bib)">
                      <Button
                        icon={<BookOutlined />}
                        onClick={handleDownloadBibtex}
                        size={isMobile ? 'small' : 'middle'}
                        aria-label="导出 BibTeX"
                      >
                        {isMobile ? '' : 'BibTeX'}
                      </Button>
                    </Tooltip>
                  )}
                  <Tooltip title="修订报告">
                    <Button
                      icon={<EditOutlined />}
                      onClick={() => {
                        setEditContent(report?.content || '');
                        setShowModify(true);
                      }}
                      size={isMobile ? 'small' : 'middle'}
                      aria-label="修订报告"
                    >
                      {isMobile ? '' : '修订'}
                    </Button>
                  </Tooltip>
                  <Dropdown
                    menu={{
                      items: [
                        { key: 'markdown', label: 'Markdown (.md)' },
                        { key: 'word', label: 'Word (.docx)' },
                        { key: 'pdf', label: 'PDF (.pdf)' },
                      ],
                      onClick: ({ key }) => handleExport(key as ReportFormat),
                    }}
                  >
                    <Button
                      icon={<DownloadOutlined />}
                      size={isMobile ? 'small' : 'middle'}
                      aria-label="导出报告"
                    >
                      {isMobile ? '' : '导出 ▾'}
                    </Button>
                  </Dropdown>
                  <Tooltip title="生成组会 PPT">
                    <Button
                      icon={<FilePptOutlined />}
                      onClick={() => setShowPPTConfig(true)}
                      size={isMobile ? 'small' : 'middle'}
                      aria-label="生成组会 PPT"
                    >
                      {isMobile ? '' : '组会 PPT'}
                    </Button>
                  </Tooltip>
                  <Tooltip title="进入论文深度追问">
                    <Button
                      type="primary"
                      icon={<QuestionCircleOutlined />}
                      onClick={handleGoToQA}
                      size={isMobile ? 'small' : 'middle'}
                      aria-label="进入论文追问"
                    >
                      {isMobile ? '' : '追问'}
                    </Button>
                  </Tooltip>
                </Space>
              )
            }
            style={{ minHeight: isMobile ? 360 : 'calc(100vh - 220px)' }}
            styles={{
              body: {
                maxHeight: isMobile ? undefined : 'calc(100vh - 290px)',
                overflowY: isMobile ? 'visible' : 'auto',
              },
            }}
          >
            {traceEvents.length > 0 && (
              <div style={{ marginBottom: 16 }}>
                <AgentLoopTrace
                  events={traceEvents}
                  status={traceStatus}
                  totalLoops={Math.max(...traceEvents.map((e) => e.loop || 0), 0)}
                  maxLoops={8}
                  totalTokens={traceEvents.reduce((acc, e) => acc + (e.tokens || 0), 0)}
                  onInterrupt={handleStopGenerate}
                />
              </div>
            )}

            {citationReport?.status === 'warning' && citationReport.warnings.length > 0 && (
              <Alert
                type="warning"
                showIcon
                style={{ marginBottom: 14 }}
                message="引用防幻觉核验告警"
                description={citationReport.warnings.join('；')}
                action={
                  <Button size="small" onClick={() => setCitationModalOpen(true)}>
                    核验详情
                  </Button>
                }
              />
            )}

            {loading ? (
              <div style={{ textAlign: 'center', padding: '32px 0' }}>
                <Spin size="large" />
                <Paragraph style={{ marginTop: 16, fontSize: 15, color: '#475569' }}>
                  {progressStatus || 'PaperPilot 正在执行学术解析与撰写...'}
                </Paragraph>
                <Paragraph style={{ marginTop: 6, fontSize: 13, color: '#94a3b8' }}>
                  可在上方实时查看 arXiv 检索、双栏 PDF 降噪与引用核验轨迹
                </Paragraph>
              </div>
            ) : report ? (
              <MarkdownRenderer content={report.content} />
            ) : (
              <div style={{ textAlign: 'center', padding: '48px 0', color: '#94a3b8' }}>
                <BookOutlined style={{ fontSize: 56, marginBottom: 14, color: '#cbd5e1' }} />
                <Paragraph style={{ color: '#64748b' }}>
                  在左侧粘贴 arXiv ID、检索加入论文篮或上传 PDF，点击按钮即可开始学术精读与综述
                </Paragraph>
              </div>
            )}
          </Card>
        </Col>
      </Row>

      {/* arXiv 在线检索与加购抽屉 */}
      <Drawer
        title="检索 arXiv 学术论文库"
        placement="right"
        width={isMobile ? '96vw' : 620}
        open={arxivDrawerOpen}
        onClose={() => setArxivDrawerOpen(false)}
        extra={
          <Tag color="geekblue">已选 {selectedPapers.length} 篇</Tag>
        }
      >
        <Space direction="vertical" style={{ width: '100%' }} size={12}>
          <Input.Search
            value={arxivQuery}
            onChange={(e) => setArxivQuery(e.target.value)}
            onSearch={(val) => handleSearchArxiv(val)}
            placeholder="输入英文关键词（如 LLM Agent Memory）或 arXiv ID"
            enterButton="检索"
            loading={arxivSearching}
            allowClear
          />
          <Space wrap style={{ width: '100%' }}>
            <Select
              style={{ width: 190 }}
              value={arxivCategory}
              onChange={setArxivCategory}
              options={ARXIV_CATEGORIES}
            />
            <Select
              style={{ width: 150 }}
              value={arxivSortBy}
              onChange={(val) => setArxivSortBy(val)}
              options={[
                { value: 'relevance', label: '按相关性排序' },
                { value: 'submittedDate', label: '按最新提交' },
              ]}
            />
          </Space>

          {arxivResults.length === 0 && !arxivSearching ? (
            <Empty description="输入关键词检索 arXiv 论文，点击即可加入待读论文篮" />
          ) : (
            <List
              loading={arxivSearching}
              dataSource={arxivResults}
              renderItem={(paper) => {
                const inCart = selectedPapers.some((p) => p.arxiv_id === paper.arxiv_id);
                return (
                  <List.Item
                    style={{
                      display: 'block',
                      padding: 12,
                      marginBottom: 10,
                      borderRadius: 10,
                      border: inCart ? '1px solid #4f46e5' : '1px solid #e2e8f0',
                      background: inCart ? '#eef2ff' : '#ffffff',
                    }}
                  >
                    <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8, alignItems: 'flex-start' }}>
                      <div style={{ flex: 1 }}>
                        <Space size={6} wrap style={{ marginBottom: 4 }}>
                          <Tag color="geekblue" style={{ margin: 0 }}>arXiv:{paper.arxiv_id}</Tag>
                          {paper.primary_category && <Tag style={{ margin: 0 }}>{paper.primary_category}</Tag>}
                          <Text type="secondary" style={{ fontSize: 12 }}>{paper.published}</Text>
                        </Space>
                        <div style={{ fontWeight: 600, fontSize: 14, color: '#0f172a', marginBottom: 4 }}>
                          <a href={paper.abs_url} target="_blank" rel="noreferrer" style={{ color: '#0f172a' }}>
                            {paper.title}
                          </a>
                        </div>
                        <Text type="secondary" style={{ fontSize: 12, display: 'block', marginBottom: 6 }}>
                          {paper.authors.slice(0, 4).join(', ')}
                          {paper.authors.length > 4 ? ' et al.' : ''}
                        </Text>
                        <Paragraph
                          ellipsis={{ rows: 2, expandable: true, symbol: '展开' }}
                          style={{ fontSize: 12, color: '#475569', marginBottom: 8 }}
                        >
                          {paper.summary}
                        </Paragraph>
                      </div>
                    </div>
                    <Space size={8}>
                      <Button
                        size="small"
                        type={inCart ? 'default' : 'primary'}
                        onClick={() => handleTogglePaperInCart(paper)}
                      >
                        {inCart ? '移出论文篮' : '+ 加入论文篮'}
                      </Button>
                      <Button
                        size="small"
                        loading={previewingPaperId === paper.arxiv_id}
                        onClick={() => handlePreviewPaperStructure(paper.arxiv_id)}
                      >
                        双栏解析预览
                      </Button>
                    </Space>
                  </List.Item>
                );
              }}
            />
          )}
        </Space>
      </Drawer>

      {/* 引用溯源核验与 BibTeX 弹窗 */}
      <Modal
        title="引用溯源防幻觉核验报告（Citation Grounding）"
        open={citationModalOpen}
        onCancel={() => setCitationModalOpen(false)}
        width={720}
        footer={[
          <Button key="copy" icon={<CopyOutlined />} onClick={handleCopyBibtex} disabled={!citationReport?.bibtex}>
            复制 BibTeX
          </Button>,
          <Button key="dl" type="primary" icon={<DownloadOutlined />} onClick={handleDownloadBibtex} disabled={!citationReport?.bibtex}>
            下载 .bib 文件
          </Button>,
        ]}
      >
        {citationReport && (
          <Space direction="vertical" style={{ width: '100%' }} size={12}>
            <Space wrap>
              <Tag color={citationReport.status === 'verified' ? 'success' : citationReport.status === 'warning' ? 'warning' : 'default'}>
                溯源真实率：{Math.round(citationReport.grounding_rate * 100)}%
              </Tag>
              <Tag color="blue">已核验 arXiv 引用：{citationReport.verified_count}</Tag>
              <Tag color="purple">页码定位锚点 [P]：{citationReport.page_anchors_count}</Tag>
              {citationReport.unverified_count > 0 && (
                <Tag color="error">疑似未核验：{citationReport.unverified_count}</Tag>
              )}
            </Space>

            {citationReport.warnings.length > 0 && (
              <Alert type="warning" showIcon message={citationReport.warnings.join('；')} />
            )}

            {citationReport.verified_papers.length > 0 && (
              <div>
                <Text strong>已核验论文证据池：</Text>
                <List
                  size="small"
                  style={{ marginTop: 6 }}
                  dataSource={citationReport.verified_papers}
                  renderItem={(item) => (
                    <List.Item>
                      <a href={item.abs_url} target="_blank" rel="noreferrer">
                        [arXiv:{item.arxiv_id}] {item.title}
                      </a>
                      <Text type="secondary" style={{ fontSize: 12 }}>{item.published}</Text>
                    </List.Item>
                  )}
                />
              </div>
            )}

            {citationReport.bibtex && (
              <div>
                <Text strong>标准 BibTeX（可直接导入 Zotero / Overleaf）：</Text>
                <pre
                  style={{
                    marginTop: 6,
                    maxHeight: 240,
                    overflow: 'auto',
                    background: '#0f172a',
                    color: '#e2e8f0',
                    padding: 12,
                    borderRadius: 8,
                    fontSize: 12,
                  }}
                >
                  {citationReport.bibtex}
                </pre>
              </div>
            )}
          </Space>
        )}
      </Modal>

      {/* 修改报告弹窗 */}
      <Modal
        title="修订报告"
        open={showModify}
        onCancel={() => setShowModify(false)}
        footer={null}
        width={900}
        destroyOnClose
      >
        <Tabs
          defaultActiveKey="edit"
          items={[
            {
              key: 'edit',
              label: '直接编辑',
              children: (
                <>
                  <TextArea
                    value={editContent}
                    onChange={(e) => setEditContent(e.target.value)}
                    rows={20}
                    style={{ fontFamily: 'monospace', fontSize: 13 }}
                    placeholder="在此直接编辑 Markdown 正文..."
                  />
                  <div style={{ marginTop: 12, textAlign: 'right' }}>
                    <Button onClick={() => setShowModify(false)} style={{ marginRight: 8 }}>
                      取消
                    </Button>
                    <Button
                      type="primary"
                      onClick={async () => {
                        if (!report) return;
                        setReport({ ...report, content: editContent });
                        setShowModify(false);
                        const verified = await runCitationVerification(
                          editContent,
                          selectedPapers.map((p) => p.arxiv_id),
                        );
                        try {
                          const res = await reportAPI.save(
                            report.topic,
                            editContent,
                            report.format || 'markdown',
                            report.mode || researchMode,
                            {
                              research_mode: researchMode,
                              paper_ids: selectedPapers.map((p) => p.arxiv_id),
                              citation_report: verified || undefined,
                              bibtex: verified?.bibtex || '',
                            },
                          );
                          if (res.success) {
                            window.dispatchEvent(new CustomEvent('report-saved'));
                            message.success('已保存修改并刷新引用核验');
                          } else {
                            message.warning('内容已更新，但保存到归档失败');
                          }
                        } catch {
                          message.warning('内容已更新，但保存到归档失败');
                        }
                      }}
                    >
                      保存修改
                    </Button>
                  </div>
                </>
              ),
            },
            {
              key: 'ai',
              label: 'AI 定向修订',
              children: (
                <Form layout="vertical" onFinish={handleModify}>
                  <Form.Item
                    name="modifications"
                    label="修订意见"
                    rules={[{ required: true, message: '请输入修订意见' }]}
                  >
                    <TextArea
                      rows={4}
                      placeholder="例如：补充消融实验指标对比表、精简背景介绍、加强工程复现与显存占用分析..."
                    />
                  </Form.Item>
                  <Form.Item>
                    <Button type="primary" htmlType="submit" loading={modifying}>
                      提交修订
                    </Button>
                  </Form.Item>
                </Form>
              ),
            },
          ]}
        />
      </Modal>

      {/* 组会 PPT 配置弹窗 */}
      <Modal
        title="一键生成组会 / 汇报 PPT"
        open={showPPTConfig}
        onCancel={() => setShowPPTConfig(false)}
        footer={[
          <Button key="cancel" onClick={() => setShowPPTConfig(false)}>
            取消
          </Button>,
          <Button key="generate" type="primary" loading={pptLoading} onClick={handleGeneratePPT}>
            生成 PPT
          </Button>,
        ]}
        width={600}
      >
        <Form layout="vertical">
          <Form.Item label="学术 / 汇报模板">
            <Tabs
              size="small"
              items={[
                {
                  key: 'academic',
                  label: <span><LayoutOutlined /> 学术与标准模板</span>,
                  children: (
                    <Select
                      style={{ width: '100%' }}
                      value={pptConfig.template}
                      onChange={(value) => setPptConfig({ ...pptConfig, template: value })}
                      optionLabelProp="label"
                    >
                      {(templateItems.length > 0
                        ? templateItems
                        : [
                            { id: 'group_meeting', name: '组会论文精读', description: '动机 → 方法 → 实验与消融 → 启发讨论' },
                            { id: 'survey_talk', name: '文献综述汇报', description: '脉络 → 技术分类 → 对比表 → 开放挑战' },
                            { id: 'proposal_defense', name: '开题与答辩汇报', description: '背景 → 技术路线 → 实验规划 → 预期成果' },
                          ]
                      ).map((tpl) => {
                        const val = tpl.id || tpl.name;
                        return (
                          <Select.Option key={val} value={val} label={tpl.name}>
                            <div>
                              <div style={{ fontWeight: 500 }}>{tpl.name}</div>
                              <div style={{ fontSize: 12, color: '#64748b' }}>{tpl.description}</div>
                            </div>
                          </Select.Option>
                        );
                      })}
                      {Object.entries(templates.layouts).map(([key, val]) => (
                        <Select.Option key={key} value={key} label={key}>
                          <div>
                            <div style={{ fontWeight: 500 }}>{key}</div>
                            <div style={{ fontSize: 12, color: '#999' }}>{val.summary || ''}</div>
                          </div>
                        </Select.Option>
                      ))}
                    </Select>
                  ),
                },
                ...(Object.keys(templates.brands).length > 0
                  ? [
                      {
                        key: 'brands',
                        label: <span><ThunderboltOutlined /> 品牌模板</span>,
                        children: (
                          <Select
                            style={{ width: '100%' }}
                            value={pptConfig.template}
                            onChange={(value) => setPptConfig({ ...pptConfig, template: value })}
                          >
                            {Object.entries(templates.brands).map(([key, val]) => (
                              <Select.Option key={key} value={key}>
                                {key} {val.summary ? `- ${val.summary}` : ''}
                              </Select.Option>
                            ))}
                          </Select>
                        ),
                      },
                    ]
                  : []),
              ]}
            />
          </Form.Item>

          <Form.Item label="画布比例">
            <Select
              value={pptConfig.canvasFormat}
              onChange={(value: CanvasFormat) => setPptConfig({ ...pptConfig, canvasFormat: value })}
            >
              <Select.Option value="ppt169">16:9 宽屏（组会推荐）</Select.Option>
              <Select.Option value="ppt43">4:3 标准</Select.Option>
              <Select.Option value="a4">A4 打印版</Select.Option>
            </Select>
          </Form.Item>

          <Form.Item label="配色方案">
            <Select
              value={pptConfig.colorScheme}
              onChange={(value) => setPptConfig({ ...pptConfig, colorScheme: value })}
            >
              <Select.Option value="blue">学术深蓝</Select.Option>
              <Select.Option value="green">清雅墨绿</Select.Option>
              <Select.Option value="red">答辩砖红</Select.Option>
            </Select>
          </Form.Item>
        </Form>
      </Modal>

      <Drawer
        title="Agent 工具配置"
        placement="right"
        width={isMobile ? '90vw' : 400}
        open={toolDrawerOpen}
        onClose={() => setToolDrawerOpen(false)}
      >
        <ToolConfigPanel
          tools={availableTools}
          selectedGroup={toolGroup}
          onGroupChange={setToolGroup}
          onToggleTool={handleToggleTool}
          togglingTool={togglingTool}
        />
      </Drawer>

      <AskUserModal
        visible={askUserState.visible}
        question={askUserState.question}
        toolCallId={askUserState.toolCallId}
        taskId={askUserState.taskId}
        onReply={handleAskUserReply}
        onSkip={handleAskUserSkip}
        onClose={() => setAskUserState((prev) => ({ ...prev, visible: false }))}
      />
    </div>
  );
};

export default ReportPage;
