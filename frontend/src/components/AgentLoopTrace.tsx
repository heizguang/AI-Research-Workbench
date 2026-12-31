import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Button, Collapse, Empty, Space, Spin, Tag, Typography } from 'antd';
import {
  CheckCircleOutlined,
  CodeOutlined,
  ExclamationCircleOutlined,
  FileTextOutlined,
  LoadingOutlined,
  QuestionCircleOutlined,
  SearchOutlined,
  StopOutlined,
  ToolOutlined,
} from '@ant-design/icons';
import { LoopEvent } from '../types';

const { Text, Paragraph } = Typography;

export type TraceStatus = 'running' | 'completed' | 'interrupted' | 'failed' | 'idle';

interface AgentLoopTraceProps {
  events: LoopEvent[];
  status: TraceStatus;
  totalLoops: number;
  maxLoops: number;
  totalTokens?: number;
  onInterrupt?: () => void;
}

interface NormalizedStep {
  kind: 'think' | 'tool' | 'observe' | 'ask_user' | 'done' | 'error' | 'start';
  key: string;
  content?: string;
  tool?: string;
  toolCallId?: string;
  toolInput?: Record<string, any>;
  toolOutput?: string;
  running?: boolean;
}

interface TraceGroup {
  key: string;
  label: string;
  steps: NormalizedStep[];
}

const toolIcons: Record<string, React.ReactNode> = {
  web_search: <SearchOutlined />,
  read_file: <FileTextOutlined />,
  write_file: <FileTextOutlined />,
  run_code: <CodeOutlined />,
  generate_report: <FileTextOutlined />,
  modify_report: <FileTextOutlined />,
  ask_user: <QuestionCircleOutlined />,
};

const statusConfig: Record<TraceStatus, { color: string; label: string }> = {
  running: { color: 'processing', label: '推理中' },
  completed: { color: 'success', label: '已完成' },
  interrupted: { color: 'warning', label: '已停止' },
  failed: { color: 'error', label: '执行失败' },
  idle: { color: 'default', label: '空闲' },
};

const formatTokens = (tokens: number): string => {
  if (tokens >= 1000) return `${(tokens / 1000).toFixed(1)}K`;
  return String(tokens);
};

