import React from 'react';
import { BrowserRouter as Router, Routes, Route, useNavigate } from 'react-router-dom';
import { Button, ConfigProvider, Result, ThemeConfig } from 'antd';
import zhCN from 'antd/locale/zh_CN';
import MainLayout from './components/Layout/MainLayout';
import ErrorBoundary from './components/ErrorBoundary';
import HomePage from './pages/HomePage';
import ReportPage from './pages/ReportPage';
import QAPage from './pages/QAPage';
import PPTPage from './pages/PPTPage';
import HistoryPage from './pages/HistoryPage';
import LogPage from './pages/LogPage';

const appTheme: ThemeConfig = {
  token: {
    colorPrimary: '#4f46e5',
    colorInfo: '#0284c7',
    colorSuccess: '#16a34a',
    colorWarning: '#d97706',
    colorError: '#dc2626',
    colorBgLayout: '#f8fafc',
    colorTextBase: '#0f172a',
    borderRadius: 10,
    fontFamily:
      "-apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC', 'Hiragino Sans GB', 'Microsoft YaHei', sans-serif",
  },
  components: {
    Layout: {
      siderBg: '#ffffff',
      headerBg: '#ffffff',
      bodyBg: '#f8fafc',
    },
    Card: {
      borderRadiusLG: 12,
    },
    Menu: {
      itemBorderRadius: 8,
      itemMarginInline: 8,
    },
    Button: {
      borderRadius: 8,
    },
  },
};

const NotFoundPage: React.FC = () => {
  const navigate = useNavigate();
  return (
    <Result
      status="404"
      title="404"
      subTitle="抱歉，您访问的页面不存在"
      extra={
        <Button type="primary" onClick={() => navigate('/')}>
          返回首页
        </Button>
      }
    />
  );
};

const App: React.FC = () => {
  return (
    <ConfigProvider locale={zhCN} theme={appTheme}>
      <ErrorBoundary>
        <Router>
          <MainLayout>
            <Routes>
              <Route path="/" element={<HomePage />} />
              <Route path="/report" element={<ReportPage />} />
              <Route path="/qa" element={<QAPage />} />
              <Route path="/ppt" element={<PPTPage />} />
              <Route path="/history" element={<HistoryPage />} />
              <Route path="/logs" element={<LogPage />} />
              <Route path="*" element={<NotFoundPage />} />
            </Routes>
          </MainLayout>
        </Router>
      </ErrorBoundary>
    </ConfigProvider>
  );
};

export default App;
