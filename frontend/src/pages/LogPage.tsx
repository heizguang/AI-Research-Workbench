import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Button,
  Card,
  Empty,
  Input,
  Segmented,
  Select,
  Space,
  Spin,
  Switch,
  Tag,
  Typography,
  message,
} from 'antd';
import {
  ClearOutlined,
  DownloadOutlined,
  ReloadOutlined,
  SearchOutlined,
} from '@ant-design/icons';
import { logAPI } from '../services/api';
import { useResponsive } from '../hooks/useResponsive';

const { Text } = Typography;

type LogLevelFilter = 'ALL' | 'ERROR' | 'WARN' | 'INFO' | 'DEBUG';

const detectLogLevel = (line: string): Exclude<LogLevelFilter, 'ALL'> | 'OTHER' => {
  if (/\b(ERROR|CRITICAL|FATAL|EXCEPTION)\b/.test(line)) return 'ERROR';
  if (/\b(WARNING|WARN)\b/.test(line)) return 'WARN';
  if (/\bINFO\b/.test(line)) return 'INFO';
  if (/\bDEBUG\b/.test(line)) return 'DEBUG';
  return 'OTHER';
};

const LEVEL_COLORS: Record<string, string> = {
  ERROR: '#f87171',
  WARN: '#fbbf24',
  INFO: '#4ade80',
  DEBUG: '#60a5fa',
  OTHER: '#e2e8f0',
};

