import type {
  ApprovalRequest,
  AutomationExecutionDetail,
  AutomationResponse,
  CreateAutomationExecutionRequest,
  CreateTestGenerationRequest,
  CreateWorkflowRequest,
  DiffResponse,
  FrameworkOverview,
  LogFilters,
  LogListResponse,
  WorkflowDebugBundle,
  RegistryDomain,
  RegistryTestEntry,
  TestCase,
  TestGenerationDetail,
  WorkflowDetail,
  WorkflowEvent,
  WorkflowStatusResponse,
  WorkflowSummary,
} from "./types";

const API_BASE = (import.meta.env.VITE_API_URL ?? "").replace(/\/$/, "");

export class ApiError extends Error {
  readonly status: number;
  readonly body: unknown;

  constructor(message: string, status: number, body: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.body = body;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const isFormData = init?.body instanceof FormData;
  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {
      Accept: "application/json",
      ...(init?.body && !isFormData ? { "Content-Type": "application/json" } : {}),
      ...init?.headers,
    },
  });

  const text = await response.text();
  let body: unknown = null;
  if (text) {
    try {
      body = JSON.parse(text) as unknown;
    } catch {
      body = text;
    }
  }

  if (!response.ok) {
    const detail =
      typeof body === "object" && body !== null && "detail" in body
        ? String((body as { detail: unknown }).detail)
        : response.statusText;
    throw new ApiError(detail || `Request failed (${response.status})`, response.status, body);
  }

  return body as T;
}

export const api = {
  listWorkflows: () => request<WorkflowSummary[]>("/api/v1/workflows"),

  createWorkflow: (payload: CreateWorkflowRequest) =>
    request<WorkflowSummary>("/api/v1/workflows", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  getWorkflow: (id: string) => request<WorkflowDetail>(`/api/v1/workflows/${id}`),

  getStatus: (id: string) => request<WorkflowStatusResponse>(`/api/v1/workflows/${id}/status`),

  getEvents: (id: string, limit = 200) =>
    request<WorkflowEvent[]>(`/api/v1/workflows/${id}/events?limit=${limit}`),

  getTestCases: (id: string) => request<TestCase[]>(`/api/v1/workflows/${id}/test-cases`),

  approve: (id: string, payload: ApprovalRequest) =>
    request<WorkflowDetail>(`/api/v1/workflows/${id}/approve`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  reject: (id: string, payload: ApprovalRequest) =>
    request<WorkflowDetail>(`/api/v1/workflows/${id}/reject`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  cancel: (id: string, reason?: string) =>
    request<WorkflowDetail>(`/api/v1/workflows/${id}/cancel`, {
      method: "POST",
      body: JSON.stringify(reason ? { reason } : {}),
    }),

  retry: (id: string) =>
    request<WorkflowDetail>(`/api/v1/workflows/${id}/retry`, { method: "POST" }),

  getAutomation: (id: string) => request<AutomationResponse>(`/api/v1/workflows/${id}/automation`),

  getDiff: (id: string) => request<DiffResponse>(`/api/v1/workflows/${id}/diff`),

  createPullRequest: (id: string) =>
    request<WorkflowDetail>(`/api/v1/workflows/${id}/create-pr`, { method: "POST" }),

  health: () => request<{ status: string }>("/health"),

  // ─── Phase 1: Test Generation ─────────────────────────────────────────────

  createTestGeneration: (payload: CreateTestGenerationRequest) =>
    request<TestGenerationDetail>("/api/v1/workflows/test-generation", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  getTestGeneration: (id: string) =>
    request<TestGenerationDetail>(`/api/v1/workflows/${id}/test-generation`),

  downloadExcel: (id: string) => `${API_BASE}/api/v1/workflows/${id}/excel`,

  // ─── Phase 2: Automation Execution ────────────────────────────────────────

  createAutomationExecution: (file: File, payload: CreateAutomationExecutionRequest) => {
    const formData = new FormData();
    formData.append("excel_file", file);
    formData.append("repository", payload.repository);
    formData.append("automation_profile", payload.automation_profile);
    if (payload.target_url) formData.append("target_url", payload.target_url);
    return request<AutomationExecutionDetail>("/api/v1/workflows/automation-execution", {
      method: "POST",
      body: formData,
      headers: {},
    });
  },

  getAutomationExecution: (id: string) =>
    request<AutomationExecutionDetail>(`/api/v1/workflows/${id}/automation-execution`),

  // ─── Registry ─────────────────────────────────────────────────────────────

  getRegistry: (repo?: string) =>
    request<RegistryDomain[]>(`/api/v1/registry${repo ? `?repo=${encodeURIComponent(repo)}` : ""}`),

  getRegistryDomain: (domain: string) =>
    request<RegistryTestEntry[]>(`/api/v1/registry/${encodeURIComponent(domain)}`),

  getFramework: (repo: string) =>
    request<FrameworkOverview>(`/api/v1/registry/framework/${encodeURIComponent(repo)}`),

  syncRegistry: () => request<{ status: string }>("/api/v1/registry/sync", { method: "POST" }),

  // ─── API Logs ─────────────────────────────────────────────────────────────

  getLogs: (filters?: LogFilters) => {
    const params = new URLSearchParams();
    if (filters) {
      if (filters.page) params.set("page", String(filters.page));
      if (filters.page_size) params.set("page_size", String(filters.page_size));
      if (filters.event_type) params.set("event_type", filters.event_type);
      if (filters.status) params.set("status", filters.status);
      if (filters.workflow_id) params.set("workflow_id", filters.workflow_id);
      if (filters.node) params.set("node", filters.node);
      if (filters.search) params.set("search", filters.search);
      if (filters.from) params.set("from", filters.from);
      if (filters.to) params.set("to", filters.to);
    }
    const qs = params.toString();
    return request<LogListResponse>(`/api/v1/logs${qs ? `?${qs}` : ""}`);
  },

  getLogEventTypes: () => request<string[]>("/api/v1/logs/event-types"),

  getWorkflowDebug: (workflowId: string) =>
    request<WorkflowDebugBundle>(`/api/v1/logs/${workflowId}/debug`),
};
