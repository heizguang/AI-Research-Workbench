import React, { useEffect, useMemo, useState } from 'react';
import {
  Button,
  Card,
  Collapse,
  Drawer,
  Dropdown,
  Empty,
  Input,
  List,
  Modal,
  Popconfirm,
  Radio,
  Segmented,
  Skeleton,
  Space,
  Spin,
  Tabs,
  Tag,
  Typography,
  message,
} from 'antd';
import {
  BookOutlined,
  CopyOutlined,
  DeleteOutlined,
  DownloadOutlined,
  EllipsisOutlined,
  EyeOutlined,
  FileTextOutlined,
  HistoryOutlined,
  MessageOutlined,
  NodeIndexOutlined,
  QuestionCircleOutlined,
  ReloadOutlined,
  SearchOutlined,
} from '@ant-design/icons';
import { agentLoopAPI, historyAPI, memoryAPI, reportAPI } from '../services/api';
import { ConversationMessage, QAHistoryItem, TraceSummary } from '../types';
import { useNavigate } from 'react-router-dom';
import { useResponsive } from '../hooks/useResponsive';
import MarkdownRenderer from '../components/MarkdownRenderer';
import { copyToClipboard, formatShanghaiDateTime, stripMarkdown } from '../utils';

const { Paragraph, Text } = Typography;
const { Search } = Input;

const MODE_LABELS: Record<string, { label: string; color: string }> = {
  single_paper: { label: '单篇精读', color: 'blue' },
  paper_compare: { label: '多篇对比', color: 'purple' },
  literature_review: { label: '文献综述', color: 'cyan' },
  ai: { label: 'AI 调研', color: 'geekblue' },
  document: { label: '文档分析', color: 'geekblue' },
  search: { label: '网络搜索', color: 'blue' },
};

const FORMAT_LABELS: Record<string, string> = {
  markdown: 'Markdown',
  word: 'Word',
  pdf: 'PDF',
};

const TRACE_STATUS_COLORS: Record<string, string> = {
  completed: 'success',
  interrupted: 'warning',
  failed: 'error',
  llm_error: 'error',
  max_loops_reached: 'warning',
  token_exhausted: 'warning',
};

