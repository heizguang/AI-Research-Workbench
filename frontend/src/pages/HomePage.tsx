import React, { useEffect, useState } from 'react';
import { Button, Card, Col, Input, List, Row, Space, Tag, Typography } from 'antd';
import {
  ArrowRightOutlined,
  ClockCircleOutlined,
  CloudOutlined,
  FilePptOutlined,
  FileTextOutlined,
  QuestionCircleOutlined,
  RocketOutlined,
  SearchOutlined,
} from '@ant-design/icons';
import { useNavigate } from 'react-router-dom';
import { reportAPI } from '../services/api';
import { useResponsive } from '../hooks/useResponsive';

const { Title, Paragraph, Text } = Typography;

const SAMPLE_TOPICS = [
  '2026 大模型 Agent 工程架构与主流框架对比',
  '国产算力与推理优化最新进展调研',
  '企业级 RAG 检索增强生成最佳实践',
];

const HomePage: React.FC = () => {
  const { isMobile } = useResponsive();
  const navigate = useNavigate();
  const [quickTopic, setQuickTopic] = useState('');
  const [recentReports, setRecentReports] = useState<any[]>([]);

  useEffect(() => {
    let active = true;
    reportAPI
      .list(4, 0)
      .then((res) => {
        if (active && res.success && Array.isArray(res.data)) {
          setRecentReports(res.data);
        }
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, []);

  const handleQuickStart = (topic?: string) => {
    const trimmed = (topic ?? quickTopic).trim();
    if (trimmed) {
      navigate('/report', { state: { initialTopic: trimmed } });
    } else {
      navigate('/report');
    }
  };

  const features = [
    {
      icon: <SearchOutlined style={{ fontSize: 28, color: '#4f46e5' }} />,
      bg: '#eef2ff',
      title: '多源研究报告',
      description: 'Agent Loop 自主规划搜索、抓取信源并撰写带真实参考链接的深度 Markdown 报告',
      action: () => navigate('/report'),
    },
    {
      icon: <FileTextOutlined style={{ fontSize: 28, color: '#0284c7' }} />,
      bg: '#e0f2fe',
      title: '文档解析与洞察',
      description: '上传 PDF / Word / 图片自动 OCR 解析，可按需叠加实时联网补充生成专业报告',
      action: () => navigate('/report'),
    },
    {
      icon: <QuestionCircleOutlined style={{ fontSize: 28, color: '#ea580c' }} />,
      bg: '#ffedd5',
      title: '报告智能问答',
      description: '围绕报告内容展开多轮追问，AI 自动识别上下文缺口并按需联网检索补充',
      action: () => navigate('/qa'),
    },
    {
      icon: <FilePptOutlined style={{ fontSize: 28, color: '#dc2626' }} />,
      bg: '#fee2e2',
      title: '一键 PPT 制作',
      description: '将研究报告结构化拆分为多页幻灯片，支持多种模板、画幅与配色方案导出',
      action: () => navigate('/ppt'),
    },
  ];

  const steps = [
    { num: '01', title: '设定主题或上传文档', desc: '输入研究主题，或直接上传本地 PDF/Word/Markdown 资料' },
    { num: '02', title: 'Agent 自主检索推理', desc: 'ReAct 循环实时推送思考、搜索与工具调用轨迹，随时可控' },
    { num: '03', title: '审阅编辑与多轮问答', desc: '支持直接编辑、AI 定向修改以及基于报告上下文深度追问' },
    { num: '04', title: '多格式导出交付', desc: '一键导出 Markdown、Word、PDF 或自动排版生成 PPTX' },
  ];

  return (
    <div style={{ padding: isMobile ? '8px 0' : '12px 4px' }}>
      {/* Hero 快速启动区 */}
      <div
        style={{
          padding: isMobile ? '24px 16px' : '40px 32px',
          borderRadius: 16,
          background: 'linear-gradient(135deg, #eef2ff 0%, #f0f9ff 60%, #ffffff 100%)',
          border: '1px solid #e0e7ff',
          marginBottom: 28,
          textAlign: 'center',
        }}
      >
        <Tag color="geekblue" style={{ marginBottom: 12, borderRadius: 999, padding: '2px 12px' }}>
          <RocketOutlined style={{ marginRight: 6 }} />
          ReAct Agent Loop 自主研究引擎
        </Tag>
        <Title level={isMobile ? 3 : 2} style={{ margin: '0 0 10px', color: '#0f172a' }}>
          从一个问题出发，自动完成调研、写作与演示
        </Title>
        <Paragraph style={{ fontSize: isMobile ? 14 : 15, color: '#475569', maxWidth: 640, margin: '0 auto 24px' }}>
          输入你想研究的主题，或直接进入工作台上传文档，Agent 将透明展示每一步检索、推理与工具调用过程。
        </Paragraph>

        <div style={{ maxWidth: 640, margin: '0 auto 16px' }}>
          <Input.Search
            size="large"
            value={quickTopic}
            onChange={(e) => setQuickTopic(e.target.value)}
            placeholder="输入研究主题，例如：2026 多模态大模型技术演进与落地场景..."
            enterButton={
              <Button type="primary" icon={<ArrowRightOutlined />}>
                开始生成报告
              </Button>
            }
            onSearch={(val) => handleQuickStart(val)}
          />
        </div>

        <Space wrap size={[8, 8]} style={{ justifyContent: 'center' }}>
          <Text type="secondary" style={{ fontSize: 12 }}>试试示例：</Text>
          {SAMPLE_TOPICS.map((topic) => (
            <Tag
              key={topic}
              style={{ cursor: 'pointer', borderRadius: 999, background: '#ffffff' }}
              onClick={() => handleQuickStart(topic)}
            >
              {topic}
            </Tag>
          ))}
        </Space>
      </div>

      {/* 核心能力矩阵 */}
      <Row gutter={[16, 16]} style={{ marginBottom: 28 }}>
        {features.map((feature) => (
          <Col xs={24} sm={12} lg={6} key={feature.title}>
            <Card
              hoverable
              onClick={feature.action}
              style={{ height: '100%' }}
              styles={{ body: { display: 'flex', flexDirection: 'column', height: '100%' } }}
            >
              <div
                style={{
                  width: 48,
                  height: 48,
                  borderRadius: 12,
                  background: feature.bg,
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  marginBottom: 14,
                }}
              >
                {feature.icon}
              </div>
              <Title level={5} style={{ margin: '0 0 8px' }}>
                {feature.title}
              </Title>
              <Paragraph type="secondary" style={{ margin: 0, fontSize: 13, flex: 1 }}>
                {feature.description}
              </Paragraph>
            </Card>
          </Col>
        ))}
      </Row>

      {/* 最近报告 + 工作流程 */}
      <Row gutter={[16, 16]}>
        {recentReports.length > 0 && (
          <Col xs={24} lg={10}>
            <Card
              title={
                <Space>
                  <ClockCircleOutlined style={{ color: '#4f46e5' }} />
                  <span>最近生成的报告</span>
                </Space>
              }
              extra={
                <Button type="link" size="small" onClick={() => navigate('/history')}>
                  全部历史
                </Button>
              }
              style={{ height: '100%' }}
            >
              <List
                size="small"
                dataSource={recentReports}
                renderItem={(item) => (
                  <List.Item
                    actions={[
                      <Button
                        key="open"
                        type="link"
                        size="small"
                        onClick={() => navigate('/history')}
                      >
                        查看
                      </Button>,
                    ]}
                  >
                    <List.Item.Meta
                      title={<Text ellipsis style={{ maxWidth: 220 }}>{item.topic}</Text>}
                      description={
                        <Text type="secondary" style={{ fontSize: 12 }}>
                          {item.created_at ? new Date(item.created_at).toLocaleString('zh-CN') : ''}
                        </Text>
                      }
                    />
                  </List.Item>
                )}
              />
            </Card>
          </Col>
        )}

        <Col xs={24} lg={recentReports.length > 0 ? 14 : 24}>
          <Card
            title={
              <Space>
                <CloudOutlined style={{ color: '#0284c7' }} />
                <span>四步完成专业研究交付</span>
              </Space>
            }
            style={{ height: '100%' }}
          >
            <Row gutter={[12, 12]}>
              {steps.map((step) => (
                <Col xs={24} sm={12} key={step.num}>
                  <div
                    style={{
                      padding: 14,
                      borderRadius: 10,
                      background: '#f8fafc',
                      border: '1px solid #f1f5f9',
                      height: '100%',
                    }}
                  >
                    <Tag color="geekblue" style={{ marginBottom: 8 }}>{step.num}</Tag>
                    <div style={{ fontWeight: 600, fontSize: 14, color: '#0f172a', marginBottom: 4 }}>
                      {step.title}
                    </div>
                    <Text type="secondary" style={{ fontSize: 12 }}>
                      {step.desc}
                    </Text>
                  </div>
                </Col>
              ))}
            </Row>
          </Card>
        </Col>
      </Row>
    </div>
  );
};

export default HomePage;
