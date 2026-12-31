// 报告生成模式
export type ReportMode = 'ai' | 'document' | 'search' | 'single_paper' | 'paper_compare' | 'literature_review';

// PaperPilot 学术研究垂直模式
export type ResearchMode = 'single_paper' | 'paper_compare' | 'literature_review' | 'general';

// arXiv 论文元数据
export interface ArxivPaper {
  arxiv_id: string;
  versioned_id?: string;
  title: string;
  authors: string[];
  summary: string;
  published: string;
  updated?: string;
  categories?: string[];
  primary_category?: string;
  comment?: string;
  abs_url: string;
  pdf_url: string;
  bibtex_key?: string;
  bibtex?: string;
}

// 论文拉取与结构化解析预览
export interface PaperFetchResult {
  paper: ArxivPaper;
  page_count: number;
  is_two_column: boolean;
  section_names: string[];
  references_count: number;
  stats: {
    raw_chars: number;
    cleaned_chars: number;
    references_chars: number;
    header_footer_chars: number;
    saved_chars: number;
    compression_ratio: number;
    estimated_tokens_raw: number;
    estimated_tokens_cleaned: number;
  };
  preview: string;
}

// 引用溯源核验报告
export interface CitationReport {
  status: 'verified' | 'warning' | 'uncited';
  grounding_rate: number;
  cited_count: number;
  verified_count: number;
  unverified_count: number;
  page_anchors_count: number;
  cited_arxiv_ids: string[];
  verified_ids: string[];
  unverified_ids: string[];
  verified_papers: Array<{
    arxiv_id: string;
    title: string;
    authors: string[];
    published: string;
    primary_category?: string;
    abs_url: string;
    bibtex_key?: string;
  }>;
  warnings: string[];
  bibtex: string;
}

// 认证用户模型
export interface AuthUser {
  id: string;
  username: string;
  email?: string;
  nickname?: string;
  role: 'admin' | 'user' | string;
  created_at: string;
  is_active: boolean;
}

export interface AuthTokenPayload {
  access_token: string;
  token_type: string;
  expires_in: number;
  user: AuthUser;
}

// 报告格式
export type ReportFormat = 'markdown' | 'word' | 'pdf';

// 报告章节
export interface ReportSection {
  title: string;
  content: string;
}

// 报告数据
export interface Report {
  id?: string;
  topic: string;
  mode: ReportMode;
  format: ReportFormat;
  content: string;
  sections: ReportSection[];
  created_at: string;
}

// 后端结构化健康状态
export interface HealthStatus {
  status: string;
  version?: string;
  uptime_seconds?: number;
  timestamp?: string;
  checks?: {
    llm_configured?: boolean;
    llm_reachable?: boolean;
    llm_provider?: string | null;
    llm_error?: string | null;
    llm_checked_at?: string | null;
    tavily_configured?: boolean;
    tools_registered?: number;
    active_tasks?: number;
    data_dir_writable?: boolean;
  };
}

// Agent Loop 轨迹摘要
export interface TraceSummary {
  trace_id: string;
  goal: string;
  status: string;
  total_tokens: number;
  started_at?: string;
  finished_at?: string;
}

// 搜索结果
export interface SearchResult {
  title: string;
  url: string;
  snippet: string;
}

// 搜索响应
export interface SearchResponse {
  query: string;
  results: SearchResult[];
  summary: string;
  total: number;
}

// 问答历史
export interface QAHistoryItem {
  id: string;
  session_id: string;
  report_topic?: string;
  report_content?: string;
  messages: Array<{ role: string; content: string }>;
  timestamp: string;
}

// 对话消息
export interface ConversationMessage {
  role: 'user' | 'assistant';
  content: string;
  timestamp: string;
  metadata: Record<string, any>;
}

// 记忆项
export interface MemoryItem {
  id: string;
  content: string;
  timestamp: string;
  importance: number;
}

// API响应
export interface APIResponse<T = any> {
  success: boolean;
  data?: T;
  message?: string;
  error?: string;
}

// 文件上传响应
export interface FileUploadResponse {
  file_path: string;
  file_name: string;
  file_size: number;
  file_type: string;
  upload_time: string;
}

// 历史记录响应
export interface HistoryResponse {
  conversations: ConversationMessage[];
  qa_history: QAHistoryItem[];
  total: number;
}

// 搜索时间范围
export interface DateRange {
  start?: string;  // YYYY-MM-DD
  end?: string;    // YYYY-MM-DD
}

// 生成报告请求
export interface GenerateReportRequest {
  topic: string;
  mode: ReportMode;
  format: ReportFormat;
  file_path?: string;
  include_search: boolean;
  additional_requirements?: string;
  date_range?: DateRange;
}

// 修改报告请求
export interface ModifyReportRequest {
  report: string;
  modifications: string;
  format: ReportFormat;
  search_context?: string;
}

// 问答请求
export interface AskQuestionRequest {
  question: string;
  report: string;
  session_id?: string;
  conversation_id?: string;
  messages?: Array<{ role: string; content: string }>;
}

// 搜索请求
export interface SearchRequest {
  query: string;
  max_results: number;
}

// 分析文档请求
export interface AnalyzeDocumentRequest {
  file_path: string;
  file_type: string;
  action: 'analyze' | 'extract' | 'summarize';
}

// ===== Agent Loop 类型 =====

export interface AgentLoopRunRequest {
  goal: string;
  tools?: string[];
  tool_group?: string;
  max_loops?: number;
  model?: 'smart' | 'fast';
  context_strategy?: string;
  file_path?: string;
  file_paths?: string[];
  arxiv_ids?: string[];
  research_mode?: ResearchMode;
  include_search?: boolean;
  topic?: string;
  additional_requirements?: string;
}

export interface AgentLoopRunResponse {
  task_id: string;
  status: string;
  stream_url: string;
}

export interface LoopEvent {
  loop: number;
  type: string; // "start" | "think_chunk" | "think" | "tool_call" | "observe" | "ask_user" | "done" | "error"
  stage?: string; // 流水线阶段（文件报告流程）：解析文档 / 搜索补充 / 生成报告
  content?: string;
  tool?: string;
  tool_call_id?: string;
  tool_input?: Record<string, any>;
  tool_output?: string;
  result?: string;
  status?: string;
  tokens?: number;
  duration?: number;
  timestamp?: string;
}

export interface AgentLoopTrace {
  trace_id: string;
  goal: string;
  status: string;
  total_loops: number;
  total_tokens: number;
  started_at?: string;
  finished_at?: string;
  steps: LoopEvent[];
  token_budget?: Record<string, any>;
}

export interface ToolInfo {
  name: string;
  description: string;
  enabled: boolean;
  timeout: number;
  group: string;
}

export interface AskUserReply {
  tool_call_id: string;
  answer: string;
}
