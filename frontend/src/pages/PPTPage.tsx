import React, { useEffect, useRef, useState } from 'react';
import {
  Button,
  Card,
  Col,
  Empty,
  Form,
  Input,
  List,
  Row,
  Select,
  Space,
  Spin,
  Tag,
  Typography,
  message,
} from 'antd';
import {
  ClockCircleOutlined,
  DownloadOutlined,
  FilePptOutlined,
  PlayCircleOutlined,
  StopOutlined,
} from '@ant-design/icons';
import { getBackendBase, pptAPI, reportAPI } from '../services/api';
import { CanvasFormat, PPTData, PPTStyle, PPTTemplateItem } from '../types';
import { useLocation } from 'react-router-dom';
import { useResponsive } from '../hooks/useResponsive';
import { formatFileSize } from '../utils';

const { Paragraph, Text } = Typography;
const { TextArea } = Input;

const formatCreatedAt = (raw: string): string => {
  if (!raw) return '-';
  const normalized = raw.includes('T') ? raw : raw.replace(' ', 'T');
  const dt = new Date(normalized);
  return Number.isNaN(dt.getTime()) ? raw : dt.toLocaleString('zh-CN');
};

const PPTPage: React.FC = () => {
  const { isMobile } = useResponsive();
  const location = useLocation();
  const [form] = Form.useForm();
  const [loading, setLoading] = useState(false);
  const [progressText, setProgressText] = useState('');
  const [elapsedSeconds, setElapsedSeconds] = useState(0);
  const [pptData, setPptData] = useState<PPTData | null>(null);
  const [generatedFiles, setGeneratedFiles] = useState<
    Array<{ filename: string; size: number; created_at: string; download_url: string }>
  >([]);
  const [filesLoading, setFilesLoading] = useState(true);
  const [templateItems, setTemplateItems] = useState<PPTTemplateItem[]>([]);
  const [savedReports, setSavedReports] = useState<Array<{ id: string; topic: string }>>([]);
  const [importingReport, setImportingReport] = useState(false);
  const generateAbortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    return () => {
      generateAbortRef.current?.abort();
    };
  }, []);

  useEffect(() => {
    if (!loading) {
      setElapsedSeconds(0);
      return;
    }
    const timer = setInterval(() => {
      setElapsedSeconds((prev) => prev + 1);
    }, 1000);
    return () => clearInterval(timer);
  }, [loading]);

  const loadGeneratedFiles = () => {
    setFilesLoading(true);
    pptAPI
      .listGenerated()
      .then((res) => {
        if (res.success && res.data) {
          setGeneratedFiles(res.data.files);
        }
      })
      .catch(console.error)
      .finally(() => setFilesLoading(false));
  };

  useEffect(() => {
    loadGeneratedFiles();
    pptAPI
      .getTemplates()
      .then((res) => {
        if (res.success && res.data?.items) {
          setTemplateItems(res.data.items);
        }
      })
      .catch(() => {});
    reportAPI
      .list(30, 0)
      .then((res) => {
        if (res.success && Array.isArray(res.data)) {
          setSavedReports(res.data.map((r: any) => ({ id: r.id, topic: r.topic || '未命名报告' })));
        }
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    const state = location.state as { reportContent?: string } | null;
    if (state?.reportContent) {
      form.setFieldsValue({ report_content: state.reportContent });
      message.success('已导入报告内容');
    }
  }, [location.state, form]);

  const handleImportReport = async (reportId: string) => {
    if (!reportId) return;
    setImportingReport(true);
    try {
      const res = await reportAPI.get(reportId);
      if (res.success && res.data?.content) {
        form.setFieldsValue({ report_content: res.data.content });
        message.success(`已导入报告：${res.data.topic || '未命名'}`);
      } else {
        message.error('获取报告内容失败');
      }
    } catch {
      message.error('获取报告内容失败');
    } finally {
      setImportingReport(false);
    }
  };

  const handleCancelGenerate = () => {
    generateAbortRef.current?.abort();
    generateAbortRef.current = null;
    setLoading(false);
    setProgressText('');
    message.info('已取消前端轮询等待');
  };

  const handleGenerate = async (values: {
    report_content: string;
    template: string;
    style: PPTStyle;
    canvas_format: CanvasFormat;
    color_scheme: string;
  }) => {
    generateAbortRef.current?.abort();
    const controller = new AbortController();
    generateAbortRef.current = controller;

    setLoading(true);
    setProgressText('正在提交 PPT 生成任务...');
    try {
      const response = await pptAPI.generateAndWait(
        {
          report_content: values.report_content,
          template: values.template || 'default',
          style: values.style || 'professional',
          options: {
            canvas_format: values.canvas_format || 'ppt169',
            color_scheme: values.color_scheme || 'blue',
          },
        },
        (status) => setProgressText(status),
        controller.signal,
      );

      if (controller.signal.aborted) {
        return;
      }

      if (response.success && response.data) {
        setPptData(response.data);
        message.success('PPT 生成成功！');
        loadGeneratedFiles();
      } else {
        message.error(response.error || 'PPT 生成失败');
      }
    } catch (error) {
      if (!controller.signal.aborted) {
        message.error('生成 PPT 时出错，请重试');
        console.error(error);
      }
    } finally {
      setLoading(false);
      setProgressText('');
    }
  };

  const handleDownload = (downloadUrl: string, filename?: string) => {
    const backendUrl = getBackendBase();
    const link = document.createElement('a');
    link.href = downloadUrl.startsWith('http') ? downloadUrl : `${backendUrl}${downloadUrl}`;
    link.download = filename || 'presentation.pptx';
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    message.success('PPT 下载已开始');
  };

  const templateOptions =
    templateItems.length > 0
      ? templateItems.map((t) => ({
          value: t.id || t.name,
          label: `${t.name}${t.description ? ` - ${t.description}` : ''}`,
        }))
      : [
          { value: 'group_meeting', label: '组会论文精读 - 动机 → 方法 → 实验与消融 → 讨论' },
          { value: 'survey_talk', label: '文献综述汇报 - 脉络 → 技术分类 → 对比表 → 挑战' },
          { value: 'proposal_defense', label: '开题与答辩汇报 - 背景 → 技术路线 → 实验规划' },
          { value: 'default', label: '默认模板 - 简洁专业' },
        ];

  return (
    <div style={{ padding: '4px 0' }}>
      <Paragraph type="secondary" style={{ marginBottom: 16 }}>
        粘贴或从归档导入论文精读笔记 / 文献综述，选择组会精读、综述汇报或答辩模板，一键生成可编辑 PPTX。
      </Paragraph>

      <Row gutter={[20, 20]}>
        <Col xs={24} lg={11}>
          <Card
            title="组会 / 汇报 PPT 配置"
            extra={
              savedReports.length > 0 && (
                <Select
                  size="small"
                  allowClear
                  showSearch
                  loading={importingReport}
                  placeholder="从归档论文/综述导入..."
                  optionFilterProp="label"
                  style={{ width: isMobile ? 140 : 195 }}
                  onChange={(val) => {
                    if (val) handleImportReport(val);
                  }}
                  options={savedReports.map((r) => ({ value: r.id, label: r.topic }))}
                />
              )
            }
          >
            <Form
              form={form}
              layout="vertical"
              onFinish={handleGenerate}
              initialValues={{
                template: 'group_meeting',
                style: 'professional',
                canvas_format: 'ppt169',
                color_scheme: 'blue',
              }}
            >
              <Form.Item
                name="report_content"
                label="报告正文"
                rules={[{ required: true, message: '请输入或导入报告内容' }]}
              >
                <TextArea
                  rows={10}
                  placeholder="请粘贴或从右上角导入历史报告内容，AI 将自动拆解章节并生成幻灯片..."
                />
              </Form.Item>

              <Row gutter={12}>
                <Col xs={24} sm={12}>
                  <Form.Item name="template" label="模板">
                    <Select options={templateOptions} />
                  </Form.Item>
                </Col>
                <Col xs={24} sm={12}>
                  <Form.Item name="style" label="设计风格">
                    <Select
                      options={[
                        { value: 'professional', label: '专业商务' },
                        { value: 'creative', label: '创意现代' },
                        { value: 'minimal', label: '极简清爽' },
                      ]}
                    />
                  </Form.Item>
                </Col>
              </Row>

              <Row gutter={12}>
                <Col xs={24} sm={12}>
                  <Form.Item name="canvas_format" label="画幅比例">
                    <Select
                      options={[
                        { value: 'ppt169', label: '宽屏 16:9（推荐）' },
                        { value: 'ppt43', label: '标准 4:3' },
                        { value: 'a4', label: 'A4 汇报文档' },
                      ]}
                    />
                  </Form.Item>
                </Col>
                <Col xs={24} sm={12}>
                  <Form.Item name="color_scheme" label="主色系">
                    <Select
                      options={[
                        { value: 'blue', label: '科技靛蓝' },
                        { value: 'green', label: '生态翠绿' },
                        { value: 'red', label: '政务正红' },
                      ]}
                    />
                  </Form.Item>
                </Col>
              </Row>

              <Form.Item style={{ marginBottom: 0 }}>
                <Space direction="vertical" style={{ width: '100%' }} size={8}>
                  <Button
                    type="primary"
                    htmlType="submit"
                    loading={loading}
                    block
                    size="large"
                    icon={<PlayCircleOutlined />}
                  >
                    {loading ? `正在生成 PPT（${elapsedSeconds}s）...` : '开始生成 PPT'}
                  </Button>
                  {loading && (
                    <Button danger block icon={<StopOutlined />} onClick={handleCancelGenerate}>
                      取消等待
                    </Button>
                  )}
                </Space>
              </Form.Item>
            </Form>
          </Card>
        </Col>

        <Col xs={24} lg={13}>
          <Card
            title="生成结果"
            style={{ height: '100%' }}
            extra={
              pptData?.download_url && (
                <Button
                  type="primary"
                  icon={<DownloadOutlined />}
                  onClick={() =>
                    handleDownload(pptData.download_url!, pptData.pptx_path?.split(/[/\\]/).pop())
                  }
                >
                  下载 PPT
                </Button>
              )
            }
          >
            {loading ? (
              <div style={{ textAlign: 'center', padding: '56px 0' }}>
                <Spin size="large" />
                <Paragraph style={{ marginTop: 18, fontSize: 15, color: '#334155' }}>
                  {progressText || '正在生成 PPT，约需 1-2 分钟...'}
                </Paragraph>
                <Tag color="processing">已耗时 {elapsedSeconds} 秒</Tag>
              </div>
            ) : pptData ? (
              <div style={{ textAlign: 'center', padding: '48px 0' }}>
                <FilePptOutlined style={{ fontSize: 64, color: '#4f46e5', marginBottom: 16 }} />
                <Paragraph strong style={{ fontSize: 16, marginBottom: 8 }}>
                  PPT 已生成成功！
                </Paragraph>
                <Space style={{ marginBottom: 20 }}>
                  <Tag color="geekblue">模板: {pptData.template}</Tag>
                  <Tag color="cyan">风格: {pptData.style}</Tag>
                </Space>
                <div>
                  {pptData.download_url ? (
                    <Button
                      type="primary"
                      icon={<DownloadOutlined />}
                      size="large"
                      onClick={() =>
                        handleDownload(pptData.download_url!, pptData.pptx_path?.split(/[/\\]/).pop())
                      }
                    >
                      立即下载 PPTX
                    </Button>
                  ) : (
                    <Text type="secondary">请到下方「我的 PPT」列表中下载</Text>
                  )}
                </div>
              </div>
            ) : (
              <Empty
                description="在左侧填写或导入报告内容后，点击「开始生成 PPT」"
                style={{ padding: '56px 0' }}
              />
            )}
          </Card>
        </Col>
      </Row>

      <Card
        title={
          <Space>
            <ClockCircleOutlined style={{ color: '#4f46e5' }} />
            <span>我的 PPT ({generatedFiles.length})</span>
          </Space>
        }
        style={{ marginTop: 20 }}
        extra={
          <Button size="small" onClick={loadGeneratedFiles} loading={filesLoading}>
            刷新列表
          </Button>
        }
      >
        {filesLoading ? (
          <div style={{ textAlign: 'center', padding: 24 }}>
            <Spin size="small" />
          </div>
        ) : generatedFiles.length === 0 ? (
          <Empty description="暂无已生成的 PPT" />
        ) : (
          <List
            dataSource={generatedFiles}
            renderItem={(item) => (
              <List.Item
                actions={[
                  <Button
                    key="dl"
                    type="link"
                    icon={<DownloadOutlined />}
                    onClick={() => handleDownload(item.download_url, item.filename)}
                  >
                    下载
                  </Button>,
                ]}
              >
                <List.Item.Meta
                  avatar={<FilePptOutlined style={{ fontSize: 24, color: '#4f46e5' }} />}
                  title={item.filename}
                  description={
                    <Space size="middle">
                      <span>{formatFileSize(item.size)}</span>
                      <span>{formatCreatedAt(item.created_at)}</span>
                    </Space>
                  }
                />
              </List.Item>
            )}
          />
        )}
      </Card>
    </div>
  );
};

export default PPTPage;
