import React, { useState, useRef, useEffect } from 'react';
import {
  Card,
  Input,
  Button,
  List,
  Typography,
  message,
  Tag,
  Empty,
  Drawer,
  Popconfirm,
  Select,
  Skeleton,
  Spin,
  Tabs,
  Tooltip,
  Space,
} from 'antd';
import {
  SendOutlined,
  UserOutlined,
  RobotOutlined,
  HistoryOutlined,
  EyeOutlined,
  EditOutlined,
  DeleteOutlined,
  FileTextOutlined,
  PlusOutlined,
  StopOutlined,
  CopyOutlined,
} from '@ant-design/icons';
import { agentLoopAPI, historyAPI, reportAPI } from '../services/api';
import { QAHistoryItem, ConversationMessage } from '../types';
import { useLocation } from 'react-router-dom';
import {
  copyToClipboard,
  formatElapsedDuration,
  formatShanghaiDateTime,
  generateUUID,
  hashString,
} from '../utils';
import MarkdownRenderer from '../components/MarkdownRenderer';
import { useResponsive } from '../hooks/useResponsive';

const { Text } = Typography;
const { TextArea } = Input;

const ACADEMIC_QUICK_QUESTIONS = [
  '请拆解本文的核心方法架构与关键设计取舍，并标注页码或来源',
  '请汇总主实验与消融实验指标对比，说明哪项模块贡献最大',
  '从工程落地角度分析复现难点、算力/显存开销与潜在瓶颈',
  '指出论文的局限性（Limitations）以及后续可行的改进方向',
];

