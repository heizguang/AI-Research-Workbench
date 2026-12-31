import React, { useState } from 'react';
import { Alert, Button, Card, Form, Input, Space, Tabs, Tag, Typography, message } from 'antd';
import { LockOutlined, MailOutlined, RobotOutlined, SafetyCertificateOutlined, UserOutlined } from '@ant-design/icons';
import { Navigate, useLocation, useNavigate } from 'react-router-dom';
import { useAuth } from '../contexts/AuthContext';

const { Title, Paragraph, Text } = Typography;

const LoginPage: React.FC = () => {
  const { isAuthenticated, login, register } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [activeTab, setActiveTab] = useState<'login' | 'register'>('login');
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const fromPath = (location.state as { from?: string } | null)?.from || '/';

  if (isAuthenticated) {
    return <Navigate to={fromPath} replace />;
  }

  const handleLogin = async (values: { username: string; password: string }) => {
    setSubmitting(true);
    setErrorMsg(null);
    try {
      const res = await login(values.username.trim(), values.password);
      if (res.success) {
        message.success('登录成功，欢迎回到 PaperPilot');
        navigate(fromPath, { replace: true });
      } else {
        setErrorMsg(res.error || '用户名或密码错误');
      }
    } finally {
      setSubmitting(false);
    }
  };

  const handleRegister = async (values: {
    username: string;
    password: string;
    nickname?: string;
    email?: string;
  }) => {
    setSubmitting(true);
    setErrorMsg(null);
    try {
      const res = await register({
        username: values.username.trim(),
        password: values.password,
        nickname: values.nickname?.trim() || undefined,
        email: values.email?.trim() || undefined,
      });
      if (res.success) {
        message.success('注册并登录成功');
        navigate(fromPath, { replace: true });
      } else {
        setErrorMsg(res.error || '注册失败');
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      style={{
        minHeight: '100vh',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: '24px 16px',
        background: 'linear-gradient(135deg, #eef2ff 0%, #f0f9ff 55%, #f8fafc 100%)',
      }}
    >
      <Card
        style={{
          width: '100%',
          maxWidth: 440,
          borderRadius: 16,
          boxShadow: '0 12px 36px rgba(15, 23, 42, 0.08)',
          border: '1px solid #e2e8f0',
        }}
        styles={{ body: { padding: '28px 28px 24px' } }}
      >
        <div style={{ textAlign: 'center', marginBottom: 20 }}>
          <div
            style={{
              width: 48,
              height: 48,
              borderRadius: 12,
              background: 'linear-gradient(135deg, #4f46e5 0%, #0ea5e9 100%)',
              display: 'inline-flex',
              alignItems: 'center',
              justifyContent: 'center',
              color: '#fff',
              marginBottom: 12,
            }}
          >
            <RobotOutlined style={{ fontSize: 24 }} />
          </div>
          <Title level={3} style={{ margin: '0 0 6px', color: '#0f172a' }}>
            PaperPilot 学术工作台
          </Title>
          <Paragraph type="secondary" style={{ margin: 0, fontSize: 13 }}>
            论文精读、多篇横向对比与文献综述 AI Agent 平台
          </Paragraph>
          <Space style={{ marginTop: 10 }}>
            <Tag icon={<SafetyCertificateOutlined />} color="geekblue" style={{ margin: 0 }}>
              账号数据完全隔离
            </Tag>
          </Space>
        </div>

        {errorMsg && (
          <Alert
            type="error"
            showIcon
            message={errorMsg}
            style={{ marginBottom: 16 }}
            closable
            onClose={() => setErrorMsg(null)}
          />
        )}

        <Tabs
          centered
          activeKey={activeTab}
          onChange={(k) => {
            setActiveTab(k as 'login' | 'register');
            setErrorMsg(null);
          }}
          items={[
            {
              key: 'login',
              label: '账号登录',
              children: (
                <Form layout="vertical" onFinish={handleLogin} size="large">
                  <Form.Item
                    name="username"
                    label="用户名"
                    rules={[{ required: true, message: '请输入用户名' }]}
                  >
                    <Input prefix={<UserOutlined />} placeholder="请输入用户名" autoComplete="username" />
                  </Form.Item>
                  <Form.Item
                    name="password"
                    label="密码"
                    rules={[{ required: true, message: '请输入密码' }]}
                  >
                    <Input.Password
                      prefix={<LockOutlined />}
                      placeholder="请输入密码"
                      autoComplete="current-password"
                    />
                  </Form.Item>
                  <Form.Item style={{ marginBottom: 8 }}>
                    <Button type="primary" htmlType="submit" loading={submitting} block>
                      登录工作台
                    </Button>
                  </Form.Item>
                </Form>
              ),
            },
            {
              key: 'register',
              label: '注册新账号',
              children: (
                <Form layout="vertical" onFinish={handleRegister} size="large">
                  <Form.Item
                    name="username"
                    label="用户名"
                    rules={[
                      { required: true, message: '请输入用户名' },
                      { min: 2, max: 64, message: '用户名需 2–64 个字符' },
                    ]}
                  >
                    <Input prefix={<UserOutlined />} placeholder="2–64 位字母、数字或下划线" autoComplete="username" />
                  </Form.Item>
                  <Form.Item
                    name="nickname"
                    label="显示昵称（可选）"
                    rules={[{ max: 64, message: '昵称不超过 64 个字符' }]}
                  >
                    <Input prefix={<UserOutlined />} placeholder="例如：张同学" />
                  </Form.Item>
                  <Form.Item
                    name="email"
                    label="邮箱（可选）"
                    rules={[{ type: 'email', message: '请输入合法邮箱地址' }]}
                  >
                    <Input prefix={<MailOutlined />} placeholder="name@example.com" />
                  </Form.Item>
                  <Form.Item
                    name="password"
                    label="密码"
                    rules={[
                      { required: true, message: '请设置密码' },
                      { min: 6, max: 128, message: '密码长度至少为 6 位' },
                    ]}
                  >
                    <Input.Password
                      prefix={<LockOutlined />}
                      placeholder="至少 6 位密码"
                      autoComplete="new-password"
                    />
                  </Form.Item>
                  <Form.Item
                    name="confirmPassword"
                    label="确认密码"
                    dependencies={['password']}
                    rules={[
                      { required: true, message: '请再次输入密码' },
                      ({ getFieldValue }) => ({
                        validator(_, value) {
                          if (!value || getFieldValue('password') === value) {
                            return Promise.resolve();
                          }
                          return Promise.reject(new Error('两次输入的密码不一致'));
                        },
                      }),
                    ]}
                  >
                    <Input.Password
                      prefix={<LockOutlined />}
                      placeholder="再次输入密码"
                      autoComplete="new-password"
                    />
                  </Form.Item>
                  <Form.Item style={{ marginBottom: 8 }}>
                    <Button type="primary" htmlType="submit" loading={submitting} block>
                      注册并登录
                    </Button>
                  </Form.Item>
                </Form>
              ),
            },
          ]}
        />

        <div style={{ textAlign: 'center', marginTop: 8 }}>
          <Text type="secondary" style={{ fontSize: 12 }}>
            报告、问答历史与 Agent 执行轨迹仅当前登录账号可见；首个注册账号将默认授予管理员权限。
          </Text>
        </div>
      </Card>
    </div>
  );
};

export default LoginPage;