const HistoryPage: React.FC = () => {
  const { isMobile } = useResponsive();
  const navigate = useNavigate();
  const [historyLoading, setHistoryLoading] = useState(true);
  const [reportsLoading, setReportsLoading] = useState(true);
  const [memoryLoading, setMemoryLoading] = useState(false);
  const [tracesLoading, setTracesLoading] = useState(true);
  const [conversations, setConversations] = useState<ConversationMessage[]>([]);
  const [qaHistory, setQaHistory] = useState<QAHistoryItem[]>([]);
  const [reports, setReports] = useState<any[]>([]);
  const [traces, setTraces] = useState<TraceSummary[]>([]);
  const [reportFilter, setReportFilter] = useState('');
  const [modeFilter, setModeFilter] = useState<string>('all');
  const [qaFilter, setQaFilter] = useState('');
  const [searchQuery, setSearchQuery] = useState('');
  const [searchResults, setSearchResults] = useState<any[]>([]);
  const [activeTab, setActiveTab] = useState('reports');

  // 报告预览抽屉
  const [previewOpen, setPreviewOpen] = useState(false);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewReport, setPreviewReport] = useState<any>(null);

  // 执行轨迹详情抽屉
  const [traceDrawerOpen, setTraceDrawerOpen] = useState(false);
  const [traceDetailLoading, setTraceDetailLoading] = useState(false);
  const [traceDetail, setTraceDetail] = useState<any>(null);

  // 报告下载弹窗
  const [downloadModalVisible, setDownloadModalVisible] = useState(false);
  const [downloadFormat, setDownloadFormat] = useState('markdown');
  const [downloading, setDownloading] = useState(false);
  const [currentReport, setCurrentReport] = useState<any>(null);

  const loadHistory = async () => {
    setHistoryLoading(true);
    try {
      const response = await historyAPI.getHistory(100);
      if (response.success && response.data) {
        setConversations(response.data.conversations || []);
        setQaHistory(response.data.qa_history || []);
      }
    } catch (error) {
      console.error('加载历史记录失败:', error);
    } finally {
      setHistoryLoading(false);
    }
  };

  const loadReports = async () => {
    setReportsLoading(true);
    try {
      const response = await reportAPI.list(50, 0);
      if (response.success && response.data) {
        setReports(response.data);
      }
    } catch (error) {
      console.error('加载报告列表失败:', error);
    } finally {
      setReportsLoading(false);
    }
  };

  const loadTraces = async () => {
    setTracesLoading(true);
    try {
      const response = await agentLoopAPI.listTraces();
      if (response.success && response.data?.traces) {
        setTraces(response.data.traces);
      }
    } catch (error) {
      console.error('加载执行轨迹失败:', error);
    } finally {
      setTracesLoading(false);
    }
  };

  useEffect(() => {
    loadHistory();
    loadReports();
    loadTraces();

    const handleReportSaved = () => {
      loadReports();
      loadTraces();
    };
    window.addEventListener('report-saved', handleReportSaved);
    return () => window.removeEventListener('report-saved', handleReportSaved);
  }, []);

  const handleSearchMemory = async (query: string) => {
    if (!query.trim()) {
      message.warning('请输入搜索关键词');
      return;
    }

    setMemoryLoading(true);
    try {
      const response = await memoryAPI.search(query, 10);
      if (response.success && response.data) {
        setSearchResults(response.data);
        message.success(`找到 ${response.data.length} 条相关记忆`);
      }
    } catch (error) {
      console.error('搜索记忆失败:', error);
      message.error('搜索记忆失败');
    } finally {
      setMemoryLoading(false);
    }
  };

  const handlePreviewReport = async (report: any) => {
    setPreviewOpen(true);
    setPreviewLoading(true);
    setPreviewReport({ ...report, content: '' });
    try {
      const response = await reportAPI.get(report.id);
      if (response.success && response.data) {
        setPreviewReport(response.data);
      } else {
        message.error('加载报告详情失败');
      }
    } catch {
      message.error('加载报告详情失败');
    } finally {
      setPreviewLoading(false);
    }
  };

  const handleInspectTrace = async (traceId: string) => {
    setTraceDrawerOpen(true);
    setTraceDetailLoading(true);
    setTraceDetail(null);
    try {
      const res = await agentLoopAPI.getTrace(traceId);
      if (res.success && res.data) {
        setTraceDetail(res.data);
      } else {
        message.error('读取轨迹详情失败');
      }
    } catch {
      message.error('读取轨迹详情失败');
    } finally {
      setTraceDetailLoading(false);
    }
  };

  const handleDeleteReport = async (reportId: string) => {
    try {
      await reportAPI.delete(reportId);
      message.success('报告已删除');
      if (previewReport?.id === reportId) {
        setPreviewOpen(false);
      }
      loadReports();
    } catch {
      message.error('删除失败');
    }
  };

  const handleDeleteQA = async (qaId: string) => {
    try {
      await historyAPI.deleteQAHistory(qaId);
      message.success('问答记录已删除');
      loadHistory();
    } catch {
      message.error('删除问答记录失败');
    }
  };

  const handleDeleteTrace = async (traceId: string) => {
    try {
      await agentLoopAPI.deleteTrace(traceId);
      message.success('执行轨迹已删除');
      if (traceDetail?.trace_id === traceId) {
        setTraceDrawerOpen(false);
      }
      loadTraces();
    } catch {
      message.error('删除执行轨迹失败');
    }
  };

  const handleImportToQA = async (report: any) => {
    try {
      const content = report.content || (await reportAPI.get(report.id)).data?.content;
      if (content) {
        navigate('/qa', { state: { reportContent: content, reportTopic: report.topic } });
      } else {
        message.error('获取报告内容失败');
      }
    } catch {
      message.error('获取报告内容失败');
    }
  };

  const handleDownloadReport = (report: any) => {
    setCurrentReport(report);
    setDownloadFormat('markdown');
    setDownloadModalVisible(true);
  };

  const handleConfirmDownload = async () => {
    if (!currentReport) return;
    setDownloading(true);
    try {
      const content =
        currentReport.content || (await reportAPI.get(currentReport.id)).data?.content;
      if (!content) {
        message.error('获取报告内容失败');
        return;
      }
      const exportRes = await reportAPI.export(
        content,
        downloadFormat,
        currentReport.topic || 'report',
      );
      if (!exportRes.success || !exportRes.data) {
        message.error('导出失败');
        return;
      }
      await reportAPI.downloadBlob(exportRes.data.filename);
      message.success('下载成功');
      setDownloadModalVisible(false);
    } catch {
      message.error('下载失败');
    } finally {
      setDownloading(false);
    }
  };

  const formatTime = (timestamp?: string) => formatShanghaiDateTime(timestamp);

  const handleExportBibtexFromArchive = async (report: any) => {
    try {
      const full = report.metadata ? report : (await reportAPI.get(report.id)).data;
      const bibtex = full?.metadata?.bibtex || full?.metadata?.citation_report?.bibtex || '';
      if (!bibtex) {
        message.info('该归档报告暂未附带 BibTeX 条目');
        return;
      }
      const blob = new Blob([bibtex], { type: 'application/x-bibtex;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = `${(report.topic || 'references').slice(0, 32)}.bib`;
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      URL.revokeObjectURL(url);
      message.success('BibTeX (.bib) 下载已开始');
    } catch {
      message.error('导出 BibTeX 失败');
    }
  };

  const filteredReports = useMemo(() => {
    const q = reportFilter.trim().toLowerCase();
    return reports.filter((r) => {
      const rMode = r.research_mode || r.mode || '';
      if (modeFilter !== 'all' && rMode !== modeFilter) {
        return false;
      }
      if (!q) return true;
      const paperStr = Array.isArray(r.paper_ids) ? r.paper_ids.join(' ').toLowerCase() : '';
      return (
        (r.topic || '').toLowerCase().includes(q) ||
        (r.content_preview || '').toLowerCase().includes(q) ||
        paperStr.includes(q)
      );
    });
  }, [reports, reportFilter, modeFilter]);

  const filteredQA = useMemo(() => {
    const q = qaFilter.trim().toLowerCase();
    if (!q) return qaHistory;
    return qaHistory.filter((item) => {
      const msgs = item.messages || [];
      return (
        msgs.some((m) => (m.content || '').toLowerCase().includes(q)) ||
        (item.report_topic || '').toLowerCase().includes(q)
      );
    });
  }, [qaHistory, qaFilter]);

  const tabItems = [
    {
      key: 'reports',
      label: (
        <span>
          <FileTextOutlined /> 历史报告 ({reportsLoading ? '…' : reports.length})
        </span>
      ),
      children: (
        <Card>
          <Space wrap style={{ marginBottom: 14, width: '100%', justifyContent: 'space-between' }}>
            <Segmented
              size="small"
              value={modeFilter}
              onChange={(val) => setModeFilter(String(val))}
              options={[
                { label: '全部归档', value: 'all' },
                { label: '单篇精读', value: 'single_paper' },
                { label: '多篇对比', value: 'paper_compare' },
                { label: '文献综述', value: 'literature_review' },
              ]}
            />
            <Input
              prefix={<SearchOutlined style={{ color: '#94a3b8' }} />}
              placeholder="按标题、arXiv ID 或摘要筛选..."
              value={reportFilter}
              onChange={(e) => setReportFilter(e.target.value)}
              allowClear
              style={{ width: isMobile ? '100%' : 280 }}
            />
          </Space>
          {reportsLoading ? (
            <Skeleton active paragraph={{ rows: 5 }} />
          ) : filteredReports.length === 0 ? (
            <Empty description={reports.length === 0 ? '暂无历史报告' : '未找到匹配的报告'} />
          ) : (
            <List
              dataSource={filteredReports}
              renderItem={(item) => {
                const modeKey = item.research_mode || item.mode;
                const modeInfo = MODE_LABELS[modeKey] || { label: modeKey || '报告', color: 'default' };
                const actions = isMobile
                  ? [
                      <Button
                        key="view"
                        type="link"
                        size="small"
                        icon={<EyeOutlined />}
                        onClick={() => handlePreviewReport(item)}
                      >
                        阅读
                      </Button>,
                      <Dropdown
                        key="more"
                        menu={{
                          items: [
                            { key: 'download', label: '导出下载', icon: <DownloadOutlined />, onClick: () => handleDownloadReport(item) },
                            ...(item.has_bibtex
                              ? [{ key: 'bibtex', label: '导出 BibTeX', icon: <BookOutlined />, onClick: () => handleExportBibtexFromArchive(item) }]
                              : []),
                            { key: 'qa', label: '导入论文追问', icon: <QuestionCircleOutlined />, onClick: () => handleImportToQA(item) },
                            { type: 'divider' },
                            {
                              key: 'delete',
                              label: '删除报告',
                              danger: true,
                              icon: <DeleteOutlined />,
                              onClick: () =>
                                Modal.confirm({
                                  title: '确定删除此报告吗？',
                                  content: `删除后不可恢复：${item.topic}`,
                                  okText: '确认删除',
                                  okButtonProps: { danger: true },
                                  cancelText: '取消',
                                  onOk: () => handleDeleteReport(item.id),
                                }),
                            },
                          ],
                        }}
                      >
                        <Button type="text" size="small" icon={<EllipsisOutlined />} aria-label="更多操作" />
                      </Dropdown>,
                    ]
                  : [
                      <Button key="view" type="link" icon={<EyeOutlined />} onClick={() => handlePreviewReport(item)}>
                        阅读
                      </Button>,
                      ...(item.has_bibtex
                        ? [
                            <Button key="bibtex" type="link" icon={<BookOutlined />} onClick={() => handleExportBibtexFromArchive(item)}>
                              BibTeX
                            </Button>,
                          ]
                        : []),
                      <Button key="download" type="link" icon={<DownloadOutlined />} onClick={() => handleDownloadReport(item)}>
                        导出
                      </Button>,
                      <Button key="qa" type="link" icon={<QuestionCircleOutlined />} onClick={() => handleImportToQA(item)}>
                        追问
                      </Button>,
                      <Popconfirm
                        key="delete"
                        title="确定删除此报告吗？"
                        description="删除后无法恢复"
                        okText="删除"
                        cancelText="取消"
                        onConfirm={() => handleDeleteReport(item.id)}
                      >
                        <Button type="link" danger icon={<DeleteOutlined />}>
                          删除
                        </Button>
                      </Popconfirm>,
                    ];

                const cleanPreview = item.content_preview ? stripMarkdown(item.content_preview) : '';

                return (
                  <List.Item actions={actions}>
                    <List.Item.Meta
                      title={
                        <Space wrap size={6}>
                          <Button
                            type="link"
                            onClick={() => handlePreviewReport(item)}
                            style={{ padding: 0, height: 'auto', fontWeight: 600, fontSize: 15, color: '#0f172a' }}
                          >
                            {item.topic}
                          </Button>
                          <Tag color={modeInfo.color} style={{ margin: 0 }}>{modeInfo.label}</Tag>
                          <Tag color="green" style={{ margin: 0 }}>{FORMAT_LABELS[item.format] || item.format}</Tag>
                          {typeof item.grounding_rate === 'number' && (
                            <Tag color={item.grounding_rate >= 0.9 ? 'success' : 'warning'} style={{ margin: 0 }}>
                              溯源 {Math.round(item.grounding_rate * 100)}%
                            </Tag>
                          )}
                          {Array.isArray(item.paper_ids) &&
                            item.paper_ids.slice(0, 3).map((aid: string) => (
                              <Tag key={aid} color="geekblue" style={{ margin: 0, fontSize: 11 }}>
                                arXiv:{aid}
                              </Tag>
                            ))}
                        </Space>
                      }
                      description={
                        <div>
                          <Text type="secondary" style={{ fontSize: 12 }}>
                            {formatTime(item.created_at)}
                          </Text>
                          {cleanPreview && (
                            <Paragraph
                              type="secondary"
                              ellipsis={{ rows: 2 }}
                              style={{ margin: '4px 0 0', fontSize: 13 }}
                            >
                              {cleanPreview}
                            </Paragraph>
                          )}
                        </div>
                      }
                    />
                  </List.Item>
                );
              }}
              pagination={{ pageSize: 10, showSizeChanger: true }}
            />
          )}
        </Card>
      ),
    },
    {
      key: 'qa',
      label: (
        <span>
          <QuestionCircleOutlined /> 问答历史 ({historyLoading ? '…' : qaHistory.length})
        </span>
      ),
      children: (
        <Card>
          <div style={{ marginBottom: 14 }}>
            <Input
              prefix={<SearchOutlined style={{ color: '#94a3b8' }} />}
              placeholder="搜索问答关键词..."
              value={qaFilter}
              onChange={(e) => setQaFilter(e.target.value)}
              allowClear
            />
          </div>
          {historyLoading ? (
            <Skeleton active paragraph={{ rows: 5 }} />
          ) : filteredQA.length === 0 ? (
            <Empty description={qaHistory.length === 0 ? '暂无问答历史' : '未找到匹配的问答'} />
          ) : (
            <List
              dataSource={filteredQA}
              renderItem={(item) => {
                const msgs =
                  item.messages?.length > 0
                    ? item.messages
                    : [
                        ...((item as any).question ? [{ role: 'user', content: (item as any).question }] : []),
                        ...((item as any).answer ? [{ role: 'assistant', content: (item as any).answer }] : []),
                      ];
                const firstQ = msgs.find((m) => m.role === 'user');
                const turns = Math.max(1, Math.floor(msgs.length / 2));

                return (
                  <List.Item
                    actions={[
                      <Button
                        key="resume"
                        type="primary"
                        ghost
                        size="small"
                        icon={<MessageOutlined />}
                        onClick={() =>
                          navigate('/qa', {
                            state: { qaSession: { ...item, messages: msgs } },
                          })
                        }
                      >
                        继续对话
                      </Button>,
                      <Popconfirm
                        key="delete"
                        title="确定删除此问答记录吗？"
                        description="删除后无法恢复"
                        okText="删除"
                        cancelText="取消"
                        onConfirm={() => handleDeleteQA(item.id || item.session_id)}
                      >
                        <Button type="link" danger size="small" icon={<DeleteOutlined />}>
                          删除
                        </Button>
                      </Popconfirm>,
                    ]}
                  >
                    <List.Item.Meta
                      title={
                        <Space wrap size={6}>
                          <Tag color="geekblue" style={{ margin: 0 }}>{turns} 轮对话</Tag>
                          <Text strong>{firstQ?.content || '空对话'}</Text>
                          <Text type="secondary" style={{ fontSize: 12 }}>
                            {formatTime(item.timestamp)}
                          </Text>
                        </Space>
                      }
                      description={
                        <div style={{ marginTop: 8 }}>
                          <Collapse
                            size="small"
                            ghost
                            items={[
                              {
                                key: 'turns',
                                label: <Text type="secondary" style={{ fontSize: 12 }}>展开查看全部 {msgs.length} 条消息</Text>,
                                children: (
                                  <Space direction="vertical" size={10} style={{ width: '100%' }}>
                                    {msgs.map((m, idx) => (
                                      <div
                                        key={idx}
                                        style={{
                                          padding: '8px 12px',
                                          borderRadius: 8,
                                          background: m.role === 'user' ? '#eef2ff' : '#f8fafc',
                                          border: '1px solid #e2e8f0',
                                        }}
                                      >
                                        <Tag color={m.role === 'user' ? 'geekblue' : 'green'} style={{ marginBottom: 4 }}>
                                          {m.role === 'user' ? '提问' : 'AI 回答'}
                                        </Tag>
                                        {m.role === 'user' ? (
                                          <div style={{ whiteSpace: 'pre-wrap', fontSize: 13 }}>{m.content}</div>
                                        ) : (
                                          <MarkdownRenderer content={m.content || ''} variant="compact" />
                                        )}
                                      </div>
                                    ))}
                                  </Space>
                                ),
                              },
                            ]}
                          />
                        </div>
                      }
                    />
                  </List.Item>
                );
              }}
              pagination={{ pageSize: 10, showSizeChanger: true }}
            />
          )}
        </Card>
      ),
    },
    {
      key: 'traces',
      label: (
        <span>
          <NodeIndexOutlined /> 执行轨迹 ({tracesLoading ? '…' : traces.length})
        </span>
      ),
      children: (
        <Card>
          {tracesLoading ? (
            <Skeleton active paragraph={{ rows: 5 }} />
          ) : traces.length === 0 ? (
            <Empty description="暂无 Agent 执行轨迹" />
          ) : (
            <List
              dataSource={traces}
              renderItem={(trace) => (
                <List.Item
                  actions={[
                    <Button
                      key="detail"
                      type="link"
                      icon={<EyeOutlined />}
                      onClick={() => handleInspectTrace(trace.trace_id)}
                    >
                      查看轨迹
                    </Button>,
                    <Popconfirm
                      key="delete"
                      title="确定删除此执行轨迹吗？"
                      description="删除后无法恢复"
                      okText="删除"
                      cancelText="取消"
                      onConfirm={() => handleDeleteTrace(trace.trace_id)}
                    >
                      <Button type="link" danger icon={<DeleteOutlined />}>
                        删除
                      </Button>
                    </Popconfirm>,
                  ]}
                >
                    <List.Item.Meta
                      title={
                        <Space wrap size={6}>
                          <Tag style={{ margin: 0 }}>#{trace.trace_id}</Tag>
                          <Tag color={TRACE_STATUS_COLORS[trace.status] || 'default'} style={{ margin: 0 }}>
                            {trace.status || 'unknown'}
                          </Tag>
                          {trace.total_tokens > 0 && (
                            <Tag color="purple" style={{ margin: 0 }}>
                              {trace.total_tokens} tokens
                            </Tag>
                          )}
                        </Space>
                      }
                      description={
                        <div>
                          <Paragraph ellipsis={{ rows: 2 }} style={{ margin: '4px 0', color: '#334155' }}>
                            {trace.goal}
                          </Paragraph>
                          <Text type="secondary" style={{ fontSize: 12 }}>
                            开始: {formatTime(trace.started_at)} · 结束: {formatTime(trace.finished_at)}
                          </Text>
                        </div>
                      }
                    />
                  </List.Item>
                )}
                pagination={{ pageSize: 10 }}
              />
          )}
        </Card>
      ),
    },
    {
      key: 'conversations',
      label: (
        <span>
          <HistoryOutlined /> 对话历史 ({historyLoading ? '…' : conversations.length})
        </span>
      ),
      children: (
        <Card>
          {historyLoading ? (
            <Skeleton active paragraph={{ rows: 4 }} />
          ) : conversations.length === 0 ? (
            <Empty description="暂无对话历史" />
          ) : (
            <List
              dataSource={conversations}
              renderItem={(item) => (
                <List.Item>
                  <List.Item.Meta
                    avatar={
                      <Tag color={item.role === 'user' ? 'geekblue' : 'green'}>
                        {item.role === 'user' ? '用户' : 'AI'}
                      </Tag>
                    }
                    title={
                      <Text type="secondary" style={{ fontSize: 12 }}>
                        {formatTime(item.timestamp)}
                      </Text>
                    }
                    description={
                      <Paragraph
                        ellipsis={{ rows: 3, expandable: true, symbol: '展开全部' }}
                        style={{ margin: 0, whiteSpace: 'pre-wrap' }}
                      >
                        {item.content}
                      </Paragraph>
                    }
                  />
                </List.Item>
              )}
              pagination={{ pageSize: 10, showSizeChanger: true }}
            />
          )}
        </Card>
      ),
    },
    {
      key: 'memory',
      label: (
        <span>
          <SearchOutlined /> 记忆搜索
        </span>
      ),
      children: (
        <Card>
          <div style={{ marginBottom: 16 }}>
            <Search
              placeholder="输入关键词检索长期向量记忆..."
              enterButton="搜索"
              size="large"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              onSearch={handleSearchMemory}
              loading={memoryLoading}
            />
          </div>
          <Spin spinning={memoryLoading}>
            {searchResults.length > 0 ? (
              <List
                dataSource={searchResults}
                renderItem={(item) => (
                  <List.Item>
                    <List.Item.Meta
                      title={
                        <Space>
                          <Text strong>记忆片段</Text>
                          <Text type="secondary" style={{ fontSize: 12 }}>
                            {formatTime(item.timestamp)}
                          </Text>
                        </Space>
                      }
                      description={<Paragraph style={{ margin: 0 }}>{item.content}</Paragraph>}
                    />
                  </List.Item>
                )}
              />
            ) : (
              <Empty description="输入关键词搜索长期记忆" />
            )}
          </Spin>
        </Card>
      ),
    },
  ];

  return (
    <div style={{ padding: '4px 0' }}>
      <div
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          marginBottom: 14,
          flexWrap: 'wrap',
          gap: 8,
        }}
      >
        <Text type="secondary">统一管理已生成报告、多轮问答会话、长期记忆与 Agent 执行轨迹</Text>
        <Button
          icon={<ReloadOutlined />}
          onClick={() => {
            loadHistory();
            loadReports();
            loadTraces();
          }}
          loading={historyLoading || reportsLoading || tracesLoading}
          size={isMobile ? 'small' : 'middle'}
        >
          刷新全部
        </Button>
      </div>

      <Tabs
        activeKey={activeTab}
        onChange={setActiveTab}
        items={tabItems}
        size={isMobile ? 'small' : 'middle'}
      />

      {/* 历史报告完整阅读抽屉 */}
      <Drawer
        title={previewReport?.topic || '报告预览'}
        placement="right"
        width={isMobile ? '95vw' : 760}
        open={previewOpen}
        onClose={() => setPreviewOpen(false)}
        extra={
          previewReport?.content && (
            <Space size={6}>
              <Button
                size="small"
                icon={<CopyOutlined />}
                onClick={async () => {
                  const ok = await copyToClipboard(previewReport.content);
                  message[ok ? 'success' : 'error'](ok ? '报告已复制' : '复制失败');
                }}
              >
                复制
              </Button>
              <Button size="small" icon={<DownloadOutlined />} onClick={() => handleDownloadReport(previewReport)}>
                导出
              </Button>
              <Button size="small" type="primary" onClick={() => handleImportToQA(previewReport)}>
                进入问答
              </Button>
            </Space>
          )
        }
      >
        {previewLoading ? (
          <div style={{ textAlign: 'center', padding: 48 }}>
            <Spin size="large" />
          </div>
        ) : previewReport?.content ? (
          <MarkdownRenderer content={previewReport.content} />
        ) : (
          <Empty description="报告内容为空" />
        )}
      </Drawer>

      {/* Agent 执行轨迹详情抽屉 */}
      <Drawer
        title={`执行轨迹详情 ${traceDetail?.trace_id ? `#${traceDetail.trace_id}` : ''}`}
        placement="right"
        width={isMobile ? '95vw' : 680}
        open={traceDrawerOpen}
        onClose={() => setTraceDrawerOpen(false)}
      >
        {traceDetailLoading ? (
          <div style={{ textAlign: 'center', padding: 48 }}>
            <Spin size="large" />
          </div>
        ) : traceDetail ? (
          <Space direction="vertical" size={12} style={{ width: '100%' }}>
            <Card size="small">
              <Space wrap>
                <Tag color={TRACE_STATUS_COLORS[traceDetail.status] || 'default'}>{traceDetail.status}</Tag>
                <Tag color="purple">Tokens: {traceDetail.total_tokens || 0}</Tag>
                <Text type="secondary" style={{ fontSize: 12 }}>
                  {formatTime(traceDetail.started_at)} → {formatTime(traceDetail.finished_at)}
                </Text>
              </Space>
              <Paragraph style={{ margin: '8px 0 0', fontSize: 13 }}>{traceDetail.goal}</Paragraph>
            </Card>
            <List
              size="small"
              bordered
              dataSource={traceDetail.steps || []}
              renderItem={(step: any, index: number) => (
                <List.Item>
                  <div style={{ width: '100%' }}>
                    <Space size={6} style={{ marginBottom: 4 }}>
                      <Tag>{index + 1}</Tag>
                      <Tag color={step.role === 'tool' ? 'green' : step.role === 'assistant' ? 'geekblue' : 'default'}>
                        {step.role || step.type}
                      </Tag>
                    </Space>
                    {step.content && (
                      <Paragraph
                        ellipsis={{ rows: 4, expandable: true, symbol: '展开' }}
                        style={{ margin: 0, fontSize: 12, whiteSpace: 'pre-wrap' }}
                      >
                        {step.content}
                      </Paragraph>
                    )}
                  </div>
                </List.Item>
              )}
            />
          </Space>
        ) : (
          <Empty description="暂无轨迹数据" />
        )}
      </Drawer>

      <Modal
        title="选择下载格式"
        open={downloadModalVisible}
        onOk={handleConfirmDownload}
        onCancel={() => setDownloadModalVisible(false)}
        confirmLoading={downloading}
        okText="下载"
        cancelText="取消"
      >
        <Radio.Group
          value={downloadFormat}
          onChange={(e) => setDownloadFormat(e.target.value)}
          style={{ display: 'flex', flexDirection: 'column', gap: 12, padding: '12px 0' }}
        >
          <Radio value="markdown">Markdown (.md)</Radio>
          <Radio value="word">Word (.docx)</Radio>
          <Radio value="pdf">PDF (.pdf)</Radio>
        </Radio.Group>
      </Modal>
    </div>
  );
};

export default HistoryPage;
