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
} from 'antd';
import {
  SendOutlined,
  UserOutlined,
  RobotOutlined,
  HistoryOutlined,
  EyeOutlined,
  MenuOutlined,
  StopOutlined,
} from '@ant-design/icons';
import { agentLoopAPI, historyAPI } from '../services/api';
import { QAHistoryItem, ConversationMessage } from '../types';
import { useLocation } from 'react-router-dom';
import { generateUUID, hashString } from '../utils';
import MarkdownRenderer from '../components/MarkdownRenderer';
import { useResponsive } from '../hooks/useResponsive';

const { Title, Text } = Typography;
const { TextArea } = Input;

const QAPage: React.FC = () => {
  const { isMobile } = useResponsive();
  const location = useLocation();
  const [question, setQuestion] = useState('');
  const [loading, setLoading] = useState(false);
  const [messages, setMessages] = useState<ConversationMessage[]>([]);
  const [reportContent, setReportContent] = useState('');
  const [currentSessionId, setCurrentSessionId] = useState('');
  const [history, setHistory] = useState<QAHistoryItem[]>([]);
  const [showReportPreview, setShowReportPreview] = useState(false);

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [toolStatus, setToolStatus] = useState('');
  const [currentTaskId, setCurrentTaskId] = useState('');
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const fullAnswerRef = useRef('');
  const streamAbortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    return () => {
      streamAbortRef.current?.abort();
    };
  }, []);

  // 接收从报告页或历史页面传递过来的报告内容（保留原始 Markdown 格式）
  useEffect(() => {
    if (location.state?.reportContent) {
      setReportContent(location.state.reportContent);
      message.success(`已导入报告: ${location.state.reportTopic || '未命名'}`);
    }
  }, [location.state]);

  // 滚动到底部
  const scrollToBottom = () => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  };

  useEffect(() => {
    scrollToBottom();
  }, [messages]);

  // 加载历史记录
  useEffect(() => {
    loadHistory();
  }, []);

  const loadHistory = async () => {
    try {
      const response = await historyAPI.getHistory(50);
      if (response.success && response.data) {
        setHistory(response.data.qa_history);
      }
    } catch (error) {
      console.error('加载历史记录失败:', error);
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
          } else if (event.type === 'done' && event.result) {
            setToolStatus('');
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

  return (
    <div style={{ padding: isMobile ? '12px 0' : '24px 0' }}>
      <div style={{ display: 'flex', alignItems: 'center', marginBottom: isMobile ? 12 : 0 }}>
        {isMobile && (
          <Button
            type="text"
            icon={<MenuOutlined />}
            onClick={() => setDrawerOpen(true)}
            style={{ marginRight: 8 }}
          />
        )}
        <Title level={isMobile ? 4 : 2} style={{ margin: 0 }}>
          <RobotOutlined style={{ marginRight: 12 }} />
          智能问答
        </Title>
      </div>
      <div style={{ height: 'calc(100vh - 270px)', display: 'flex', flexDirection: 'column', overflow: 'hidden' }}>

      <div style={{ display: 'flex', gap: isMobile ? 8 : 12, flex: 1, minHeight: 0 }}>
        {/* 左侧：报告输入 - 移动端用抽屉 */}
        {!isMobile && (
          <Card
            title="报告内容"
            style={{ width: 280, flexShrink: 0, display: 'flex', flexDirection: 'column' }}
            styles={{ body: { padding: 12, flex: 1, overflow: 'hidden', display: 'flex', flexDirection: 'column' }, header: { flexShrink: 0 } }}
            extra={
              <Button
                size="small"
                type="link"
                icon={<EyeOutlined />}
                onClick={() => setShowReportPreview(!showReportPreview)}
                style={{ padding: 0 }}
              >
                {showReportPreview ? '编辑' : '预览'}
              </Button>
            }
          >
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
                placeholder="请粘贴或输入报告内容，AI将基于此内容回答您的问题..."
                value={reportContent}
                onChange={(e) => setReportContent(e.target.value)}
                style={{ resize: 'none', flex: 1 }}
              />
            )}
          </Card>
        )}

        {/* 移动端抽屉 */}
        {isMobile && (
          <Drawer
            title="报告内容"
            placement="left"
            open={drawerOpen}
            onClose={() => setDrawerOpen(false)}
            width={300}
          >
            <div style={{ display: 'flex', flexDirection: 'column', height: '100%' }}>
              <div style={{ marginBottom: 8 }}>
                <Button
                  size="small"
                  type="link"
                  icon={<EyeOutlined />}
                  onClick={() => setShowReportPreview(!showReportPreview)}
                >
                  {showReportPreview ? '编辑' : '预览'}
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
          </Drawer>
        )}

        {/* 中间：对话区域 */}
        <Card
          title="对话"
          style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column' }}
          styles={{ body: { padding: isMobile ? '8px' : '8px 12px', flex: 1, display: 'flex', flexDirection: 'column', overflow: 'hidden' }, header: { flexShrink: 0 } }}
          extra={
            <Button size="small" onClick={handleNewChat}>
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
                          maxWidth: '85%',
                          padding: '10px 14px',
                          borderRadius: 12,
                          backgroundColor:
                            msg.role === 'user' ? '#1890ff' : '#f5f5f5',
                          color: msg.role === 'user' ? '#fff' : '#333',
                          wordBreak: 'break-word',
                          lineHeight: 1.6,
                        }}
                      >
                        <div style={{ marginBottom: 4 }}>
                          {msg.role === 'user' ? (
                            <UserOutlined style={{ marginRight: 8 }} />
                          ) : (
                            <RobotOutlined style={{ marginRight: 8 }} />
                          )}
                          <Text
                            strong
                            style={{
                              color: msg.role === 'user' ? '#fff' : '#333',
                            }}
                          >
                            {msg.role === 'user' ? '用户' : 'AI助手'}
                          </Text>
                        </div>
                        {msg.role === 'user' ? (
                          <div style={{ whiteSpace: 'pre-wrap' }}>{msg.content}</div>
                        ) : (
                          <MarkdownRenderer content={msg.content} variant="compact" />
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

            <div className="chat-input">
              <TextArea
                rows={2}
                placeholder="请输入问题... (Enter发送，Shift+Enter换行)"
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

        {/* 右侧：历史记录 - 移动端隐藏 */}
        {!isMobile && (
          <Card
            title="历史记录"
            style={{ width: 200, flexShrink: 0, display: 'flex', flexDirection: 'column' }}
            styles={{ body: { padding: '4px 0', flex: 1, overflowY: 'auto' }, header: { flexShrink: 0 } }}
            extra={
              <Tag icon={<HistoryOutlined />} color="green" style={{ margin: 0 }}>
                {history.length}
              </Tag>
            }
          >
          <div className="history-list">
            {history.length === 0 ? (
              <Empty description="暂无" image={Empty.PRESENTED_IMAGE_SIMPLE} />
            ) : (
              <List
                dataSource={history.map(normalizeHistoryItem)}
                renderItem={(item) => (
                  <div
                    className="history-item"
                    onClick={() => loadFromHistory(item)}
                    style={{ cursor: 'pointer', padding: '8px 12px', borderBottom: '1px solid #f0f0f0' }}
                  >
                    <div className="history-item-question" style={{ fontSize: 14, marginBottom: 4, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      {item.messages?.[0]?.content || '空对话'}
                    </div>
                    <div style={{ fontSize: 12, color: '#999', display: 'flex', justifyContent: 'space-between' }}>
                      <span>{new Date(item.timestamp).toLocaleString('zh-CN')}</span>
                      <Tag color="blue" style={{ fontSize: 11, lineHeight: '18px', padding: '0 4px' }}>
                        {Math.floor((item.messages?.length || 0) / 2)}轮
                      </Tag>
                    </div>
                  </div>
                )}
              />
            )}
          </div>
        </Card>
        )}
      </div>
      </div>
    </div>
  );
};

export default QAPage;
