import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import App from './App';

jest.mock('react-markdown', () => {
  return function MockReactMarkdown({ children }: { children?: React.ReactNode }) {
    return <div>{children}</div>;
  };
});

jest.mock('remark-gfm', () => () => {});

const mockGet = jest.fn();
const mockPost = jest.fn();
const mockDelete = jest.fn();

jest.mock('axios', () => ({
  create: () => ({
    interceptors: {
      request: { use: jest.fn() },
      response: { use: jest.fn() },
    },
    get: (...args: any[]) => mockGet(...args),
    post: (...args: any[]) => mockPost(...args),
    delete: (...args: any[]) => mockDelete(...args),
  }),
  get: jest.fn().mockResolvedValue({ data: { success: true, data: {} } }),
}));

beforeAll(() => {
  if (!window.matchMedia) {
    Object.defineProperty(window, 'matchMedia', {
      writable: true,
      value: (query: string) => ({
        matches: false,
        media: query,
        onchange: null,
        addListener: () => {},
        removeListener: () => {},
        addEventListener: () => {},
        removeEventListener: () => {},
        dispatchEvent: () => false,
      }),
    });
  }
});

beforeEach(() => {
  window.localStorage.clear();
  window.history.pushState({}, '', '/');
  mockGet.mockReset();
  mockPost.mockReset();
  mockDelete.mockReset();
});

test('redirects unauthenticated users to login page', async () => {
  render(<App />);
  await waitFor(() => {
    expect(screen.getByText(/登录工作台/i)).toBeInTheDocument();
  });
  expect(screen.queryByText(/组会 PPT/i)).not.toBeInTheDocument();
});

test('renders authenticated navigation for regular user without PPT or logs', async () => {
  window.localStorage.setItem('paperpilot_access_token', 'fake-user-token');
  mockGet.mockImplementation((url: string) => {
    if (url === '/auth/me') {
      return Promise.resolve({
        success: true,
        data: {
          id: 'u1',
          username: 'student1',
          nickname: '同学A',
          role: 'user',
          created_at: '2026-12-31T17:00:00+08:00',
          is_active: true,
        },
      });
    }
    if (url === '/health') {
      return Promise.resolve({
        status: 'healthy',
        checks: { llm_configured: true, llm_reachable: true, tavily_configured: true, tools_registered: 10 },
      });
    }
    return Promise.resolve({ success: true, data: [] });
  });

  render(<App />);
  await waitFor(() => {
    expect(screen.getAllByText(/工作台首页/i).length).toBeGreaterThan(0);
  });
  expect(screen.getAllByText(/论文精读与综述/i).length).toBeGreaterThan(0);
  expect(screen.getAllByText(/论文追问/i).length).toBeGreaterThan(0);
  expect(screen.getByText(/开始论文研究/i)).toBeInTheDocument();
  expect(screen.queryByText(/组会 PPT/i)).not.toBeInTheDocument();
  expect(screen.queryByText(/系统日志/i)).not.toBeInTheDocument();
});

test('renders system logs navigation only for admin user', async () => {
  window.localStorage.setItem('paperpilot_access_token', 'fake-admin-token');
  mockGet.mockImplementation((url: string) => {
    if (url === '/auth/me') {
      return Promise.resolve({
        success: true,
        data: {
          id: 'u0',
          username: 'admin',
          nickname: '管理员',
          role: 'admin',
          created_at: '2026-12-31T17:00:00+08:00',
          is_active: true,
        },
      });
    }
    if (url === '/health') {
      return Promise.resolve({
        status: 'healthy',
        checks: { llm_configured: true, llm_reachable: true, tavily_configured: true, tools_registered: 10 },
      });
    }
    return Promise.resolve({ success: true, data: [] });
  });

  render(<App />);
  await waitFor(() => {
    expect(screen.getAllByText(/系统日志/i).length).toBeGreaterThan(0);
  });
  expect(screen.queryByText(/组会 PPT/i)).not.toBeInTheDocument();
});
