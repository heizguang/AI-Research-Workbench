import React, { useEffect, useState } from 'react';
import { Avatar, Badge, Button, Drawer, Dropdown, Layout, Menu, Space, Tag, Tooltip, Typography, theme } from 'antd';
import {
  FileSearchOutlined,
  FileTextOutlined,
  HistoryOutlined,
  HomeOutlined,
  LogoutOutlined,
  MenuOutlined,
  QuestionCircleOutlined,
  RobotOutlined,
  UserOutlined,
} from '@ant-design/icons';
import { useLocation, useNavigate } from 'react-router-dom';
import { useResponsive } from '../../hooks/useResponsive';
import { useAuth } from '../../contexts/AuthContext';
import { healthAPI } from '../../services/api';
import { HealthStatus } from '../../types';

const { Header, Content, Sider } = Layout;
const { Text } = Typography;

interface MainLayoutProps {
  children: React.ReactNode;
}

const ROUTE_META: Record<string, { title: string; subtitle: string }> = {
  '/': { title: 'PaperPilot 学术工作台', subtitle: '基于 Agent Loop 的论文精读、横向对比与文献综述平台' },
  '/report': { title: '论文精读与综述', subtitle: 'arXiv 检索与论文篮、双栏 PDF 章节解析与引用溯源核验' },
  '/qa': { title: '论文深度追问', subtitle: '基于精读笔记/综述上下文多轮问答与联网补充' },
  '/history': { title: '归档与执行轨迹', subtitle: '精读笔记归档、问答会话、BibTeX 导出与 Agent Traces' },
  '/logs': { title: '系统日志', subtitle: '管理员实时排查前后端运行日志与脱敏运行状态' },
};

