import React, { useState, useEffect, useRef } from 'react';
import {
  Card,
  Form,
  Input,
  Select,
  Button,
  Upload,
  Space,
  Typography,
  message,
  Spin,
  Row,
  Col,
  Modal,
  Tabs,
  Dropdown,
  Drawer,
  Switch,
  Tag,
  Tooltip,
} from 'antd';
import {
  InboxOutlined,
  FileTextOutlined,
  DownloadOutlined,
  EditOutlined,
  QuestionCircleOutlined,
  FilePptOutlined,
  LayoutOutlined,
  ThunderboltOutlined,
  SettingOutlined,
  StopOutlined,
  CopyOutlined,
} from '@ant-design/icons';
import MarkdownRenderer from '../components/MarkdownRenderer';
import AgentLoopTrace, { TraceStatus } from '../components/AgentLoopTrace';
import AskUserModal from '../components/AskUserModal';
import ToolConfigPanel from '../components/ToolConfigPanel';
import { reportAPI, documentAPI, pptAPI, agentLoopAPI, getBackendBase } from '../services/api';
import { ReportMode, ReportFormat, Report, PPTConfig, CanvasFormat, LoopEvent, ToolInfo } from '../types';
import { copyToClipboard } from '../utils';
import { useLocation, useNavigate } from 'react-router-dom';
import { useResponsive } from '../hooks/useResponsive';

const { Paragraph } = Typography;
const { TextArea } = Input;

