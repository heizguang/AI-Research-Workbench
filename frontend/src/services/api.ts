import axios from 'axios';
import {
  GeneratePPTRequest,
  APIResponse,
  PPTData,
  PPTTemplateItem,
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

const sleepWithSignal = (ms: number, signal?: AbortSignal): Promise<boolean> =>
  new Promise((resolve) => {
    if (signal?.aborted) {
      resolve(false);
      return;
    }
    const timer = setTimeout(() => {
      signal?.removeEventListener('abort', onAbort);
      resolve(true);
    }, ms);
    const onAbort = () => {
      clearTimeout(timer);
      resolve(false);
    };
    signal?.addEventListener('abort', onAbort, { once: true });
  });

const pollTaskStatus = async <T>(
  taskId: string,
  statusEndpoint: string,
  maxAttempts: number = 60,
  intervalMs: number = 3000,
  signal?: AbortSignal,
): Promise<APIResponse<T>> => {
  let attempts = 0;

  while (attempts < maxAttempts) {
    const shouldContinue = await sleepWithSignal(intervalMs, signal);
    if (!shouldContinue || signal?.aborted) {
      return {
        success: false,
        error: '任务轮询已取消',
      };
    }
    attempts++;

    try {
      const statusResponse = await axios.get(
        `${getBackendBase()}/api${statusEndpoint}/${taskId}`,
        {
          withCredentials: true,
          headers: { 'Content-Type': 'application/json' },
          signal,
        },
      );

      const status = statusResponse.data?.data?.status;
      if (status === 'completed') {
        return {
          success: true,
          data: statusResponse.data.data.result,
          message: '任务完成',
        };
      }
      if (status === 'failed') {
        return {
          success: false,
          error: statusResponse.data.error || '任务失败',
        };
      }
    } catch (error: any) {
      if (error?.name === 'CanceledError' || error?.code === 'ERR_CANCELED' || signal?.aborted) {
        return {
          success: false,
          error: '任务轮询已取消',
        };
      }
      console.error('轮询任务状态失败', error);
    }
  }

  return {
    success: false,
    error: '任务超时，请重试',
  };
};

api.interceptors.request.use(
  (config) => config,
  (error) => Promise.reject(error),
);

api.interceptors.response.use(
  (response) => response.data,
  (error) => {
    if (error.response) {
      console.error('API Error:', error.response.status, error.response.data);
    } else {
      console.error('API Error:', error.message);
    }
    return Promise.reject(error);
  },
);

export const reportAPI = {
  export: async (content: string, format: string, filename?: string): Promise<APIResponse<{ file_path: string; filename: string }>> => {
    return api.post('/reports/export', { content, format, filename });
  },

  download: (filename: string): string => {
    return `${getBackendBase()}/api/reports/download/${encodeURIComponent(filename)}`;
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

export interface NormalizedTemplatesData {
  items: PPTTemplateItem[];
  decks: Record<string, any>;
  layouts: Record<string, any>;
  brands: Record<string, any>;
}

export const pptAPI = {
  getTemplates: async (): Promise<APIResponse<NormalizedTemplatesData>> => {
    const res = (await api.get('/ppt/templates')) as unknown as APIResponse<any>;
    if (!res?.success) {
      return res;
    }
    const raw = res.data;
    if (Array.isArray(raw)) {
      return {
        ...res,
        data: {
          items: raw as PPTTemplateItem[],
          decks: {},
          layouts: {},
          brands: {},
        },
      };
    }
    return {
      ...res,
      data: {
        items: Array.isArray(raw?.items) ? raw.items : [],
        decks: raw?.decks || {},
        layouts: raw?.layouts || {},
        brands: raw?.brands || {},
      },
    };
  },

  listGenerated: async (): Promise<APIResponse<{ files: Array<{ filename: string; size: number; created_at: string; download_url: string }>; total: number }>> => {
    return api.get('/ppt/list');
  },

  generateAndWait: async (
    request: GeneratePPTRequest,
    onProgress?: (status: string) => void,
    signal?: AbortSignal,
  ): Promise<APIResponse<PPTData>> => {
    const submitResponse = (await api.post('/ppt/generate', request, {
      signal,
    })) as unknown as APIResponse<{ task_id: string }>;
    if (!submitResponse.success || !submitResponse.data?.task_id) {
      return {
        success: false,
        error: submitResponse.error || submitResponse.message || '提交 PPT 生成任务失败',
      };
    }
    onProgress?.('任务已提交，正在生成 PPT...');
    return pollTaskStatus<PPTData>(submitResponse.data.task_id, '/ppt/task', 200, 3000, signal);
  },

  download: (filename: string): string => {
    return `${getBackendBase()}/api/ppt/download/${encodeURIComponent(filename)}`;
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
  check: async (): Promise<HealthStatus> => {
    return api.get('/health');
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
        const response = await fetch(`${baseUrl}/api/agent-loop/${taskId}/stream`, {
          signal: controller.signal,
          credentials: 'include',
          headers: { Accept: 'text/event-stream' },
        });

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
            // 忽略 SSE 注释与服务端 : heartbeat 保活行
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

        // 流结束时刷新可能残留的最后一行数据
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

  interrupt: async (taskId: string): Promise<APIResponse<void>> => {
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