const AgentLoopTrace: React.FC<AgentLoopTraceProps> = ({
  events,
  status,
  totalLoops,
  maxLoops,
  totalTokens = 0,
  onInterrupt,
}) => {
  const containerRef = useRef<HTMLDivElement>(null);

  // 将事件流归并为按 Loop 或流水线 Stage 分组的结构化步骤（合并连续 think_chunk、配对 tool_call）
  const groups = useMemo<TraceGroup[]>(() => {
    const groupMap = new Map<string, TraceGroup>();
    const orderedKeys: string[] = [];

    const ensureGroup = (key: string, label: string): TraceGroup => {
      let g = groupMap.get(key);
      if (!g) {
        g = { key, label, steps: [] };
        groupMap.set(key, g);
        orderedKeys.push(key);
      }
      return g;
    };

    events.forEach((ev, idx) => {
      const isPipeline = Boolean(ev.stage) && (ev.loop || 0) === 0;
      const groupKey = isPipeline ? `stage:${ev.stage}` : `loop:${ev.loop || 0}`;
      const groupLabel = isPipeline
        ? `阶段 · ${ev.stage}`
        : ev.loop > 0
          ? `第 ${ev.loop} 轮推理`
          : '任务初始化';
      const group = ensureGroup(groupKey, groupLabel);

      if (ev.type === 'think_chunk' || ev.type === 'think') {
        const chunk = ev.content || '';
        if (!chunk) return;
        const last = group.steps[group.steps.length - 1];
        if (last && last.kind === 'think') {
          last.content = (last.content || '') + chunk;
        } else {
          group.steps.push({ kind: 'think', key: `think-${idx}`, content: chunk });
        }
        return;
      }

      if (ev.type === 'tool_call') {
        const matchKey = ev.tool_call_id || `${groupKey}:${ev.tool || 'tool'}`;
        const existing = [...group.steps]
          .reverse()
          .find((s) => s.kind === 'tool' && (s.toolCallId === matchKey || (!ev.tool_call_id && s.tool === ev.tool && s.running)));
        if (existing) {
          if (ev.tool_input) existing.toolInput = ev.tool_input;
          if (ev.tool_output !== undefined) {
            existing.toolOutput = ev.tool_output;
            existing.running = false;
          }
          if (ev.content) existing.content = ev.content;
        } else {
          group.steps.push({
            kind: 'tool',
            key: `tool-${idx}`,
            tool: ev.tool,
            toolCallId: matchKey,
            toolInput: ev.tool_input,
            toolOutput: ev.tool_output,
            content: ev.content,
            running: ev.tool_output === undefined,
          });
        }
        return;
      }

      if (ev.type === 'observe') {
        group.steps.push({ kind: 'observe', key: `obs-${idx}`, tool: ev.tool, content: ev.content });
      } else if (ev.type === 'ask_user') {
        group.steps.push({ kind: 'ask_user', key: `ask-${idx}`, content: ev.content });
      } else if (ev.type === 'done') {
        group.steps.push({ kind: 'done', key: `done-${idx}`, content: ev.status });
      } else if (ev.type === 'error') {
        group.steps.push({ kind: 'error', key: `err-${idx}`, content: ev.content });
      } else if (ev.type === 'start') {
        group.steps.push({ kind: 'start', key: `start-${idx}`, content: ev.content });
      }
    });

    return orderedKeys.map((k) => groupMap.get(k)!);
  }, [events]);

  const [activeKeys, setActiveKeys] = useState<string[]>([]);
  const lastGroupKey = groups[groups.length - 1]?.key;

  // 新轮次或新阶段到达时自动展开最新项
  useEffect(() => {
    if (lastGroupKey) {
      setActiveKeys((prev) => (prev.includes(lastGroupKey) ? prev : [...prev.slice(-2), lastGroupKey]));
    }
  }, [lastGroupKey]);

  useEffect(() => {
    if (containerRef.current && status === 'running') {
      containerRef.current.scrollTop = containerRef.current.scrollHeight;
    }
  }, [events.length, status]);

  if (events.length === 0 && status === 'idle') {
    return (
      <div style={{ padding: 20, textAlign: 'center' }}>
        <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="等待任务开始..." />
      </div>
    );
  }

  const collapseItems = groups.map((group, gIdx) => {
    const isLastGroup = gIdx === groups.length - 1;
    const isActiveGroup = isLastGroup && status === 'running';
    const isInterruptedGroup = isLastGroup && status === 'interrupted';
    const isFailedGroup = isLastGroup && status === 'failed';
    return {
      key: group.key,
      label: (
        <Space size={8}>
          {isActiveGroup ? (
            <Spin indicator={<LoadingOutlined style={{ fontSize: 13 }} spin />} size="small" />
          ) : isInterruptedGroup ? (
            <StopOutlined style={{ color: '#d97706', fontSize: 13 }} />
          ) : isFailedGroup ? (
            <ExclamationCircleOutlined style={{ color: '#dc2626', fontSize: 13 }} />
          ) : (
            <CheckCircleOutlined style={{ color: '#16a34a', fontSize: 13 }} />
          )}
          <Text strong style={{ fontSize: 13 }}>
            {group.label}
          </Text>
          <Text type="secondary" style={{ fontSize: 12 }}>
            {group.steps.length} 步
          </Text>
        </Space>
      ),
      children: (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8, paddingLeft: 6 }}>
          {group.steps.map((step) => {
            if (step.kind === 'think') {
              return (
                <Paragraph
                  key={step.key}
                  style={{
                    fontSize: 12,
                    color: '#475569',
                    margin: 0,
                    whiteSpace: 'pre-wrap',
                    background: '#f8fafc',
                    padding: '6px 10px',
                    borderRadius: 6,
                    borderLeft: '3px solid #94a3b8',
                  }}
                  ellipsis={{ rows: 4, expandable: true, symbol: '展开' }}
                >
                  {step.content}
                </Paragraph>
              );
            }

            if (step.kind === 'tool') {
              const isStillRunning = Boolean(step.running && status === 'running');
              const wasInterrupted = Boolean(step.running && status === 'interrupted');
              const wasTerminated = Boolean(step.running && status === 'failed');
              const tagColor = isStillRunning
                ? 'processing'
                : wasInterrupted
                  ? 'warning'
                  : wasTerminated
                    ? 'error'
                    : 'blue';
              const displayContent = wasInterrupted
                ? '任务已停止，工具调用已中止'
                : wasTerminated
                  ? '任务异常终止'
                  : step.content;

              return (
                <div
                  key={step.key}
                  style={{
                    padding: '8px 10px',
                    borderRadius: 6,
                    border: '1px solid #e2e8f0',
                    background: '#ffffff',
                  }}
                >
                  <Space size={6} style={{ marginBottom: 4 }} wrap>
                    <Tag color={tagColor} style={{ margin: 0, fontSize: 11 }}>
                      {isStillRunning ? (
                        <LoadingOutlined spin style={{ marginRight: 4 }} />
                      ) : wasInterrupted ? (
                        <StopOutlined style={{ marginRight: 4 }} />
                      ) : wasTerminated ? (
                        <ExclamationCircleOutlined style={{ marginRight: 4 }} />
                      ) : (
                        toolIcons[step.tool || ''] || <ToolOutlined />
                      )}
                      {' '}{step.tool}
                      {wasInterrupted ? ' (已中止)' : wasTerminated ? ' (已终止)' : ''}
                    </Tag>
                    {displayContent && (
                      <Text type="secondary" style={{ fontSize: 11 }}>
                        {displayContent}
                      </Text>
                    )}
                  </Space>
                  {step.toolInput && Object.keys(step.toolInput).length > 0 && (
                    <Paragraph
                      style={{ fontSize: 11, color: '#64748b', margin: '2px 0' }}
                      ellipsis={{ rows: 2, expandable: true, symbol: '展开参数' }}
                    >
                      参数: {JSON.stringify(step.toolInput)}
                    </Paragraph>
                  )}
                  {step.toolOutput && (
                    <Paragraph
                      style={{ fontSize: 11, color: '#15803d', margin: '2px 0 0' }}
                      ellipsis={{ rows: 2, expandable: true, symbol: '展开结果' }}
                    >
                      输出: {step.toolOutput}
                    </Paragraph>
                  )}
                </div>
              );
            }

            if (step.kind === 'ask_user') {
              return (
                <Tag key={step.key} color="purple" icon={<QuestionCircleOutlined />} style={{ width: 'fit-content' }}>
                  向用户提问: {step.content}
                </Tag>
              );
            }

            if (step.kind === 'observe') {
              return (
                <Text key={step.key} type="secondary" style={{ fontSize: 11 }}>
                  {step.content}
                </Text>
              );
            }

            if (step.kind === 'done') {
              return (
                <Tag key={step.key} color="success" icon={<CheckCircleOutlined />} style={{ width: 'fit-content' }}>
                  执行结束{step.content ? ` (${step.content})` : ''}
                </Tag>
              );
            }

            if (step.kind === 'error') {
              return (
                <Tag key={step.key} color="error" icon={<ExclamationCircleOutlined />} style={{ width: 'fit-content' }}>
                  {step.content || '执行出错'}
                </Tag>
              );
            }

            return (
              <Text key={step.key} type="secondary" style={{ fontSize: 12 }}>
                {step.content}
              </Text>
            );
          })}
        </div>
      ),
    };
  });

  const cfg = statusConfig[status] || statusConfig.idle;

  return (
    <div style={{ border: '1px solid #e2e8f0', borderRadius: 8, overflow: 'hidden', background: '#fff' }}>
      <div
        style={{
          padding: '8px 12px',
          borderBottom: '1px solid #f1f5f9',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          background: '#f8fafc',
        }}
      >
        <Space size={8} wrap>
          <Tag color={cfg.color} style={{ margin: 0 }}>
            {status === 'running' && <LoadingOutlined spin style={{ marginRight: 4 }} />}
            {status === 'completed' && <CheckCircleOutlined style={{ marginRight: 4 }} />}
            {status === 'interrupted' && <StopOutlined style={{ marginRight: 4 }} />}
            {status === 'failed' && <ExclamationCircleOutlined style={{ marginRight: 4 }} />}
            {cfg.label}
          </Tag>
          <Text type="secondary" style={{ fontSize: 12 }}>
            轮次 {totalLoops}/{maxLoops}
            {totalTokens > 0 ? ` · Token ${formatTokens(totalTokens)}` : ''}
          </Text>
        </Space>
        {status === 'running' && onInterrupt && (
          <Button type="primary" danger size="small" icon={<StopOutlined />} onClick={onInterrupt}>
            停止生成
          </Button>
        )}
      </div>

      <div ref={containerRef} style={{ maxHeight: 280, overflowY: 'auto', padding: '4px 8px' }}>
        <Collapse
          ghost
          size="small"
          activeKey={activeKeys}
          onChange={(keys) => setActiveKeys(Array.isArray(keys) ? keys.map(String) : [String(keys)])}
          items={collapseItems}
        />
      </div>
    </div>
  );
};

export default AgentLoopTrace;