const ReportPage: React.FC = () => {
  const { isMobile } = useResponsive();
  const navigate = useNavigate();
  const location = useLocation();
  const [form] = Form.useForm();

  useEffect(() => {
    const initialTopic = (location.state as { initialTopic?: string } | null)?.initialTopic;
    if (initialTopic) {
      form.setFieldsValue({ topic: initialTopic });
    }
  }, [location.state, form]);
  const [loading, setLoading] = useState(false);
  const [report, setReport] = useState<Report | null>(null);
  const [progressStatus, setProgressStatus] = useState('');
  const [modifying, setModifying] = useState(false);
  const [showModify, setShowModify] = useState(false);
  const [editContent, setEditContent] = useState('');
  const [pptLoading, setPptLoading] = useState(false);
  const [showPPTConfig, setShowPPTConfig] = useState(false);
  const [pptConfig, setPptConfig] = useState<PPTConfig>({
    template: 'default',
    style: 'professional',
    canvasFormat: 'ppt169',
    imageGeneration: false,
    imageStyle: 'realistic',
    colorScheme: 'blue',
  });
  const [templates, setTemplates] = useState<{
    layouts: Record<string, { summary?: string; canvas_format?: string; page_count?: number; primary_color?: string }>;
    brands: Record<string, { summary?: string; primary_color?: string }>;
  }>({ layouts: {}, brands: {} });

  // 已上传文件（用于展示与移除）
  const [uploadedFile, setUploadedFile] = useState<{ name: string; path: string } | null>(null);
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
    message.info('已停止报告生成');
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

  // 加载动态模板列表
  useEffect(() => {
    const loadTemplates = async () => {
      try {
        const response = await pptAPI.getTemplates();
        if (response.success && response.data) {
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

  const handleGenerate = async (values: any) => {
    const includeSearch = values.file_path ? includeSearchWithFile : true;

    const requestData: any = {
      ...values,
      format: 'markdown',
      include_search: includeSearch,
    };
    delete requestData.file;
    await executeGenerate(requestData);
  };

  // SSE 与长轮询控制器（用于中断与卸载清理）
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

  // 统一执行生成逻辑（通过 Agent Loop 接口）
  const executeGenerate = async (requestData: any) => {
    // 启动新任务前先中止可能仍在进行的旧流
    abortControllerRef.current?.abort();
    abortControllerRef.current = null;

    setLoading(true);
    setReport(null);
    setTraceEvents([]);
    setTraceStatus('running');
    setCurrentTaskId('');
    const reportContentRef = { current: '' as string };
    const reportSavedRef = { current: false };
    const terminalHandledRef = { current: false };
    const reportMode: ReportMode = requestData.file_path ? 'document' : 'ai';

    const persistReport = (topic: string, content: string) => {
      if (reportSavedRef.current || !content) return;
      reportSavedRef.current = true;
      reportAPI
        .save(topic, content, 'markdown', reportMode)
        .then((res) => {
          if (res.success) {
            if (res.data?.report_id) {
              setReport((prev) => (prev ? { ...prev, id: res.data?.report_id } : prev));
            }
            window.dispatchEvent(new CustomEvent('report-saved'));
          } else {
            reportSavedRef.current = false;
            message.error('报告保存失败');
          }
        })
        .catch((err: any) => {
          reportSavedRef.current = false;
          console.error('保存报告失败:', err);
          message.error('报告保存失败');
        });
    };

    if (requestData.date_range && requestData.date_range.length === 2) {
      requestData.date_range = {
        start: requestData.date_range[0].format('YYYY-MM-DD'),
        end: requestData.date_range[1].format('YYYY-MM-DD'),
      };
    }

    // 构建 agent loop 目标描述
    const workflowHint = '\n\n工作流程：先搜索信息，然后生成报告。对生成的报告质量不满意可以再次搜索并重新生成。满意后使用 write_file 写入文件，写入完成后直接返回报告内容作为最终结果，不要再调用其他工具。';

    let goal: string;
    if (requestData.file_path) {
      // 有文件：走后端文件报告流程，goal 仅用于日志
      goal = `基于文件 ${requestData.file_path} 生成关于"${requestData.topic}"的报告。`;
    } else {
      // 无文件：走搜索流程
      goal = `请搜索并生成关于"${requestData.topic}"的详细报告。${requestData.additional_requirements ? '额外要求：' + requestData.additional_requirements : ''}${workflowHint}`;
    }

    try {
      // 启动 agent loop 任务
      const response = await agentLoopAPI.run({
        goal,
        tool_group: toolGroup,
        model: 'smart',
        max_loops: 6,
        // 文件报告流程专用字段
        file_path: requestData.file_path || undefined,
        include_search: requestData.include_search ?? undefined,
        topic: requestData.file_path ? requestData.topic : undefined,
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
      setProgressStatus('任务已提交，正在处理...');

      // 建立 SSE 连接
      const controller = agentLoopAPI.stream(
        taskId,
        // onStep — 处理每个 agent loop 事件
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
            // 文件报告流水线：明确提示走"解析文档 → 生成报告"分支
            if (event.stage === '文件报告') {
              setProgressStatus('已识别文档，正在走「解析文档 → 生成报告」流程...');
            } else {
              setProgressStatus('任务已启动，正在分析需求...');
            }
          } else if (event.type === 'think_chunk') {
            // LLM 思考中 — 不频繁更新 UI，仅在首次时设置状态
            setProgressStatus((prev) => prev?.includes('思考中') ? prev : 'AI 正在思考分析...');
          } else if (event.type === 'tool_call') {
            // 文件报告流水线：按 stage 展示阶段进度（不走 loop 轮次逻辑）
            if (event.stage) {
              if (event.tool === 'read_file') {
                setProgressStatus(event.tool_output ? '文档解析完成，正在准备生成报告...' : '正在解析文档...');
              } else if (event.tool === 'web_search') {
                setProgressStatus(event.tool_output ? '补充信息搜索完成，正在生成报告...' : '正在搜索补充信息...');
              } else if (event.tool === 'generate_report') {
                if (event.tool_output) {
                  setProgressStatus('报告已生成，正在保存...');
                  reportContentRef.current = event.tool_output;
                  setReport({
                    topic: requestData.topic,
                    content: event.tool_output,
                    mode: reportMode,
                    format: 'markdown',
                    sections: [],
                    created_at: new Date().toISOString(),
                  });
                  persistReport(requestData.topic, event.tool_output);
                } else {
                  setProgressStatus('正在生成报告...');
                }
              }
              return;
            }
            if (event.tool === 'web_search') {
              if (event.tool_output) {
                // 搜索完成 → 展示进度
                setProgressStatus('搜索完成，正在整理结果...');
              } else {
                // 搜索开始
                setProgressStatus('正在搜索相关信息...');
              }
            } else if (event.tool === 'generate_report') {
              if (event.tool_output) {
                // 报告生成完成 → 保存到历史
                setProgressStatus('报告已生成，正在保存...');
                const reportContent = event.tool_output;
                reportContentRef.current = reportContent;
                setReport({
                  topic: requestData.topic,
                  content: reportContent,
                  mode: reportMode,
                  format: 'markdown',
                  sections: [],
                  created_at: new Date().toISOString(),
                });
                persistReport(requestData.topic, reportContent);
              } else {
                // 报告生成开始
                setProgressStatus('正在生成报告...');
              }
            } else if (event.tool === 'write_file') {
              if (event.tool_input?.content) {
                setProgressStatus('报告内容已生成，正在保存...');
                const reportContent = event.tool_input.content;
                reportContentRef.current = reportContent;
                setReport({
                  topic: requestData.topic,
                  content: reportContent,
                  mode: 'ai' as ReportMode,
                  format: 'markdown',
                  sections: [],
                  created_at: new Date().toISOString(),
                });
              } else {
                setProgressStatus('正在写入文件...');
              }
            }
          } else if (event.type === 'observe') {
            // 工具执行完成 — 显示工具结果摘要
            const toolName = event.tool || '';
            if (toolName === 'web_search') {
              setProgressStatus('搜索完成，正在整理结果...');
            } else if (toolName === 'generate_report') {
              setProgressStatus('报告已生成，等待最终整理...');
            } else if (toolName === 'write_file') {
              setProgressStatus('报告已保存，等待最终整理...');
            } else if (toolName) {
              setProgressStatus(`${toolName} 执行完成，继续处理...`);
            }
          } else if (event.type === 'done') {
            terminalHandledRef.current = true;
            // 任务完成 — 优先用 ref（write_file/generate_report 已捕获），兜底用 result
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
              persistReport(requestData.topic, content);
            }
            if (event.status === 'max_loops_reached') {
              setTraceStatus('completed');
              message.warning('已达到处理轮次上限，返回当前结果');
            } else if (event.status === 'interrupted') {
              setTraceStatus('interrupted');
              message.info('已停止报告生成');
            } else if (content) {
              setTraceStatus('completed');
              message.success('报告生成完成！');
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
            message.error(event.content || '报告生成失败');
          }
        },
        // onDone
        () => {
          setLoading(false);
          setProgressStatus('');
          setTraceStatus((prev) => (prev === 'running' ? 'completed' : prev));
          if (!terminalHandledRef.current && reportContentRef.current) {
            persistReport(requestData.topic, reportContentRef.current);
            message.success('报告生成完成！');
          }
        },
        // onError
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
      message.error(err.message || '启动任务失败');
    }
  };

  const handleModify = async (values: any) => {
    if (!report) return;

    modifyAbortRef.current?.abort();
    modifyAbortRef.current = null;
    setModifying(true);
    const modifiedContentRef = { current: '' };

    try {
      // 通过 Agent Loop 接口修改报告
      const goal = `请调用 modify_report 工具根据以下要求修改报告，完成后返回完整修改后的 Markdown 正文：\n${values.modifications}\n\n原报告内容：\n${report.content}`;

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

      const controller = agentLoopAPI.stream(
        taskId,
        // onStep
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
              setReport({
                ...currentReport,
                content: updatedContent,
                sections: [],
              });
              reportAPI
                .save(currentReport.topic, updatedContent, currentReport.format || 'markdown', currentReport.mode || 'ai')
                .then((res) => {
                  if (res.success) {
                    window.dispatchEvent(new CustomEvent('report-saved'));
                  }
                })
                .catch((err) => console.error('保存修改后的报告失败:', err));
              message.success('报告修改成功并已保存！');
              setShowModify(false);
            } else {
              message.warning('未获取到修改后的报告内容');
            }
            setModifying(false);
          } else if (event.type === 'error') {
            setModifying(false);
            message.error(event.content || '报告修改失败');
          }
        },
        // onDone
        () => {
          setModifying(false);
        },
        // onError
        (error: string) => {
          setModifying(false);
          message.error(error || '报告修改失败');
        },
      );

      modifyAbortRef.current = controller;
      message.info('正在修改报告，请稍候...');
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
        // 创建下载链接（使用完整的后端URL）
        const downloadUrl = reportAPI.download(response.data.filename);
        const backendUrl = getBackendBase();
        const link = document.createElement('a');
        link.href = downloadUrl.startsWith('http')
          ? downloadUrl
          : `${backendUrl}${downloadUrl}`;
        link.download = response.data.filename;
        document.body.appendChild(link);
        link.click();
        document.body.removeChild(link);

        message.success(`报告已导出为${format.toUpperCase()}格式`);
      } else {
        message.error(response.error || '导出失败');
      }
    } catch (error) {
      message.error('导出报告时出错，请重试');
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

      if (controller.signal.aborted) {
        return;
      }

      if (response.success && response.data) {
        // 优先使用后端返回的 download_url，并兼容 Windows 反斜杠路径
        const backendUrl = getBackendBase();
        const rawPath = response.data.pptx_path || '';
        const filename = rawPath.split(/[/\\]/).pop() || rawPath;
        const downloadUrl = response.data.download_url || pptAPI.download(filename);
        const link = document.createElement('a');
        link.href = downloadUrl.startsWith('http')
          ? downloadUrl
          : `${backendUrl}${downloadUrl}`;
        link.download = filename || `presentation_${pptConfig.template}_${pptConfig.style}.pptx`;
        document.body.appendChild(link);
        link.click();
        document.body.removeChild(link);

        message.success('PPT 生成成功！');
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
      message.success('报告 Markdown 已复制到剪贴板');
    } else {
      message.error('复制失败，请手动选中复制');
    }
  };

  const handleUpload = async (file: any) => {
    setUploadingFile(true);
    try {
      const response = await documentAPI.upload(file);

      if (response.success && response.data) {
        form.setFieldsValue({ file_path: response.data.file_path });
        setUploadedFile({ name: file.name, path: response.data.file_path });
        message.success('文件上传成功');
      } else {
        message.error(response.error || '文件上传失败');
      }
    } catch (error) {
      message.error('上传文件时出错，请重试');
      console.error(error);
    } finally {
      setUploadingFile(false);
    }

    return false; // 阻止默认上传行为
  };

  // 移除已上传文件：清空 file_path，回到无文件分支
  const handleRemoveFile = () => {
    form.setFieldsValue({ file_path: undefined });
    setUploadedFile(null);
    setIncludeSearchWithFile(false);
  };

  return (
    <div style={{ padding: isMobile ? '4px 0' : '8px 0' }}>
      <Paragraph type="secondary" style={{ marginBottom: isMobile ? 12 : 16 }}>
        输入研究主题或上传本地文档，Agent 将自主完成检索、文档解析与深度报告撰写，并实时展示推理轨迹。
      </Paragraph>

      <Row gutter={isMobile ? 12 : 20}>
        <Col xs={24} md={10}>
          <Card
            title="生成设置"
            style={{ marginBottom: isMobile ? 12 : 0 }}
            extra={
              <Button
                type="text"
                size="small"
                icon={<SettingOutlined />}
                onClick={() => {
                  loadTools();
                  setToolDrawerOpen(true);
                }}
              >
                工具配置
              </Button>
            }
          >
            <Form
              form={form}
              layout="vertical"
              onFinish={handleGenerate}
            >
              <Form.Item
                name="topic"
                label="报告主题"
                rules={[{ required: true, message: '请输入报告主题' }]}
              >
                <Input placeholder="例如：2026 多模态大模型发展趋势与行业应用分析" allowClear />
              </Form.Item>

              <Form.Item
                name="file"
                label="上传参考文档（可选）"
              >
                <Upload.Dragger
                  beforeUpload={handleUpload}
                  maxCount={1}
                  accept=".pdf,.docx,.doc,.txt,.md"
                  showUploadList={false}
                  disabled={uploadingFile}
                  style={{ padding: '10px 8px' }}
                >
                  <p style={{ margin: '0 0 6px', fontSize: 24, color: '#4f46e5' }}>
                    <InboxOutlined />
                  </p>
                  <p style={{ margin: 0, fontSize: 13, color: '#334155' }}>
                    {uploadingFile ? '正在上传文档...' : '点击或拖拽文件到此处上传'}
                  </p>
                  <p style={{ margin: '4px 0 0', fontSize: 12, color: '#94a3b8' }}>
                    支持 PDF / Word / TXT / Markdown，最大 50MB
                  </p>
                </Upload.Dragger>
              </Form.Item>

              {uploadedFile && (
                <div
                  style={{
                    marginTop: -8,
                    marginBottom: 14,
                    padding: '8px 12px',
                    background: '#f0fdf4',
                    border: '1px solid #bbf7d0',
                    borderRadius: 8,
                    fontSize: 13,
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                    <FileTextOutlined style={{ color: '#16a34a' }} />
                    <span style={{ flex: 1, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      {uploadedFile.name}
                    </span>
                    <Button
                      type="link"
                      danger
                      size="small"
                      onClick={handleRemoveFile}
                      style={{ padding: 0, height: 'auto' }}
                    >
                      移除
                    </Button>
                  </div>
                  <div
                    style={{
                      marginTop: 8,
                      paddingTop: 8,
                      borderTop: '1px dashed #bbf7d0',
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      fontSize: 12,
                      color: '#475569',
                    }}
                  >
                    <span>同时结合网络搜索补充最新资料</span>
                    <Switch
                      size="small"
                      checked={includeSearchWithFile}
                      onChange={setIncludeSearchWithFile}
                    />
                  </div>
                </div>
              )}

              {/* 隐藏字段：保存已上传文档的服务端路径，供提交时识别文件报告分支 */}
              <Form.Item name="file_path" hidden>
                <Input />
              </Form.Item>

              <Form.Item
                name="additional_requirements"
                label="额外要求（可选）"
              >
                <TextArea
                  rows={3}
                  placeholder="请输入对报告的额外要求，如：重点关注XX方面、补充对比表格、控制字数等"
                />
              </Form.Item>

              <Form.Item>
                <Space direction="vertical" style={{ width: '100%' }} size={8}>
                  <Button
                    type="primary"
                    htmlType="submit"
                    loading={loading}
                    block
                    size="large"
                  >
                    {loading ? '正在生成报告...' : '生成报告'}
                  </Button>
                  {loading && (
                    <Button
                      danger
                      block
                      icon={<StopOutlined />}
                      onClick={handleStopGenerate}
                    >
                      停止生成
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
              <Space size={8}>
                <span>生成结果</span>
                {report?.content && (
                  <Tag color="geekblue" style={{ margin: 0, fontWeight: 400 }}>
                    约 {report.content.replace(/\s+/g, '').length} 字
                  </Tag>
                )}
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
                      aria-label="复制报告 Markdown"
                    >
                      {isMobile ? '' : '复制'}
                    </Button>
                  </Tooltip>
                  <Tooltip title="修改报告">
                    <Button
                      icon={<EditOutlined />}
                      onClick={() => {
                        setEditContent(report?.content || '');
                        setShowModify(true);
                      }}
                      size={isMobile ? 'small' : 'middle'}
                      aria-label="修改报告"
                    >
                      {isMobile ? '' : '修改'}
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
                  <Tooltip title="生成 PPT">
                    <Button
                      icon={<FilePptOutlined />}
                      onClick={() => setShowPPTConfig(true)}
                      size={isMobile ? 'small' : 'middle'}
                      aria-label="生成 PPT"
                    >
                      {isMobile ? '' : 'PPT'}
                    </Button>
                  </Tooltip>
                  <Tooltip title="基于此报告智能问答">
                    <Button
                      type="primary"
                      icon={<QuestionCircleOutlined />}
                      onClick={handleGoToQA}
                      size={isMobile ? 'small' : 'middle'}
                      aria-label="进入智能问答"
                    >
                      {isMobile ? '' : '问答'}
                    </Button>
                  </Tooltip>
                </Space>
              )
            }
            style={{ minHeight: isMobile ? 360 : 'calc(100vh - 180px)' }}
            styles={{
              body: {
                maxHeight: isMobile ? undefined : 'calc(100vh - 250px)',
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
                  maxLoops={6}
                  totalTokens={traceEvents.reduce((acc, e) => acc + (e.tokens || 0), 0)}
                  onInterrupt={handleStopGenerate}
                />
              </div>
            )}

            {loading ? (
              <div style={{ textAlign: 'center', padding: '32px 0' }}>
                <Spin size="large" />
                <Paragraph style={{ marginTop: 16, fontSize: 15, color: '#475569' }}>
                  {progressStatus || '正在生成报告，请稍候...'}
                </Paragraph>
                <Paragraph style={{ marginTop: 6, fontSize: 13, color: '#94a3b8' }}>
                  可在上方实时查看 Agent 思考与工具调用轨迹，或随时点击「停止生成」
                </Paragraph>
              </div>
            ) : report ? (
              <div>
                <MarkdownRenderer content={report.content} />
              </div>
            ) : (
              <div style={{ textAlign: 'center', padding: '48px 0', color: '#999' }}>
                <FileTextOutlined style={{ fontSize: 64, marginBottom: 16 }} />
                <Paragraph>请在左侧设置生成参数，然后点击"生成报告"按钮</Paragraph>
              </div>
            )}
          </Card>
        </Col>
      </Row>

      {/* 修改报告弹窗 */}
      <Modal
        title="修改报告"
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
                    placeholder="在此直接编辑报告内容..."
                  />
                  <div style={{ marginTop: 12, textAlign: 'right' }}>
                    <Button onClick={() => setShowModify(false)} style={{ marginRight: 8 }}>
                      取消
                    </Button>
                    <Button
                      type="primary"
                      onClick={async () => {
                        if (report) {
                          setReport({ ...report, content: editContent });
                          setShowModify(false);
                          try {
                            const res = await reportAPI.save(
                              report.topic,
                              editContent,
                              report.format || 'markdown',
                              report.mode || 'ai',
                            );
                            if (res.success) {
                              window.dispatchEvent(new CustomEvent('report-saved'));
                              message.success('报告已更新并保存');
                            } else {
                              message.warning('报告已更新，但保存到历史失败');
                            }
                          } catch {
                            message.warning('报告已更新，但保存到历史失败');
                          }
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
              label: 'AI 修改',
              children: (
                <Form layout="vertical" onFinish={handleModify}>
                  <Form.Item
                    name="modifications"
                    label="修改意见"
                    rules={[{ required: true, message: '请输入修改意见' }]}
                  >
                    <TextArea
                      rows={4}
                      placeholder="请描述您希望如何修改报告，例如：&#10;- 补充XX方面的内容&#10;- 调整XX部分的结构&#10;- 增加XX数据支持"
                    />
                  </Form.Item>
                  <Form.Item>
                    <Button
                      type="primary"
                      htmlType="submit"
                      loading={modifying}
                    >
                      提交修改
                    </Button>
                  </Form.Item>
                </Form>
              ),
            },
          ]}
        />
      </Modal>

      {/* PPT 配置模态框 */}
      <Modal
        title="PPT 配置"
        open={showPPTConfig}
        onCancel={() => setShowPPTConfig(false)}
        footer={[
          <Button key="cancel" onClick={() => setShowPPTConfig(false)}>
            取消
          </Button>,
          <Button
            key="generate"
            type="primary"
            loading={pptLoading}
            onClick={handleGeneratePPT}
          >
            生成 PPT
          </Button>,
        ]}
        width={600}
      >
        <Form layout="vertical">
          <Form.Item label="模板">
            <Tabs
              size="small"
              items={[
                {
                  key: 'layouts',
                  label: <span><LayoutOutlined /> 布局模板</span>,
                  children: (
                    <Select
                      style={{ width: '100%' }}
                      value={pptConfig.template}
                      onChange={(value) => setPptConfig({ ...pptConfig, template: value })}
                      placeholder="选择布局模板"
                      optionLabelProp="label"
                    >
                      <Select.Option value="default" label="默认（自由设计）">默认（自由设计）</Select.Option>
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
                {
                  key: 'brands',
                  label: <span><ThunderboltOutlined /> 品牌模板</span>,
                  children: (
                    <Select
                      style={{ width: '100%' }}
                      value={pptConfig.template}
                      onChange={(value) => setPptConfig({ ...pptConfig, template: value })}
                      placeholder="选择品牌模板"
                      optionLabelProp="label"
                    >
                      {Object.entries(templates.brands).map(([key, val]) => (
                        <Select.Option key={key} value={key} label={key}>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                            {val.primary_color && (
                              <span style={{
                                display: 'inline-block', width: 12, height: 12,
                                borderRadius: '50%', background: val.primary_color,
                              }} />
                            )}
                            <div>
                              <div style={{ fontWeight: 500 }}>{key}</div>
                              <div style={{ fontSize: 12, color: '#999' }}>{val.summary || ''}</div>
                            </div>
                          </div>
                        </Select.Option>
                      ))}
                    </Select>
                  ),
                },
              ]}
            />
          </Form.Item>

          <Form.Item label="画布格式">
            <Select
              value={pptConfig.canvasFormat}
              onChange={(value: CanvasFormat) => setPptConfig({ ...pptConfig, canvasFormat: value })}
            >
              <Select.Option value="ppt169">16:9 宽屏</Select.Option>
              <Select.Option value="ppt43">4:3 标准</Select.Option>
              <Select.Option value="xiaohongshu">小红书 (3:4)</Select.Option>
              <Select.Option value="wechat">微信文章头图</Select.Option>
              <Select.Option value="moments">朋友圈 (1:1)</Select.Option>
              <Select.Option value="story">竖屏 (9:16)</Select.Option>
              <Select.Option value="a4">A4 打印</Select.Option>
            </Select>
          </Form.Item>

          <Form.Item label="配色方案">
            <Select
              value={pptConfig.colorScheme}
              onChange={(value) => setPptConfig({ ...pptConfig, colorScheme: value })}
            >
              <Select.Option value="blue">蓝色系</Select.Option>
              <Select.Option value="green">绿色系</Select.Option>
              <Select.Option value="red">红色系</Select.Option>
              <Select.Option value="custom">自定义</Select.Option>
            </Select>
          </Form.Item>

          {pptConfig.colorScheme === 'custom' && (
            <Row gutter={16}>
              <Col span={8}>
                <Form.Item label="主色调">
                  <Input
                    type="color"
                    value={pptConfig.customColors?.primary || '#00529B'}
                    onChange={(e) =>
                      setPptConfig({
                        ...pptConfig,
                        customColors: {
                          ...pptConfig.customColors,
                          primary: e.target.value,
                          secondary: pptConfig.customColors?.secondary || '#0078D7',
                          accent: pptConfig.customColors?.accent || '#FF9800',
                        },
                      })
                    }
                  />
                </Form.Item>
              </Col>
              <Col span={8}>
                <Form.Item label="副色调">
                  <Input
                    type="color"
                    value={pptConfig.customColors?.secondary || '#0078D7'}
                    onChange={(e) =>
                      setPptConfig({
                        ...pptConfig,
                        customColors: {
                          ...pptConfig.customColors,
                          primary: pptConfig.customColors?.primary || '#00529B',
                          secondary: e.target.value,
                          accent: pptConfig.customColors?.accent || '#FF9800',
                        },
                      })
                    }
                  />
                </Form.Item>
              </Col>
              <Col span={8}>
                <Form.Item label="强调色">
                  <Input
                    type="color"
                    value={pptConfig.customColors?.accent || '#FF9800'}
                    onChange={(e) =>
                      setPptConfig({
                        ...pptConfig,
                        customColors: {
                          ...pptConfig.customColors,
                          primary: pptConfig.customColors?.primary || '#00529B',
                          secondary: pptConfig.customColors?.secondary || '#0078D7',
                          accent: e.target.value,
                        },
                      })
                    }
                  />
                </Form.Item>
              </Col>
            </Row>
          )}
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
