import React, { useEffect, useState } from 'react';
import { Button, Card, Col, Input, List, Row, Space, Tag, Typography, message } from 'antd';
import {
  ArrowRightOutlined,
  BookOutlined,
  ClockCircleOutlined,
  ExperimentOutlined,
  FileTextOutlined,
  QuestionCircleOutlined,
  RocketOutlined,
  SafetyCertificateOutlined,
} from '@ant-design/icons';
import { useNavigate } from 'react-router-dom';
import { reportAPI } from '../services/api';
import { useResponsive } from '../hooks/useResponsive';
import { ResearchMode } from '../types';
import { formatShanghaiDateTime } from '../utils';

const { Title, Paragraph, Text } = Typography;

interface SampleStarter {
  label: string;
  mode: ResearchMode;
  topic: string;
  arxivIds?: string[];
  tag: string;
  color: string;
}

const SAMPLE_STARTERS: SampleStarter[] = [
  {
    label: '精读 Attention Is All You Need (1706.03762)',
    mode: 'single_paper',
    topic: 'Attention Is All You Need 深度精读',
    arxivIds: ['1706.03762'],
    tag: '单篇精读',
    color: 'blue',
  },
  {
    label: '横向对比 ReAct (2210.03629) vs Tree of Thoughts (2305.10601)',
    mode: 'paper_compare',
    topic: 'ReAct 与 Tree of Thoughts Agent 推理范式对比',
    arxivIds: ['2210.03629', '2305.10601'],
    tag: '多篇对比',
    color: 'purple',
  },
  {
    label: 'LLM Agent Memory & Tool Calling 文献综述',
    mode: 'literature_review',
    topic: 'LLM Agent Memory and Tool Calling Architecture Survey',
    tag: '领域综述',
    color: 'cyan',
  },
];

const MODE_LABELS: Record<string, { text: string; color: string }> = {
  single_paper: { text: '单篇精读', color: 'blue' },
  paper_compare: { text: '多篇对比', color: 'purple' },
  literature_review: { text: '文献综述', color: 'cyan' },
  document: { text: '论文/文档', color: 'geekblue' },
  ai: { text: '研究报告', color: 'default' },
};

