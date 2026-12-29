import React, { useEffect, useState } from 'react';
import { Badge, Button, Drawer, Layout, Menu, Space, Tag, Tooltip, Typography, theme } from 'antd';
import {
  FilePptOutlined,
  FileSearchOutlined,
  FileTextOutlined,
  HistoryOutlined,
  HomeOutlined,
  MenuOutlined,
  QuestionCircleOutlined,
  RobotOutlined,
} from '@ant-design/icons';
import { useLocation, useNavigate } from 'react-router-dom';
import { useResponsive } from '../../hooks/useResponsive';
import { healthAPI } from '../../services/api';
import { HealthStatus } from '../../types';

const { Header, Content, Sider } = Layout;
const { Text } = Typography;

interface MainLayoutProps {
  children: React.ReactNode;
}

const ROUTE_META: Record<string, { title: string; subtitle: string }> = {
  '/': { title: '研究工作台', subtitle: '基于 Agent Loop 的智能研究与创作平台' },
  '/report': { title: '智能报告生成', subtitle: '支持网络多源调研与本地文档解析' },
  '/qa': { title: '智能问答', subtitle: '围绕报告内容多轮追问与实时联网补充' },
  '/ppt': { title: 'PPT 自动制作', subtitle: '一键将研究报告转为专业汇报演示文稿' },
  '/history': { title: '历史与记忆', subtitle: '报告归档、问答会话、语义记忆与执行轨迹' },
  '/logs': { title: '系统日志', subtitle: '实时排查前后端运行日志' },
};

const MainLayout: React.FC<MainLayoutProps> = ({ children }) => {
  const [collapsed, setCollapsed] = useState(false);
  const { isMobile } = useResponsive();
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
        setHealthOffline(res?.status !== 'healthy');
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
    { key: '/', icon: <HomeOutlined />, label: '首页' },
    { key: '/report', icon: <FileTextOutlined />, label: '报告生成' },
    { key: '/qa', icon: <QuestionCircleOutlined />, label: '智能问答' },
    { key: '/ppt', icon: <FilePptOutlined />, label: 'PPT生成' },
    { key: '/history', icon: <HistoryOutlined />, label: '历史记录' },
    { key: '/logs', icon: <FileSearchOutlined />, label: '系统日志' },
  ];

  const handleMenuClick = (info: { key: string }) => {
    navigate(info.key);
    if (isMobile) {
      setDrawerOpen(false);
    }
  };

  const currentRoute = ROUTE_META[location.pathname] || {
    title: 'AI Research Workbench',
    subtitle: '',
  };

  const healthTooltip = healthOffline
    ? '无法连接到后端服务 (localhost:8081)'
    : health?.checks
      ? `后端正常 · LLM ${health.checks.llm_configured ? '已配置' : '未配置'} · 搜索 ${health.checks.tavily_configured ? '已配置' : '未配置'} · 工具 ${health.checks.tools_registered ?? 0} 个`
      : '后端服务在线';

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
              Research Workbench
            </div>
            <div style={{ fontSize: 11, color: '#64748b', lineHeight: 1.2 }}>
              Agent Loop Studio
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

          <Tooltip title={healthTooltip}>
            <Tag
              color={healthOffline ? 'error' : 'success'}
              style={{
                margin: 0,
                borderRadius: 999,
                padding: '2px 10px',
                cursor: 'default',
              }}
            >
              <Badge status={healthOffline ? 'error' : 'success'} />
              <span style={{ marginLeft: 6, fontSize: 12 }}>
                {healthOffline ? '后端离线' : isMobile ? '在线' : `服务就绪 (${health?.checks?.tools_registered ?? 8} 工具)`}
              </span>
            </Tag>
          </Tooltip>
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
