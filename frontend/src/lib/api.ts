// Thin client for the FastAPI backend.
//
// Token storage strategy (chosen: localStorage — the simpler option):
//   - localStorage + in-memory: trivial to set up, works entirely client-side,
//     survives page refresh. Downside: readable by JS, so it's vulnerable to XSS
//     token theft, and it's invisible to Next.js middleware (which only sees
//     cookies), so the /dashboard guard has to run client-side.
//   - httpOnly cookie via a Next.js route proxy: the token is not reachable from
//     JS (safer against XSS) and middleware can read it for server-side guards,
//     but it needs a proxy layer and CSRF consideration.
// We use localStorage for now and guard /dashboard with a client-side layout.

export const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

const ACCESS_KEY = "wfp.access_token";
const REFRESH_KEY = "wfp.refresh_token";

export interface User {
  id: string;
  email: string;
  role: "admin" | "editor" | "viewer";
  created_at: string;
  updated_at: string;
}

export const tokenStore = {
  getAccess(): string | null {
    if (typeof window === "undefined") return null;
    return window.localStorage.getItem(ACCESS_KEY);
  },
  getRefresh(): string | null {
    if (typeof window === "undefined") return null;
    return window.localStorage.getItem(REFRESH_KEY);
  },
  set(access: string, refresh?: string) {
    if (typeof window === "undefined") return;
    window.localStorage.setItem(ACCESS_KEY, access);
    if (refresh) window.localStorage.setItem(REFRESH_KEY, refresh);
  },
  clear() {
    if (typeof window === "undefined") return;
    window.localStorage.removeItem(ACCESS_KEY);
    window.localStorage.removeItem(REFRESH_KEY);
  },
};

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function parseError(res: Response): Promise<string> {
  try {
    const data = await res.json();
    if (typeof data?.detail === "string") return data.detail;
    if (Array.isArray(data?.detail) && data.detail[0]?.msg) {
      return data.detail[0].msg;
    }
    return res.statusText;
  } catch {
    return res.statusText;
  }
}

async function request<T>(
  path: string,
  options: RequestInit = {},
  retryOn401 = true,
): Promise<T> {
  const headers = new Headers(options.headers);
  headers.set("Content-Type", "application/json");
  const access = tokenStore.getAccess();
  if (access) headers.set("Authorization", `Bearer ${access}`);

  const res = await fetch(`${API_BASE_URL}${path}`, { ...options, headers });

  // Transparently try a refresh once on an expired access token.
  if (res.status === 401 && retryOn401 && tokenStore.getRefresh()) {
    const refreshed = await tryRefresh();
    if (refreshed) return request<T>(path, options, false);
  }

  if (!res.ok) {
    throw new ApiError(res.status, await parseError(res));
  }

  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

async function tryRefresh(): Promise<boolean> {
  const refresh = tokenStore.getRefresh();
  if (!refresh) return false;
  try {
    const res = await fetch(`${API_BASE_URL}/auth/refresh`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ refresh_token: refresh }),
    });
    if (!res.ok) return false;
    const data = (await res.json()) as { access_token: string };
    tokenStore.set(data.access_token);
    return true;
  } catch {
    return false;
  }
}

export interface TokenPair {
  access_token: string;
  refresh_token: string;
  token_type: string;
}

export const api = {
  async register(email: string, password: string): Promise<User> {
    return request<User>("/auth/register", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    });
  },

  async login(email: string, password: string): Promise<TokenPair> {
    const tokens = await request<TokenPair>("/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    });
    tokenStore.set(tokens.access_token, tokens.refresh_token);
    return tokens;
  },

  async me(): Promise<User> {
    return request<User>("/auth/me", { method: "GET" });
  },

  logout() {
    tokenStore.clear();
  },

  // --- Workflows ---
  async createWorkflow(payload: WorkflowWrite): Promise<Workflow> {
    return request<Workflow>("/workflows", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  async getWorkflow(id: string): Promise<Workflow> {
    return request<Workflow>(`/workflows/${id}`, { method: "GET" });
  },

  async updateWorkflow(id: string, payload: WorkflowWrite): Promise<Workflow> {
    return request<Workflow>(`/workflows/${id}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    });
  },

  async listWorkflows(): Promise<Workflow[]> {
    return request<Workflow[]>("/workflows", { method: "GET" });
  },

  async runWorkflow(id: string): Promise<WorkflowRun> {
    return request<WorkflowRun>(`/workflows/${id}/run`, { method: "POST" });
  },

  async getRun(workflowId: string, runId: string): Promise<WorkflowRunDetail> {
    return request<WorkflowRunDetail>(
      `/workflows/${workflowId}/runs/${runId}`,
      { method: "GET" },
    );
  },

  async createUploadUrl(
    filename: string,
    contentType: string,
  ): Promise<PresignUpload> {
    return request<PresignUpload>("/files/upload-url", {
      method: "POST",
      body: JSON.stringify({ filename, content_type: contentType }),
    });
  },
};

export interface PresignUpload {
  file_key: string;
  upload_url: string;
}

// Upload a file directly to a presigned MinIO URL (PUT), reporting progress.
// Uses XMLHttpRequest because fetch() can't report upload progress.
export function uploadFileToUrl(
  uploadUrl: string,
  file: File,
  onProgress?: (percent: number) => void,
): Promise<void> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("PUT", uploadUrl);
    if (file.type) xhr.setRequestHeader("Content-Type", file.type);
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && onProgress) {
        onProgress(Math.round((event.loaded / event.total) * 100));
      }
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) resolve();
      else reject(new Error(`Upload failed (HTTP ${xhr.status})`));
    };
    xhr.onerror = () => reject(new Error("Upload failed (network error)"));
    xhr.send(file);
  });
}

// Build the WebSocket URL for a run's live event stream. The JWT is passed as a
// query param since browsers can't set headers on a WebSocket handshake.
export function runEventsWsUrl(runId: string): string {
  const wsBase = API_BASE_URL.replace(/^http/i, "ws");
  const token = tokenStore.getAccess() ?? "";
  return `${wsBase}/ws/runs/${runId}?token=${encodeURIComponent(token)}`;
}

export type WorkflowStatus = "draft" | "published" | "archived";

export interface WorkflowGraph {
  nodes: unknown[];
  edges: unknown[];
  [key: string]: unknown;
}

export interface Workflow {
  id: string;
  owner_id: string;
  name: string;
  description: string | null;
  version: number;
  status: WorkflowStatus;
  graph_json: WorkflowGraph;
  created_at: string;
  updated_at: string;
}

export interface WorkflowWrite {
  name: string;
  description?: string | null;
  graph_json: WorkflowGraph;
}

export type RunStatus =
  | "pending"
  | "running"
  | "succeeded"
  | "failed"
  | "cancelled"
  | "skipped";

export interface WorkflowRun {
  id: string;
  workflow_id: string;
  status: RunStatus;
  triggered_by: string | null;
  started_at: string | null;
  finished_at: string | null;
  error_message: string | null;
  created_at: string;
}

export interface NodeExecution {
  id: string;
  run_id: string;
  node_id: string;
  status: RunStatus;
  input_data: Record<string, unknown>;
  output_data: Record<string, unknown> | null;
  error: string | null;
  retry_count: number;
  started_at: string | null;
  finished_at: string | null;
}

export interface WorkflowRunDetail extends WorkflowRun {
  node_executions: NodeExecution[];
}