const HomePage: React.FC = () => {
  const { isMobile } = useResponsive();
  const navigate = useNavigate();
  const [quickInput, setQuickInput] = useState('');
  const [recentReports, setRecentReports] = useState<any[]>([]);

  useEffect(() => {
    let active = true;
    reportAPI
      .list(5, 0)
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

  const handleQuickStart = (rawValue?: string) => {
    const trimmed = (rawValue ?? quickInput).trim();
    if (!trimmed) {
      message.warning('请输入 arXiv ID 或研究主题，或点击下方快速体验示例');
      return;
    }
    const idMatches = trimmed.match(/\b\d{4}\.\d{4,5}(?:v\d+)?\b/gi);
    if (idMatches && idMatches.length > 0) {
      const uniqueIds = Array.from(new Set(idMatches.map((id) => id.replace(/v\d+$/i, ''))));
      navigate('/report', {
        state: {
          initialResearchMode: uniqueIds.length >= 2 ? 'paper_compare' : 'single_paper',
          initialArxivIds: uniqueIds,
          initialTopic: uniqueIds.length >= 2 ? `多论文对比: ${uniqueIds.join(' vs ')}` : `arXiv:${uniqueIds[0]} 深度精读`,
        },
      });
      return;
    }
    navigate('/report', {
      state: {
        initialResearchMode: 'literature_review',
        initialTopic: trimmed,
      },
    });
  };

  const handleStarterClick = (starter: SampleStarter) => {
    navigate('/report', {
      state: {
        initialResearchMode: starter.mode,
        initialTopic: starter.topic,
        initialArxivIds: starter.arxivIds || [],
      },
    });
  };

  const features = [
    {
      icon: <BookOutlined style={{ fontSize: 26, color: '#4f46e5' }} />,
      bg: '#eef2ff',
      title: 'arXiv 检索与双栏精读',
      description: '直连 arXiv API 检索并加入论文篮，自动执行双栏 PDF 坐标重排、章节切分、[P页码] 锚点标注与 References 降噪',
      action: () => navigate('/report', { state: { initialResearchMode: 'single_paper' } }),
    },
    {
      icon: <ExperimentOutlined style={{ fontSize: 26, color: '#7c3aed' }} />,
      bg: '#f3e8ff',
      title: '多论文横向对比矩阵',
      description: '同时导入多篇 arXiv 论文或本地 PDF，自动抽取架构/数据集/指标/开销对比表，沙箱计算相对提升率',
      action: () => navigate('/report', { state: { initialResearchMode: 'paper_compare' } }),
    },
    {
      icon: <SafetyCertificateOutlined style={{ fontSize: 26, color: '#0284c7' }} />,
      bg: '#e0f2fe',
      title: '引用溯源核验 + BibTeX',
      description: '自动核验文中每处 [arXiv:ID] 是否真实存在于检索证据池，标出疑似幻觉引用并一键导出 .bib 文件',
      action: () => navigate('/report', { state: { initialResearchMode: 'literature_review' } }),
    },
    {
      icon: <QuestionCircleOutlined style={{ fontSize: 26, color: '#0d9488' }} />,
      bg: '#ccfbf1',
      title: '论文深度追问与归档',
      description: '围绕精读笔记或文献综述发起多轮技术追问，拆解方法细节与消融实验，并按账号归档回溯',
      action: () => navigate('/qa'),
    },
  ];

  const pipelineSteps = [
    { num: '01', title: 'arXiv 检索 / 多 PDF 导入', desc: '粘贴 arXiv ID、在线检索加入论文篮，或直接拖拽多份本地论文 PDF' },
    { num: '02', title: '双栏结构化解析降噪', desc: '按几何坐标恢复双栏阅读顺序，自动切分章节并剥离尾部 References 噪音' },
    { num: '03', title: 'Agent 推理 + 引用核验', desc: '实时展示 ReAct 轨迹、沙箱数值计算，自动核验引用溯源率并生成 BibTeX' },
    { num: '04', title: '追问深挖与多格式归档', desc: '一键导出 Markdown/Word/PDF/.bib，或直接转入论文多轮追问与个人归档' },
  ];

  return (
    <div style={{ padding: isMobile ? '8px 0' : '12px 4px' }}>
      {/* Hero 快速启动区 */}
      <div
        style={{
          padding: isMobile ? '24px 16px' : '40px 32px',
          borderRadius: 16,
          background: 'linear-gradient(135deg, #eef2ff 0%, #f0f9ff 58%, #ffffff 100%)',
          border: '1px solid #e0e7ff',
          marginBottom: 24,
          textAlign: 'center',
        }}
      >
        <Tag color="geekblue" style={{ marginBottom: 12, borderRadius: 999, padding: '2px 12px' }}>
          <RocketOutlined style={{ marginRight: 6 }} />
          PaperPilot · 学术论文精读与综述 Agent 引擎
        </Tag>
        <Title level={isMobile ? 3 : 2} style={{ margin: '0 0 10px', color: '#0f172a' }}>
          从 arXiv 检索、双栏精读对比到文献综述一站交付
        </Title>
        <Paragraph style={{ fontSize: isMobile ? 14 : 15, color: '#475569', maxWidth: 680, margin: '0 auto 24px' }}>
          直接输入 arXiv ID（如 <code>1706.03762</code> 或多个 ID 对比）或领域综述主题，Agent 将自主完成论文检索、双栏章节解析、引用溯源核验与 BibTeX 导出。
        </Paragraph>

        <div style={{ maxWidth: 680, margin: '0 auto 16px' }}>
          <Input.Search
            size="large"
            value={quickInput}
            onChange={(e) => setQuickInput(e.target.value)}
            placeholder="输入 arXiv ID（如 2210.03629, 2305.10601）或研究综述主题..."
            enterButton={
              <Button type="primary" icon={<ArrowRightOutlined />}>
                开始论文研究
              </Button>
            }
            onSearch={(val) => handleQuickStart(val)}
          />
        </div>

        <Space wrap size={[8, 8]} style={{ justifyContent: 'center' }}>
          <Text type="secondary" style={{ fontSize: 12 }}>快速体验：</Text>
          {SAMPLE_STARTERS.map((item) => (
            <Tag
              key={item.label}
              color={item.color}
              style={{ cursor: 'pointer', borderRadius: 999, padding: '2px 10px' }}
              onClick={() => handleStarterClick(item)}
            >
              <strong>[{item.tag}]</strong> {item.label}
            </Tag>
          ))}
        </Space>
      </div>

      {/* 核心学术能力矩阵 */}
      <Row gutter={[16, 16]} style={{ marginBottom: 24 }}>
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
                  width: 46,
                  height: 46,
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

      {/* 最近精读归档 + 工程流水线 */}
      <Row gutter={[16, 16]}>
        {recentReports.length > 0 && (
          <Col xs={24} lg={10}>
            <Card
              title={
                <Space>
                  <ClockCircleOutlined style={{ color: '#4f46e5' }} />
                  <span>最近精读与综述归档</span>
                </Space>
              }
              extra={
                <Button type="link" size="small" onClick={() => navigate('/history')}>
                  全部归档
                </Button>
              }
              style={{ height: '100%' }}
            >
              <List
                size="small"
                dataSource={recentReports}
                renderItem={(item) => {
                  const modeMeta = MODE_LABELS[item.research_mode || item.mode] || MODE_LABELS.ai;
                  return (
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
                        title={
                          <Space size={6} wrap>
                            <Tag color={modeMeta.color} style={{ margin: 0, fontSize: 11 }}>
                              {modeMeta.text}
                            </Tag>
                            <Text ellipsis style={{ maxWidth: 190 }}>{item.topic}</Text>
                          </Space>
                        }
                        description={
                          <Space size={8} wrap>
                            <Text type="secondary" style={{ fontSize: 12 }}>
                              {item.created_at ? formatShanghaiDateTime(item.created_at) : ''}
                            </Text>
                            {typeof item.grounding_rate === 'number' && (
                              <Tag color={item.grounding_rate >= 0.9 ? 'success' : 'warning'} style={{ fontSize: 11, margin: 0 }}>
                                溯源 {Math.round(item.grounding_rate * 100)}%
                              </Tag>
                            )}
                          </Space>
                        }
                      />
                    </List.Item>
                  );
                }}
              />
            </Card>
          </Col>
        )}

        <Col xs={24} lg={recentReports.length > 0 ? 14 : 24}>
          <Card
            title={
              <Space>
                <FileTextOutlined style={{ color: '#0284c7' }} />
                <span>PaperPilot 学术工程流水线</span>
              </Space>
            }
            extra={
              <Button type="link" size="small" icon={<QuestionCircleOutlined />} onClick={() => navigate('/qa')}>
                去论文追问
              </Button>
            }
            style={{ height: '100%' }}
          >
            <Row gutter={[12, 12]}>
              {pipelineSteps.map((step) => (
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