const MainLayout: React.FC<MainLayoutProps> = ({ children }) => {
  const [collapsed, setCollapsed] = useState(false);
  const { isMobile } = useResponsive();
  const { user, isAdmin, logout } = useAuth();
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [healthOffline, setHealthOffline] = useState(false);
  const navigate = useNavigate();
  const location = useLocation();
  const {
    token: { colorBgContainer, borderRadiusLG },
  } = theme.useToken();

  useEffect(() => {
    let active = true;
    healthAPI
      .check()
      .then((res) => {
        if (!active) return;
        setHealth(res);
        setHealthOffline(!res || !res.status);
      })
      .catch(() => {
        if (!active) return;
        setHealthOffline(true);
      });
    return () => {
      active = false;
    };
  }, []);

  const menuItems = [
    { key: '/', icon: <HomeOutlined />, label: '工作台首页' },
    { key: '/report', icon: <FileTextOutlined />, label: '论文精读与综述' },
    { key: '/qa', icon: <QuestionCircleOutlined />, label: '论文追问' },
    { key: '/history', icon: <HistoryOutlined />, label: '归档与轨迹' },
    ...(isAdmin ? [{ key: '/logs', icon: <FileSearchOutlined />, label: '系统日志' }] : []),
  ];

  const handleMenuClick = (info: { key: string }) => {
    navigate(info.key);
    if (isMobile) {
      setDrawerOpen(false);
    }
  };

  const currentRoute = ROUTE_META[location.pathname] || {
    title: 'PaperPilot 学术工作台',
    subtitle: '',
  };

  const llmReachable = health?.checks?.llm_reachable;
  const tavilyConfigured = health?.checks?.tavily_configured;
  const isDegraded = !healthOffline && (health?.status === 'degraded' || llmReachable === false);

  const healthColor = healthOffline ? 'error' : isDegraded ? 'warning' : 'success';
  const healthBadgeStatus: 'error' | 'warning' | 'success' = healthOffline
    ? 'error'
    : isDegraded
      ? 'warning'
      : 'success';

  const healthTooltip = healthOffline
    ? '无法连接到后端服务'
    : health?.checks
      ? [
          `LLM: ${
            health.checks.llm_reachable
              ? `可用 (${health.checks.llm_provider || 'default'})`
              : health.checks.llm_error || (health.checks.llm_configured ? '探活不可达' : '未配置')
          }`,
          `联网检索(Tavily): ${tavilyConfigured ? '已配置' : '未配置（仅使用 arXiv/本地解析）'}`,
          `已注册工具: ${health.checks.tools_registered ?? 0} 个`,
        ].join(' · ')
      : '后端服务在线';

  const healthLabel = healthOffline
    ? '后端离线'
    : isDegraded
      ? isMobile
        ? '降级'
        : 'LLM 异常/降级'
      : isMobile
        ? '在线'
        : `服务就绪 (${health?.checks?.tools_registered ?? 10} 工具)`;

  const menuContent = (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%' }}>
      <div
        onClick={() => handleMenuClick({ key: '/' })}
        style={{
          height: 64,
          display: 'flex',
          alignItems: 'center',
          justifyContent: collapsed && !isMobile ? 'center' : 'flex-start',
          padding: collapsed && !isMobile ? '0' : '0 18px',
          gap: 10,
          borderBottom: '1px solid #f1f5f9',
          cursor: 'pointer',
        }}
      >
        <div
          style={{
            width: 32,
            height: 32,
            borderRadius: 8,
            background: 'linear-gradient(135deg, #4f46e5 0%, #0ea5e9 100%)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            color: '#fff',
            flexShrink: 0,
          }}
        >
          <RobotOutlined style={{ fontSize: 18 }} />
        </div>
        {(!collapsed || isMobile) && (
          <div style={{ overflow: 'hidden' }}>
            <div style={{ fontWeight: 700, fontSize: 15, color: '#0f172a', lineHeight: 1.2, whiteSpace: 'nowrap' }}>
              PaperPilot
            </div>
            <div style={{ fontSize: 11, color: '#64748b', lineHeight: 1.2 }}>
              Academic Agent Studio
            </div>
          </div>
        )}
      </div>

      <Menu
        mode="inline"
        selectedKeys={[location.pathname]}
        items={menuItems}
        onClick={handleMenuClick}
        style={{ borderRight: 0, paddingTop: 8, flex: 1 }}
      />
    </div>
  );

  return (
    <Layout style={{ minHeight: '100vh' }}>
      {!isMobile && (
        <Sider
          collapsible
          collapsed={collapsed}
          onCollapse={(value) => setCollapsed(value)}
          theme="light"
          width={220}
          style={{
            position: 'sticky',
            top: 0,
            height: '100vh',
            borderRight: '1px solid #e2e8f0',
          }}
        >
          {menuContent}
        </Sider>
      )}

      {isMobile && (
        <Drawer
          placement="left"
          open={drawerOpen}
          onClose={() => setDrawerOpen(false)}
          width={240}
          styles={{ body: { padding: 0 } }}
        >
          {menuContent}
        </Drawer>
      )}

      <Layout>
        <Header
          style={{
            padding: isMobile ? '0 14px' : '0 24px',
            background: 'rgba(255, 255, 255, 0.92)',
            backdropFilter: 'blur(8px)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            borderBottom: '1px solid #e2e8f0',
            position: 'sticky',
            top: 0,
            zIndex: 100,
            height: 60,
            lineHeight: 'normal',
          }}
        >
          <Space size={10} align="center" style={{ minWidth: 0 }}>
            {isMobile && (
              <Button
                type="text"
                icon={<MenuOutlined />}
                onClick={() => setDrawerOpen(true)}
                aria-label="打开导航菜单"
              />
            )}
            <Text strong style={{ fontSize: isMobile ? 16 : 18, color: '#0f172a' }}>
              {currentRoute.title}
            </Text>
            {!isMobile && currentRoute.subtitle && (
              <Text type="secondary" style={{ fontSize: 13 }}>
                · {currentRoute.subtitle}
              </Text>
            )}
          </Space>

          <Space size={10} align="center">
            <Tooltip title={healthTooltip}>
              <Tag
                color={healthColor}
                style={{
                  margin: 0,
                  borderRadius: 999,
                  padding: '2px 10px',
                  cursor: 'default',
                }}
              >
                <Badge status={healthBadgeStatus} />
                <span style={{ marginLeft: 6, fontSize: 12 }}>{healthLabel}</span>
              </Tag>
            </Tooltip>

            {user && (
              <Dropdown
                menu={{
                  items: [
                    {
                      key: 'profile',
                      disabled: true,
                      label: (
                        <div style={{ color: '#334155' }}>
                          <div style={{ fontWeight: 600 }}>{user.nickname || user.username}</div>
                          <div style={{ fontSize: 11, color: '#64748b' }}>
                            @{user.username} · {isAdmin ? '管理员' : '普通用户'}
                          </div>
                        </div>
                      ),
                    },
                    { type: 'divider' },
                    {
                      key: 'logout',
                      danger: true,
                      icon: <LogoutOutlined />,
                      label: '退出登录',
                      onClick: () => {
                        logout();
                        navigate('/login', { replace: true });
                      },
                    },
                  ],
                }}
              >
                <Button type="text" size="small" style={{ padding: '0 6px', height: 32 }}>
                  <Space size={6}>
                    <Avatar size={24} icon={<UserOutlined />} style={{ backgroundColor: '#4f46e5' }} />
                    {!isMobile && (
                      <Text style={{ fontSize: 13, maxWidth: 100 }} ellipsis>
                        {user.nickname || user.username}
                      </Text>
                    )}
                    {!isMobile && isAdmin && (
                      <Tag color="purple" style={{ margin: 0, fontSize: 11, lineHeight: '16px' }}>
                        管理员
                      </Tag>
                    )}
                  </Space>
                </Button>
              </Dropdown>
            )}
          </Space>
        </Header>

        <Content
          style={{
            margin: isMobile ? '12px 8px' : '20px 20px',
            padding: isMobile ? 12 : 20,
            background: colorBgContainer,
            borderRadius: borderRadiusLG,
            border: '1px solid #e2e8f0',
            minHeight: 'calc(100vh - 104px)',
          }}
        >
          {children}
        </Content>
      </Layout>
    </Layout>
  );
};

export default MainLayout;
