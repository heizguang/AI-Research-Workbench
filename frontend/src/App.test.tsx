import React from 'react';
import { render, screen } from '@testing-library/react';
import App from './App';

jest.mock('react-markdown', () => {
  return function MockReactMarkdown({ children }: { children?: React.ReactNode }) {
    return <div>{children}</div>;
  };
});

jest.mock('remark-gfm', () => () => {});

jest.mock('axios', () => ({
  create: () => ({
    interceptors: {
      request: { use: jest.fn() },
      response: { use: jest.fn() },
    },
    get: jest.fn().mockResolvedValue({ status: 'healthy', success: true, data: [] }),
    post: jest.fn().mockResolvedValue({ success: true, data: {} }),
    delete: jest.fn().mockResolvedValue({ success: true }),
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

test('renders application navigation and layout', () => {
  render(<App />);
  expect(screen.getAllByText(/工作台首页/i).length).toBeGreaterThan(0);
  expect(screen.getAllByText(/论文精读与综述/i).length).toBeGreaterThan(0);
  expect(screen.getAllByText(/论文追问/i).length).toBeGreaterThan(0);
});

test('renders home page CTA by default', () => {
  render(<App />);
  expect(screen.getByText(/开始论文研究/i)).toBeInTheDocument();
});
