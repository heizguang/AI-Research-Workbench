import React from 'react';
import { Alert, Card, Select, Space, Switch, Tag, Typography } from 'antd';
import {
  CodeOutlined,
  FileTextOutlined,
  QuestionCircleOutlined,
  SearchOutlined,
  SettingOutlined,
  ToolOutlined,
} from '@ant-design/icons';
import { ToolInfo } from '../types';

const { Text } = Typography;

const TOOL_GROUPS: Record<string, { label: string; description: string }> = {
  full: { label: '全部工具（推荐）', description: '启用所有可用工具，适合深度开放式研究' },
  report: { label: '报告生成', description: '学术检索 + 文件读写 + 报告生成与引用核验' },
  search_only: { label: '仅搜索调研', description: '仅调用 arXiv / 联网搜索与读文件工具，不生成产物' },
  code: { label: '数据分析', description: '检索 + Python 沙箱计算 + 文件读写' },
  qa: { label: '智能问答', description: '检索 + 读文件 + 引用核验，适合基于报告的追问' },
};

const toolIcons: Record<string, React.ReactNode> = {
  web_search: <SearchOutlined />,
  read_file: <FileTextOutlined />,
  write_file: <FileTextOutlined />,
  run_code: <CodeOutlined />,
  generate_report: <FileTextOutlined />,
  modify_report: <FileTextOutlined />,
  ask_user: <QuestionCircleOutlined />,
};

interface ToolConfigPanelProps {
  tools: ToolInfo[];
  selectedGroup: string;
  onGroupChange: (group: string) => void;
  onToggleTool: (toolName: string) => void;
  togglingTool?: string | null;
  canToggle?: boolean;
}

const ToolConfigPanel: React.FC<ToolConfigPanelProps> = ({
  tools,
  selectedGroup,
  onGroupChange,
  onToggleTool,
  togglingTool,
  canToggle = false,
}) => {
  const currentGroupInfo = TOOL_GROUPS[selectedGroup];

  return (
    <Space direction="vertical" size={16} style={{ width: '100%' }}>
      <Alert
        type="info"
        showIcon
        message={
          canToggle
            ? '工具开关作用于后端全局工具注册中心，修改后立即对后续任务生效。'
            : '您可自由切换下方任务工具分组；全局工具启停开关仅限管理员调整。'
        }
      />

      <Card
        size="small"
        title={
          <Space>
            <SettingOutlined />
            <span>任务工具分组</span>
          </Space>
        }
      >
        <Select
          value={selectedGroup}
          onChange={onGroupChange}
          style={{ width: '100%' }}
          options={Object.entries(TOOL_GROUPS).map(([key, val]) => ({
            value: key,
            label: val.label,
          }))}
        />
        {currentGroupInfo && (
          <Text type="secondary" style={{ display: 'block', marginTop: 8, fontSize: 12 }}>
            {currentGroupInfo.description}
          </Text>
        )}
      </Card>

      <Card size="small" title={`已注册工具（${tools.length}）`}>
        <Space direction="vertical" style={{ width: '100%' }} size={12}>
          {tools.map((tool) => (
            <div
              key={tool.name}
              style={{
                display: 'flex',
                alignItems: 'flex-start',
                justifyContent: 'space-between',
                gap: 12,
                paddingBottom: 10,
                borderBottom: '1px solid #f1f5f9',
              }}
            >
              <div style={{ flex: 1, minWidth: 0 }}>
                <Space size={6} wrap>
                  <span style={{ color: '#4f46e5' }}>{toolIcons[tool.name] || <ToolOutlined />}</span>
                  <Text strong style={{ fontSize: 13 }}>{tool.name}</Text>
                  <Tag color={tool.enabled ? 'success' : 'default'} style={{ fontSize: 11, margin: 0 }}>
                    {tool.enabled ? '开启' : '关闭'}
                  </Tag>
                  <Tag style={{ fontSize: 11, margin: 0 }}>{tool.timeout}s</Tag>
                </Space>
                <Text type="secondary" style={{ display: 'block', fontSize: 12, marginTop: 4 }}>
                  {tool.description}
                </Text>
              </div>
              <Switch
                size="small"
                checked={tool.enabled}
                disabled={!canToggle}
                loading={togglingTool === tool.name}
                onChange={() => onToggleTool(tool.name)}
                aria-label={`切换工具 ${tool.name}`}
              />
            </div>
          ))}
        </Space>
      </Card>
    </Space>
  );
};

export default ToolConfigPanel;