const QAPage: React.FC = () => {
  const { isMobile } = useResponsive();
  const location = useLocation();
  const [question, setQuestion] = useState('');
  const [loading, setLoading] = useState(false);
  const [elapsedSeconds, setElapsedSeconds] = useState(0);
  const [messages, setMessages] = useState<ConversationMessage[]>([]);
  const [reportContent, setReportContent] = useState('');
  const [currentSessionId, setCurrentSessionId] = useState('');
  const [history, setHistory] = useState<QAHistoryItem[]>([]);
  const [historyLoading, setHistoryLoading] = useState(true);
  const [showReportPreview, setShowReportPreview] = useState(false);

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [toolStatus, setToolStatus] = useState('');
  const [currentTaskId, setCurrentTaskId] = useState('');
  const [savedReports, setSavedReports] = useState<Array<{ id: string; topic: string }>>([]);
  const [importingReport, setImportingReport] = useState(false);
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const fullAnswerRef = useRef('');
  const streamAbortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    return () => {
      streamAbortRef.current?.abort();
    };
  }, []);

  // 接收从报告页或历史页面传递过来的报告内容或会话（保留原始 Markdown 格式）
  useEffect(() => {
    const state = location.state as {
      reportContent?: string;
      reportTopic?: string;
      qaSession?: QAHistoryItem;
    } | null;
    if (state?.qaSession) {
      const sess = state.qaSession;
      if (sess.report_content) setReportContent(sess.report_content);
      if (sess.session_id || sess.id) setCurrentSessionId(sess.session_id || sess.id);
      if (Array.isArray(sess.messages) && sess.messages.length > 0) {
        setMessages(
          sess.messages.map((m) => ({
            role: m.role as 'user' | 'assistant',
            content: m.content,
            timestamp: sess.timestamp || new Date().toISOString(),
            metadata: {},
          })),
        );
      }
      message.success('已恢复历史问答会话');
      return;
    }
    if (state?.reportContent) {
      setReportContent(state.reportContent);
      message.success(`已导入报告: ${state.reportTopic || '未命名'}`);
    }
  }, [location.state]);

  // 滚动到底部
  const scrollToBottom = () => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  };

  useEffect(() => {
    scrollToBottom();
  }, [messages]);

  // 加载历史记录与已保存报告列表（供快速导入）
  useEffect(() => {
    loadHistory();
    reportAPI
      .list(30, 0)
      .then((res) => {
        if (res.success && Array.isArray(res.data)) {
          setSavedReports(res.data.map((r: any) => ({ id: r.id, topic: r.topic || '未命名报告' })));
        }
      })
      .catch(() => {});
  }, []);

  const handleSelectSavedReport = async (reportId: string) => {
    if (!reportId) return;
    setImportingReport(true);
    try {
      const res = await reportAPI.get(reportId);
      if (res.success && res.data?.content) {
        setReportContent(res.data.content);
        message.success(`已导入报告：${res.data.topic || '未命名'}`);
      } else {
        message.error('读取报告内容失败');
      }
    } catch {
      message.error('读取报告内容失败');
    } finally {
      setImportingReport(false);
    }
  };

  const handleCopyMessage = async (text: string) => {
    const ok = await copyToClipboard(text);
    if (ok) {
      message.success('回答已复制');
    } else {
      message.error('复制失败');
    }
  };

  useEffect(() => {
    if (!loading) {
      setElapsedSeconds(0);
      return;
    }
    setElapsedSeconds(0);
    const timer = setInterval(() => {
      setElapsedSeconds((prev) => prev + 1);
    }, 1000);
    return () => clearInterval(timer);
  }, [loading]);

  const loadHistory = async (showSkeleton = false) => {
    if (showSkeleton) setHistoryLoading(true);
    try {
      const response = await historyAPI.getHistory(50);
      if (response.success && response.data) {
        setHistory(response.data.qa_history);
      }
    } catch (error) {
      console.error('加载历史记录失败:', error);
    } finally {
      setHistoryLoading(false);
    }
  };

  const handleDeleteHistoryItem = async (item: QAHistoryItem) => {
    const targetId = item.id || item.session_id;
    if (!targetId) return;
    try {
      const res = await historyAPI.deleteQAHistory(targetId);
      if (res.success) {
        message.success('问答记录已删除');
        if (currentSessionId && (currentSessionId === item.session_id || currentSessionId === item.id)) {
          setCurrentSessionId('');
        }
        loadHistory(false);
      } else {
        message.error(res.error || '删除失败');
      }
    } catch {
      message.error('删除问答记录失败');
    }
  };

  const handleStopAsk = async () => {
    const tid = currentTaskId;
    streamAbortRef.current?.abort();
    streamAbortRef.current = null;
    if (tid) {
      try {
        await agentLoopAPI.interrupt(tid);
      } catch (err) {
        console.error('中断问答失败:', err);
      }
    }
    setCurrentTaskId('');
    setLoading(false);
    setToolStatus('');
    message.info('已停止生成回答');
  };

  const handleNewChat = () => {
    streamAbortRef.current?.abort();
    streamAbortRef.current = null;
    setCurrentTaskId('');
    setLoading(false);
    setToolStatus('');
    setMessages([]);
    setQuestion('');
    setCurrentSessionId('');
  };

  const handleAsk = async () => {
    if (!question.trim()) {
      message.warning('请输入问题');
      return;
    }

    if (!reportContent.trim() && messages.length === 0) {
      message.warning('请先输入或粘贴报告内容');
      return;
    }

    // 中止可能残留的旧流，防止跨对话串流
    streamAbortRef.current?.abort();
    streamAbortRef.current = null;

    // 统一计算单一确定性 sessionId，避免首轮与后续轮次分裂成两条记录
    const currentQuestion = question.trim();
    const trimmedReport = reportContent.trim();
    const resolvedSessionId =
      currentSessionId || (trimmedReport ? await hashString(trimmedReport) : generateUUID());
    if (resolvedSessionId !== currentSessionId) {
      setCurrentSessionId(resolvedSessionId);
    }

    const userMessage: ConversationMessage = {
      role: 'user',
      content: currentQuestion,
      timestamp: new Date().toISOString(),
      metadata: {},
    };
    const priorMessages = messages;
    setMessages((prev) => [...prev, userMessage]);
    setQuestion('');
    setLoading(true);
    setToolStatus('');

    // 流式输出：先添加空的 AI 消息，然后逐块追加
    const aiMessage: ConversationMessage = {
      role: 'assistant',
      content: '',
      timestamp: new Date().toISOString(),
      metadata: {},
    };
    setMessages((prev) => [...prev, aiMessage]);

    let fullAnswer = '';
    fullAnswerRef.current = '';

    // 构建 agent loop 目标
    const contextPart = trimmedReport
      ? `\n\n参考报告内容：\n${trimmedReport}`
      : '';
    const historyPart = priorMessages.length > 0
      ? `\n\n对话历史：\n${priorMessages.slice(-6).map((m) => `${m.role === 'user' ? '用户' : '助手'}：${m.content}`).join('\n')}`
      : '';
    const goal = `${currentQuestion}${contextPart}${historyPart}`;

    try {
      const response = await agentLoopAPI.run({
        goal,
        tool_group: 'qa',
        model: 'smart',
        max_loops: 10,
      });

      if (!response.task_id) {
        setLoading(false);
        message.error('启动问答任务失败');
        setMessages((prev) => prev.slice(0, -1));
        return;
      }

      const taskId = response.task_id;
      setCurrentTaskId(taskId);
      let savedInStream = false;

      const persistQA = async (answerText: string) => {
        if (savedInStream || !answerText.trim()) return;
        savedInStream = true;
        try {
          await historyAPI.saveQAHistory({
            question: currentQuestion,
            answer: answerText,
            report_content: reportContent,
            session_id: resolvedSessionId,
          });
        } catch (e) {
          console.error('保存问答历史失败:', e);
        }
      };

      const controller = agentLoopAPI.stream(
        taskId,
        // onStep
        (event) => {
          if (event.type === 'think_chunk' && event.content) {
            setToolStatus('');
            fullAnswer += event.content;
            fullAnswerRef.current = fullAnswer;
            setMessages((prev) => {
              const updated = [...prev];
              const lastMsg = updated[updated.length - 1];
              if (lastMsg && lastMsg.role === 'assistant') {
                updated[updated.length - 1] = { ...lastMsg, content: fullAnswer };
              }
              return updated;
            });
          } else if (event.type === 'tool_call') {
            // 工具调用状态独立展示，不覆盖或污染 fullAnswer 正文
            if (event.tool === 'web_search') {
              setToolStatus(event.tool_output ? '搜索完成，正在整理回答...' : '正在搜索相关信息...');
            } else if (event.tool) {
              setToolStatus(event.tool_output ? `${event.tool} 执行完成` : `正在调用 ${event.tool}...`);
            }
          } else if (event.type === 'done') {
            setToolStatus('');
            const failStatuses = new Set(['llm_error', 'consecutive_failures', 'token_exhausted', 'failed']);
            if (event.status && failStatuses.has(event.status)) {
              message.error(event.content || event.result || '模型服务异常，请稍后重试');
              setLoading(false);
              setMessages((prev) => prev.slice(0, -1));
              return;
            }
            if (event.status === 'interrupted') {
              setLoading(false);
              return;
            }
            if (event.result) {
              fullAnswer = event.result;
              fullAnswerRef.current = fullAnswer;
              setMessages((prev) => {
                const updated = [...prev];
                const lastMsg = updated[updated.length - 1];
                if (lastMsg && lastMsg.role === 'assistant') {
                  updated[updated.length - 1] = { ...lastMsg, content: fullAnswer };
                }
                return updated;
              });
              setLoading(false);
              persistQA(fullAnswer);
            }
          } else if (event.type === 'error') {
            setToolStatus('');
            message.error(event.content || '问答失败');
            setLoading(false);
            setMessages((prev) => prev.slice(0, -1));
          }
        },
        // onDone
        async () => {
          setCurrentTaskId('');
          setToolStatus('');
          const answer = fullAnswerRef.current || fullAnswer;
          await persistQA(answer);
          setLoading(false);
          loadHistory();
        },
        // onError
        (error: string) => {
          setCurrentTaskId('');
          setToolStatus('');
          message.error(error);
          setLoading(false);
          setMessages((prev) => prev.slice(0, -1));
        },
      );

      streamAbortRef.current = controller;
    } catch (err: any) {
      setToolStatus('');
      message.error(err.message || '问答失败');
      setLoading(false);
      setMessages((prev) => prev.slice(0, -1));
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    // 兼容中文输入法（IME 组词期间按 Enter 不触发发送）
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      handleAsk();
    }
  };

  // 兼容旧格式：{question, answer} → {messages: [{role, content}]}
  const normalizeHistoryItem = (item: QAHistoryItem) => {
    if (item.messages && item.messages.length > 0) return item;
    // 旧格式：question + answer 转为 messages
    const msgs: Array<{ role: string; content: string }> = [];
    if ((item as any).question) msgs.push({ role: 'user', content: (item as any).question });
    if ((item as any).answer) msgs.push({ role: 'assistant', content: (item as any).answer });
    return { ...item, messages: msgs, session_id: item.session_id || item.id };
  };

  const loadFromHistory = (item: QAHistoryItem) => {
    streamAbortRef.current?.abort();
    streamAbortRef.current = null;
    setLoading(false);
    setToolStatus('');
    const normalized = normalizeHistoryItem(item);
    // 恢复报告内容和会话ID
    if (normalized.report_content) {
      setReportContent(normalized.report_content);
    }
    // 记住 session_id，后续对话合并到同一条记录
    if (normalized.session_id) {
      setCurrentSessionId(normalized.session_id);
    }
    // 将完整对话导入到对话框
    const restoredMessages: ConversationMessage[] = normalized.messages.map((msg) => ({
      role: msg.role as 'user' | 'assistant',
      content: msg.content,
      timestamp: normalized.timestamp,
      metadata: {},
    }));
    setMessages(restoredMessages);
    setQuestion('');
  };

  const renderHistoryList = (closeDrawerOnPick = false) => (
    <div className="history-list">
      {historyLoading ? (
        <div style={{ padding: '12px' }}>
          <Skeleton active title={{ width: '75%' }} paragraph={{ rows: 4 }} />
        </div>
      ) : history.length === 0 ? (
        <Empty description="暂无问答历史" image={Empty.PRESENTED_IMAGE_SIMPLE} />
      ) : (
        <List
          dataSource={history.map(normalizeHistoryItem)}
          renderItem={(item) => {
            const itemKey = item.session_id || item.id;
            const isActive = Boolean(currentSessionId) && itemKey === currentSessionId;
            return (
              <div
                className="history-item"
                onClick={() => {
                  loadFromHistory(item);
                  if (closeDrawerOnPick) setDrawerOpen(false);
                }}
                style={{
                  cursor: 'pointer',
                  padding: '8px 12px',
                  borderBottom: '1px solid #f1f5f9',
                  backgroundColor: isActive ? '#eef2ff' : undefined,
                  borderLeft: isActive ? '3px solid #4f46e5' : '3px solid transparent',
                }}
              >
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    gap: 4,
                    marginBottom: 4,
                  }}
                >
                  <div
                    className="history-item-question"
                    style={{
                      fontSize: 13,
                      overflow: 'hidden',
                      textOverflow: 'ellipsis',
                      whiteSpace: 'nowrap',
                      flex: 1,
                    }}
                  >
                    {item.messages?.[0]?.content || '空对话'}
                  </div>
                  <div onClick={(e) => e.stopPropagation()}>
                    <Popconfirm
                      title="确定删除此问答会话吗？"
                      okText="删除"
                      cancelText="取消"
                      onConfirm={() => handleDeleteHistoryItem(item)}
                    >
                      <Button
                        type="text"
                        size="small"
                        danger
                        icon={<DeleteOutlined />}
                        aria-label="删除问答会话"
                        style={{ padding: '0 4px', height: 20 }}
                      />
                    </Popconfirm>
                  </div>
                </div>
                <div style={{ fontSize: 11, color: '#94a3b8', display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}>
                  <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {formatShanghaiDateTime(item.timestamp)}
                  </span>
                  <Tag color={isActive ? 'geekblue' : 'default'} style={{ fontSize: 11, lineHeight: '16px', padding: '0 5px', margin: 0 }}>
                    {Math.max(1, Math.floor((item.messages?.length || 0) / 2))}轮
                  </Tag>
                </div>
              </div>
            );
          }}
        />
      )}
    </div>
  );

  const renderReportSelector = () =>
    savedReports.length > 0 ? (
      <Select
        size="small"
        allowClear
        showSearch
        loading={importingReport}
        placeholder="从历史报告快速导入..."
        optionFilterProp="label"
        style={{ width: '100%', marginBottom: 8 }}
        onChange={(val) => {
          if (val) handleSelectSavedReport(val);
        }}
        options={savedReports.map((r) => ({ value: r.id, label: r.topic }))}
      />
    ) : null;

  return (
    <div style={{ padding: isMobile ? '4px 0' : '4px 0' }}>
      {isMobile && (
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 10 }}>
          <Button
            size="small"
            icon={<FileTextOutlined />}
            onClick={() => setDrawerOpen(true)}
          >
            报告与历史 ({historyLoading ? '…' : history.length})
          </Button>
          <Button size="small" icon={<PlusOutlined />} onClick={handleNewChat}>
            新建对话
          </Button>
        </div>
      )}
      <div style={{ height: isMobile ? 'calc(100vh - 180px)' : 'calc(100vh - 160px)', display: 'flex', flexDirection: 'column', overflow: 'hidden' }}>

      <div style={{ display: 'flex', gap: isMobile ? 8 : 12, flex: 1, minHeight: 0 }}>
        {/* 左侧：报告输入 - 移动端用抽屉 */}
        {!isMobile && (
          <Card
            title="参考报告"
            style={{ width: 290, flexShrink: 0, display: 'flex', flexDirection: 'column' }}
            styles={{ body: { padding: 12, flex: 1, overflow: 'hidden', display: 'flex', flexDirection: 'column' }, header: { flexShrink: 0 } }}
            extra={
              <Button
                size="small"
                type="link"
                icon={showReportPreview ? <EditOutlined /> : <EyeOutlined />}
                onClick={() => setShowReportPreview(!showReportPreview)}
                style={{ padding: 0 }}
              >
                {showReportPreview ? '编辑' : '预览'}
              </Button>
            }
          >
            {renderReportSelector()}
            {showReportPreview ? (
              <div style={{ flex: 1, overflowY: 'auto', padding: '0 4px' }}>
                {reportContent ? (
                  <MarkdownRenderer content={reportContent} variant="compact" />
                ) : (
                  <Empty description="暂无报告内容" style={{ padding: '48px 0' }} />
                )}
              </div>
            ) : (
              <TextArea
                placeholder="请粘贴、输入或从上方导入报告内容，AI 将基于此上下文回答您的问题..."
                value={reportContent}
                onChange={(e) => setReportContent(e.target.value)}
                style={{ resize: 'none', flex: 1 }}
              />
            )}
          </Card>
        )}

        {/* 移动端抽屉：同时包含参考报告与历史会话 */}
        {isMobile && (
          <Drawer
            title="参考报告与历史"
            placement="left"
            open={drawerOpen}
            onClose={() => setDrawerOpen(false)}
            width={310}
            styles={{ body: { padding: '8px 12px', display: 'flex', flexDirection: 'column' } }}
          >
            <Tabs
              size="small"
              style={{ flex: 1, display: 'flex', flexDirection: 'column' }}
              items={[
                {
                  key: 'report',
                  label: '参考报告',
                  children: (
                    <div style={{ display: 'flex', flexDirection: 'column', height: 'calc(100vh - 150px)' }}>
                      {renderReportSelector()}
                      <div style={{ marginBottom: 8 }}>
                        <Button
                          size="small"
                          type="link"
                          icon={showReportPreview ? <EditOutlined /> : <EyeOutlined />}
                          onClick={() => setShowReportPreview(!showReportPreview)}
                          style={{ padding: 0 }}
                        >
                          {showReportPreview ? '切换编辑' : '预览 Markdown'}
                        </Button>
                      </div>
                      {showReportPreview ? (
                        <div style={{ flex: 1, overflowY: 'auto', padding: '0 4px' }}>
                          {reportContent ? (
                            <MarkdownRenderer content={reportContent} variant="compact" />
                          ) : (
                            <Empty description="暂无报告内容" style={{ padding: '48px 0' }} />
                          )}
                        </div>
                      ) : (
                        <TextArea
                          placeholder="请粘贴或输入报告内容..."
                          value={reportContent}
                          onChange={(e) => setReportContent(e.target.value)}
                          style={{ resize: 'none', flex: 1 }}
                        />
                      )}
                    </div>
                  ),
                },
                {
                  key: 'history',
                  label: `历史 (${historyLoading ? '…' : history.length})`,
                  children: (
                    <div style={{ maxHeight: 'calc(100vh - 150px)', overflowY: 'auto' }}>
                      {renderHistoryList(true)}
                    </div>
                  ),
                },
              ]}
            />
          </Drawer>
        )}

        {/* 中间：对话区域 */}
        <Card
          title="对话"
          style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column' }}
          styles={{ body: { padding: isMobile ? '8px' : '8px 12px', flex: 1, display: 'flex', flexDirection: 'column', overflow: 'hidden' }, header: { flexShrink: 0 } }}
          extra={
            <Button size="small" icon={<PlusOutlined />} onClick={handleNewChat}>
              新建对话
            </Button>
          }
        >
          <div className="chat-container" style={{ display: 'flex', flexDirection: 'column', flex: 1, overflow: 'hidden' }}>
            <div className="chat-messages" style={{ flex: 1, overflowY: 'auto', marginBottom: 8 }}>
              {messages.length === 0 ? (
                <Empty
                  description="暂无对话，请输入问题开始提问"
                  style={{ marginTop: 48 }}
                />
              ) : (
                <List
                  dataSource={messages}
                  renderItem={(msg) => (
                    <List.Item
                      style={{
                        justifyContent:
                          msg.role === 'user' ? 'flex-end' : 'flex-start',
                        padding: '8px 0',
                        border: 'none',
                      }}
                    >
                        <div
                          style={{
                            maxWidth: '88%',
                            padding: '10px 14px',
                            borderRadius: 12,
                            backgroundColor: msg.role === 'user' ? '#4f46e5' : '#ffffff',
                            border: msg.role === 'user' ? 'none' : '1px solid #e2e8f0',
                            color: msg.role === 'user' ? '#fff' : '#1e293b',
                            wordBreak: 'break-word',
                            lineHeight: 1.6,
                          }}
                        >
                          <div style={{ marginBottom: 6, display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12 }}>
                            <Space size={6}>
                              {msg.role === 'user' ? <UserOutlined /> : <RobotOutlined style={{ color: '#4f46e5' }} />}
                              <Text strong style={{ fontSize: 13, color: msg.role === 'user' ? '#fff' : '#0f172a' }}>
                                {msg.role === 'user' ? '我' : 'AI 助手'}
                              </Text>
                            </Space>
                            {msg.role === 'assistant' && msg.content && (
                              <Tooltip title="复制回答">
                                <Button
                                  type="text"
                                  size="small"
                                  icon={<CopyOutlined />}
                                  onClick={() => handleCopyMessage(msg.content)}
                                  aria-label="复制回答"
                                  style={{ padding: '0 4px', height: 22, color: '#64748b' }}
                                />
                              </Tooltip>
                            )}
                          </div>
                          {msg.role === 'user' ? (
                            <div style={{ whiteSpace: 'pre-wrap' }}>{msg.content}</div>
                          ) : msg.content ? (
                            <MarkdownRenderer content={msg.content} variant="compact" />
                          ) : (
                            <Space size={8} style={{ color: '#64748b', fontSize: 13 }}>
                              <Spin size="small" />
                              <span>
                                {toolStatus || '正在思考并组织回答...'}
                                {elapsedSeconds > 0 ? `（已耗时 ${formatElapsedDuration(elapsedSeconds)}）` : ''}
                              </span>
                            </Space>
                          )}
                        </div>
                    </List.Item>
                  )}
                />
              )}
              <div ref={messagesEndRef} />
            </div>

            {toolStatus && (
              <div style={{ marginBottom: 8 }}>
                <Tag color="processing">{toolStatus}</Tag>
              </div>
            )}

            <Space wrap size={[6, 6]} style={{ marginBottom: 8 }}>
              <Text type="secondary" style={{ fontSize: 12 }}>快捷追问：</Text>
              {ACADEMIC_QUICK_QUESTIONS.map((q) => (
                <Tag
                  key={q}
                  color="geekblue"
                  style={{ cursor: 'pointer', margin: 0, borderRadius: 999 }}
                  onClick={() => setQuestion(q)}
                >
                  {q.slice(0, 16)}…
                </Tag>
              ))}
            </Space>

            <div className="chat-input">
              <TextArea
                rows={2}
                placeholder="围绕精读论文/综述提出深度问题... (Enter发送，Shift+Enter换行)"
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                onKeyDown={handleKeyDown}
                disabled={loading}
              />
              {loading ? (
                <Button
                  danger
                  icon={<StopOutlined />}
                  onClick={handleStopAsk}
                  style={{ height: 'auto' }}
                >
                  停止
                </Button>
              ) : (
                <Button
                  type="primary"
                  icon={<SendOutlined />}
                  onClick={handleAsk}
                  style={{ height: 'auto' }}
                >
                  发送
                </Button>
              )}
            </div>
          </div>
        </Card>

        {/* 右侧：历史记录 - 移动端在抽屉内访问 */}
        {!isMobile && (
          <Card
            title="历史记录"
            style={{ width: 230, flexShrink: 0, display: 'flex', flexDirection: 'column' }}
            styles={{ body: { padding: '4px 0', flex: 1, overflowY: 'auto' }, header: { flexShrink: 0 } }}
            extra={
              <Tag icon={<HistoryOutlined />} color="geekblue" style={{ margin: 0 }}>
                {historyLoading ? '…' : history.length}
              </Tag>
            }
          >
            {renderHistoryList(false)}
          </Card>
        )}
      </div>
      </div>
    </div>
  );
};

export default QAPage;
