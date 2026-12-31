import axios from 'axios';
import {
  APIResponse,
  AuthTokenPayload,
  AuthUser,
  HistoryResponse,
  FileUploadResponse,
  HealthStatus,
  AgentLoopRunRequest,
  AgentLoopRunResponse,
  AgentLoopTrace,
  LoopEvent,
  ToolInfo,
  TraceSummary,
  ArxivPaper,
  PaperFetchResult,
  CitationReport,
} from '../types';

const TOKEN_STORAGE_KEY = 'paperpilot_access_token';

export const getStoredToken = (): string | null => {
  try {
    return window.localStorage.getItem(TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
};

export const setStoredToken = (token: string): void => {
  try {
    window.localStorage.setItem(TOKEN_STORAGE_KEY, token);
  } catch {
    // 忽略受限环境存储异常
  }
};

export const clearStoredToken = (): void => {
  try {
    window.localStorage.removeItem(TOKEN_STORAGE_KEY);
  } catch {
    // 忽略受限环境存储异常
  }
};

// 获取后端基础地址（支持环境变量覆盖、GitHub Codespaces 与本地开发）
export const getBackendBase = (): string => {
  const envBase = process.env.REACT_APP_API_BASE?.trim();
  if (envBase) {
    return envBase.replace(/\/+$/, '');
  }
  const { hostname } = window.location;
  // Codespaces: https://xxx-3081.app.github.dev → https://xxx-8081.app.github.dev
  if (hostname.endsWith('.app.github.dev')) {
    const backendHost = hostname.replace(/-3081\./, '-8081.');
    return `https://${backendHost}`;
  }
  return `http://${hostname}:8081`;
};

const api = axios.create({
  baseURL: `${getBackendBase()}/api`,
  timeout: 300000,
  withCredentials: true,
  headers: {
    'Content-Type': 'application/json',
  },
});

api.interceptors.request.use(
  (config) => {
    const token = getStoredToken();
    if (token) {
      config.headers = config.headers || {};
      (config.headers as Record<string, string>).Authorization = `Bearer ${token}`;
    }
    return config;
  },
  (error) => Promise.reject(error),
);

api.interceptors.response.use(
  (response) => response.data,
  (error) => {
    if (error.response) {
      const status = error.response.status;
      const reqUrl = String(error.config?.url || '');
      if (status === 401 && !reqUrl.includes('/auth/login') && !reqUrl.includes('/auth/register')) {
        clearStoredToken();
        window.dispatchEvent(new CustomEvent('auth:unauthorized'));
      }
      console.error('API Error:', status, error.response.data);
    } else {
      console.error('API Error:', error.message);
    }
    return Promise.reject(error);
  },
);

export const authAPI = {
  login: async (username: string, password: string): Promise<APIResponse<AuthTokenPayload>> => {
    return api.post('/auth/login', { username, password });
  },

  register: async (payload: {
    username: string;
    password: string;
    nickname?: string;
    email?: string;
  }): Promise<APIResponse<AuthTokenPayload>> => {
    return api.post('/auth/register', payload);
  },

  me: async (): Promise<APIResponse<AuthUser>> => {
    return api.get('/auth/me');
  },

  listUsers: async (): Promise<APIResponse<AuthUser[]>> => {
    return api.get('/auth/users');
  },
};

export const reportAPI = {
  export: async (
    content: string,
    format: string,
    filename?: string,
  ): Promise<APIResponse<{ file_path: string; filename: string }>> => {
    return api.post('/reports/export', { content, format, filename });
  },

  download: (filename: string): string => {
    return `${getBackendBase()}/api/reports/download/${encodeURIComponent(filename)}`;
  },

  downloadBlob: async (filename: string): Promise<void> => {
    const token = getStoredToken();
    const headers: Record<string, string> = {};
    if (token) {
      headers.Authorization = `Bearer ${token}`;
    }
    const response = await fetch(`${getBackendBase()}/api/reports/download/${encodeURIComponent(filename)}`, {
      credentials: 'include',
      headers,
    });
    if (response.status === 401) {
      clearStoredToken();
      window.dispatchEvent(new CustomEvent('auth:unauthorized'));
      throw new Error('登录状态已过期，请重新登录');
    }
    if (!response.ok) {
      throw new Error(`下载失败 (HTTP ${response.status})`);
    }
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    URL.revokeObjectURL(url);
  },

  save: async (
    topic: string,
    content: string,
    format: string = 'markdown',
    mode: string = 'ai',
    metadata?: Record<string, any>,
  ): Promise<APIResponse<{ report_id: string }>> => {
    return api.post('/reports/save', { topic, content, format, mode, metadata });
  },

  list: async (limit: number = 50, offset: number = 0): Promise<APIResponse<any[]>> => {
    return api.get('/reports/list', { params: { limit, offset } });
  },

  get: async (reportId: string): Promise<APIResponse<any>> => {
    return api.get(`/reports/${reportId}`);
  },

  delete: async (reportId: string): Promise<APIResponse<void>> => {
    return api.delete(`/reports/${reportId}`);
  },
};

export const documentAPI = {
  upload: async (file: File): Promise<APIResponse<FileUploadResponse>> => {
    const formData = new FormData();
    formData.append('file', file);

    return api.post('/documents/upload', formData, {
      headers: {
        'Content-Type': 'multipart/form-data',
      },
    });
  },
};

export const historyAPI = {
  getHistory: async (limit?: number): Promise<APIResponse<HistoryResponse>> => {
    return api.get('/history', { params: { limit } });
  },
  saveQAHistory: async (data: {
    question: string;
    answer: string;
    report_content?: string;
    session_id?: string;
  }) => {
    return api.post('/history/save-qa', data);
  },
  deleteQAHistory: async (qaId: string): Promise<APIResponse<void>> => {
    return api.delete(`/history/qa/${encodeURIComponent(qaId)}`);
  },
};

export const memoryAPI = {
  search: async (query: string, nResults?: number): Promise<APIResponse<any[]>> => {
    return api.get('/memory/search', { params: { query, n_results: nResults } });
  },

  save: async (): Promise<APIResponse<void>> => {
    return api.post('/memory/save');
  },
};

export const logAPI = {
  getLogs: async (
    lines: number = 200,
    logType: string = 'backend',
  ): Promise<APIResponse<{ lines: string[]; file: string; exists?: boolean; total_lines: number; showing: number }>> => {
    return api.get('/logs', { params: { lines, log_type: logType } });
  },
};

export const healthAPI = {
  check: async (probe: boolean = false): Promise<HealthStatus> => {
    return api.get('/health', { params: probe ? { probe: true } : undefined });
  },
};

export const agentLoopAPI = {
  run: async (request: AgentLoopRunRequest): Promise<AgentLoopRunResponse> => {
    return api.post('/agent-loop/run', request);
  },

  stream: (
    taskId: string,
    onStep?: (event: LoopEvent) => void,
    onDone?: (data: any) => void,
    onError?: (error: string) => void,
  ): AbortController => {
    const controller = new AbortController();
    const baseUrl = getBackendBase();

    (async () => {
      try {
        const headers: Record<string, string> = { Accept: 'text/event-stream' };
        const token = getStoredToken();
        if (token) {
          headers.Authorization = `Bearer ${token}`;
        }

        const response = await fetch(`${baseUrl}/api/agent-loop/${taskId}/stream`, {
          signal: controller.signal,
          credentials: 'include',
          headers,
        });

        if (response.status === 401) {
          clearStoredToken();
          window.dispatchEvent(new CustomEvent('auth:unauthorized'));
          onError?.('登录状态已过期，请重新登录');
          return;
        }

        if (!response.ok) {
          onError?.(`HTTP ${response.status}`);
          return;
        }

        const reader = response.body?.getReader();
        if (!reader) {
          onError?.('无法读取流');
          return;
        }

        const decoder = new TextDecoder();
        let buffer = '';
        let currentEvent = 'message';
        let receivedTerminal = false;

        const processLine = (rawLine: string): boolean => {
          const line = rawLine.replace(/\r$/, '');
          if (line === '') {
            currentEvent = 'message';
            return true;
          }
          if (line.startsWith(':')) {
            return true;
          }
          if (line.startsWith('event:')) {
            currentEvent = line.slice(6).trim();
            return true;
          }
          if (line.startsWith('data:')) {
            const payloadStr = line.slice(5).trimStart();
            if (!payloadStr) return true;
            try {
              const data = JSON.parse(payloadStr);
              if (currentEvent === 'error') {
                receivedTerminal = true;
                onError?.(data.message || data.error || '服务端执行异常');
                return false;
              }
              if (currentEvent === 'done') {
                receivedTerminal = true;
                onDone?.(data);
                return false;
              }
              onStep?.(data);
            } catch (parseErr) {
              console.warn('SSE parse error:', parseErr);
            }
          }
          return true;
        };

        while (true) {
          const { done, value } = await reader.read();
          if (done) {
            break;
          }

          buffer += decoder.decode(value, { stream: true });
          const lines = buffer.split('\n');
          buffer = lines.pop() || '';

          for (const line of lines) {
            if (!processLine(line)) {
              return;
            }
          }
        }

        buffer += decoder.decode();
        if (buffer.trim()) {
          for (const line of buffer.split('\n')) {
            if (!processLine(line)) {
              return;
            }
          }
        }

        if (!receivedTerminal) {
          onDone?.({ status: 'completed' });
        }
      } catch (err: any) {
        if (err.name !== 'AbortError') {
          onError?.(err.message || '流式请求失败');
        }
      }
    })();

    return controller;
  },

  interrupt: async (taskId: string): Promise<APIResponse<{ status: string; server_stopped: boolean }>> => {
    return api.post(`/agent-loop/${taskId}/interrupt`);
  },

  reply: async (taskId: string, toolCallId: string, answer: string): Promise<APIResponse<void>> => {
    return api.post(`/agent-loop/${taskId}/reply`, {
      tool_call_id: toolCallId,
      answer,
    });
  },

  getTrace: async (taskId: string): Promise<APIResponse<AgentLoopTrace>> => {
    return api.get(`/agent-loop/${taskId}/trace`);
  },

  listTraces: async (): Promise<APIResponse<{ traces: TraceSummary[]; total: number }>> => {
    return api.get('/agent-loop/traces');
  },

  deleteTrace: async (traceId: string): Promise<APIResponse<void>> => {
    return api.delete(`/agent-loop/traces/${encodeURIComponent(traceId)}`);
  },

  getTools: async (): Promise<APIResponse<{ tools: ToolInfo[] }>> => {
    return api.get('/agent-loop/tools');
  },

  toggleTool: async (toolName: string): Promise<APIResponse<{ tool: string; enabled: boolean }>> => {
    return api.post(`/agent-loop/tools/${toolName}/toggle`);
  },
};

export const paperAPI = {
  search: async (
    query: string,
    options?: { category?: string; max_results?: number; sort_by?: 'relevance' | 'submittedDate' | 'lastUpdatedDate' },
  ): Promise<APIResponse<{ papers: ArxivPaper[]; total: number; query: string }>> => {
    return api.get('/papers/search', {
      params: {
        query,
        category: options?.category || undefined,
        max_results: options?.max_results ?? 8,
        sort_by: options?.sort_by ?? 'relevance',
      },
    });
  },

  fetch: async (
    arxivId: string,
    options?: { sections?: string[]; strip_references?: boolean },
  ): Promise<APIResponse<PaperFetchResult>> => {
    return api.post('/papers/fetch', {
      arxiv_id: arxivId,
      sections: options?.sections,
      strip_references: options?.strip_references ?? true,
    });
  },

  verifyCitations: async (
    reportText: string,
    knownArxivIds?: string[],
  ): Promise<APIResponse<CitationReport>> => {
    return api.post('/papers/verify-citations', {
      report_text: reportText,
      known_arxiv_ids: knownArxivIds,
    });
  },
};

export default api;