const LogPage: React.FC = () => {
  const { isMobile } = useResponsive();

  const [loading, setLoading] = useState(false);
  const [logs, setLogs] = useState<string[]>([]);
  const [logType, setLogType] = useState<'backend' | 'frontend'>('backend');
  const [lineCount, setLineCount] = useState<number>(200);
  const [levelFilter, setLevelFilter] = useState<LogLevelFilter>('ALL');
  const [keyword, setKeyword] = useState('');
  const [autoRefresh, setAutoRefresh] = useState(false);
  const [wrapLines, setWrapLines] = useState(true);
  const [fileExists, setFileExists] = useState<boolean>(true);
  const [totalLines, setTotalLines] = useState(0);
  const logContainerRef = useRef<HTMLDivElement>(null);
  const refreshTimerRef = useRef<NodeJS.Timeout | null>(null);

  const loadLogs = useCallback(
    async (showLoading = true) => {
      if (showLoading) setLoading(true);
      try {
        const response = await logAPI.getLogs(lineCount, logType);
        if (response.success && response.data) {
          setLogs(response.data.lines || []);
          setTotalLines(response.data.total_lines || 0);
          setFileExists(response.data.exists !== false);
        }
      } catch (error) {
        console.error('加载日志失败:', error);
      } finally {
        if (showLoading) setLoading(false);
      }
    },
    [logType, lineCount],
  );

  useEffect(() => {
    loadLogs();
  }, [loadLogs]);

  useEffect(() => {
    if (autoRefresh) {
      refreshTimerRef.current = setInterval(() => {
        loadLogs(false);
      }, 3000);
    } else if (refreshTimerRef.current) {
      clearInterval(refreshTimerRef.current);
      refreshTimerRef.current = null;
    }

    return () => {
      if (refreshTimerRef.current) {
        clearInterval(refreshTimerRef.current);
        refreshTimerRef.current = null;
      }
    };
  }, [autoRefresh, loadLogs]);

  const filteredLogs = useMemo(() => {
    const kw = keyword.trim().toLowerCase();
    return logs.filter((line) => {
      if (levelFilter !== 'ALL' && detectLogLevel(line) !== levelFilter) {
        return false;
      }
      if (kw && !line.toLowerCase().includes(kw)) {
        return false;
      }
      return true;
    });
  }, [logs, levelFilter, keyword]);

  useEffect(() => {
    if (logContainerRef.current && autoRefresh) {
      logContainerRef.current.scrollTop = logContainerRef.current.scrollHeight;
    }
  }, [filteredLogs, autoRefresh]);

  const handleDownload = () => {
    const content = filteredLogs.join('\n');
    const blob = new Blob([content], { type: 'text/plain;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${logType}_log_${new Date().toISOString().slice(0, 10)}.txt`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
    message.success('日志已下载');
  };

  const handleClearDisplay = () => {
    setLogs([]);
    message.info('已清空当前视图（不影响日志文件）');
  };

  return (
    <div style={{ height: 'calc(100vh - 144px)', display: 'flex', flexDirection: 'column' }}>
      <Card
        style={{ flex: 1, display: 'flex', flexDirection: 'column', minHeight: 0 }}
        styles={{
          body: {
            flex: 1,
            display: 'flex',
            flexDirection: 'column',
            minHeight: 0,
            padding: isMobile ? 12 : 16,
            gap: 12,
          },
        }}
      >
        {/* 第一行：数据源、行数、开关与操作 */}
        <div
          style={{
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            flexWrap: 'wrap',
            gap: 10,
          }}
        >
          <Space wrap size={8}>
            <Select
              value={logType}
              onChange={(v) => setLogType(v)}
              style={{ width: 112 }}
              size={isMobile ? 'small' : 'middle'}
              options={[
                { label: '后端日志', value: 'backend' },
                { label: '前端日志', value: 'frontend' },
              ]}
            />
            <Select
              value={lineCount}
              onChange={(v) => setLineCount(v)}
              style={{ width: 108 }}
              size={isMobile ? 'small' : 'middle'}
              options={[
                { label: '最近 100 行', value: 100 },
                { label: '最近 200 行', value: 200 },
                { label: '最近 500 行', value: 500 },
                { label: '最近 1000 行', value: 1000 },
              ]}
            />
            <Tag color={logType === 'backend' ? 'geekblue' : 'cyan'} style={{ margin: 0 }}>
              显示 {filteredLogs.length} / 总计 {totalLines} 行
            </Tag>
          </Space>

          <Space wrap size={8}>
            <Text style={{ fontSize: 12 }}>
              自动刷新{' '}
              <Switch checked={autoRefresh} onChange={setAutoRefresh} size="small" />
            </Text>
            <Text style={{ fontSize: 12 }}>
              自动换行{' '}
              <Switch checked={wrapLines} onChange={setWrapLines} size="small" />
            </Text>
            <Button
              icon={<ReloadOutlined />}
              onClick={() => loadLogs()}
              loading={loading}
              size={isMobile ? 'small' : 'middle'}
              aria-label="刷新日志"
            >
              {isMobile ? '' : '刷新'}
            </Button>
            <Button
              icon={<DownloadOutlined />}
              onClick={handleDownload}
              disabled={filteredLogs.length === 0}
              size={isMobile ? 'small' : 'middle'}
              aria-label="下载日志"
            >
              {isMobile ? '' : '导出'}
            </Button>
            <Button
              icon={<ClearOutlined />}
              onClick={handleClearDisplay}
              size={isMobile ? 'small' : 'middle'}
              aria-label="清空视图"
            >
              {isMobile ? '' : '清空'}
            </Button>
          </Space>
        </div>

        {/* 第二行：级别筛选胶囊与关键词搜索 */}
        <div
          style={{
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            flexWrap: 'wrap',
            gap: 10,
          }}
        >
          <Segmented
            size="small"
            value={levelFilter}
            onChange={(val) => setLevelFilter(val as LogLevelFilter)}
            options={[
              { label: '全部', value: 'ALL' },
              { label: 'ERROR', value: 'ERROR' },
              { label: 'WARN', value: 'WARN' },
              { label: 'INFO', value: 'INFO' },
              { label: 'DEBUG', value: 'DEBUG' },
            ]}
          />
          <Input
            size="small"
            prefix={<SearchOutlined style={{ color: '#94a3b8' }} />}
            placeholder="过滤关键词（如 task_id、LLM、工具名）..."
            value={keyword}
            onChange={(e) => setKeyword(e.target.value)}
            allowClear
            style={{ width: isMobile ? '100%' : 280 }}
          />
        </div>

        {/* 高对比度暗黑终端日志视口 */}
        <div
          ref={logContainerRef}
          style={{
            flex: 1,
            minHeight: 0,
            overflow: 'auto',
            borderRadius: 8,
            border: '1px solid #1e293b',
            backgroundColor: '#0f172a',
            padding: '8px 0',
            fontFamily: "'JetBrains Mono', Monaco, Menlo, Consolas, monospace",
            fontSize: 12,
            lineHeight: 1.65,
          }}
        >
          {loading && logs.length === 0 ? (
            <div style={{ textAlign: 'center', padding: 56 }}>
              <Spin size="large" />
            </div>
          ) : !fileExists ? (
            <div style={{ padding: 56 }}>
              <Empty
                description={
                  <span style={{ color: '#94a3b8' }}>
                    {logType === 'frontend'
                      ? '未检测到 frontend.log（开发模式下前端日志输出在控制台）'
                      : '未检测到 backend.log，后端启动写入后刷新即可查看'}
                  </span>
                }
              />
            </div>
          ) : filteredLogs.length === 0 ? (
            <div style={{ padding: 56 }}>
              <Empty
                description={
                  <span style={{ color: '#94a3b8' }}>
                    {logs.length === 0 ? '日志文件暂无内容' : '当前筛选条件下无匹配日志'}
                  </span>
                }
              />
            </div>
          ) : (
            filteredLogs.map((line, index) => {
              const level = detectLogLevel(line);
              const color = LEVEL_COLORS[level];
              const timestampMatch = line.match(/\d{4}-\d{2}-\d{2}[\sT]\d{2}:\d{2}:\d{2}/);
              const timestamp = timestampMatch ? timestampMatch[0] : '';
              const rest = timestamp ? line.replace(timestamp, '').trim() : line;

              return (
                <div
                  key={index}
                  style={{
                    padding: '2px 12px',
                    backgroundColor: index % 2 === 0 ? 'rgba(255, 255, 255, 0.02)' : 'transparent',
                    whiteSpace: wrapLines ? 'pre-wrap' : 'pre',
                    wordBreak: wrapLines ? 'break-word' : 'normal',
                  }}
                >
                  <span style={{ color: '#475569', marginRight: 10, userSelect: 'none' }}>
                    {String(index + 1).padStart(4, '0')}
                  </span>
                  {timestamp && (
                    <span style={{ color: '#38bdf8', marginRight: 10 }}>{timestamp}</span>
                  )}
                  <span style={{ color }}>{rest}</span>
                </div>
              );
            })
          )}
        </div>
      </Card>
    </div>
  );
};

export default LogPage;
