import type {
  AgentEvent,
  ChatMessage,
  Project,
  ProviderStatusResponse,
  RouterSettings,
  SkillSummary,
  TaskItem,
  WorkspaceState,
} from "./types";

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(init?.headers || {}) },
    ...init,
  });
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const body = await res.json();
      if (body?.detail) detail = String(body.detail);
    } catch {
      // keep default status text
    }
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

export const api = {
  getWorkspace: () => req<WorkspaceState>("/api/workspace"),
  selectWorkspace: (workspace_root: string) =>
    req<{ workspace_root: string }>("/api/workspace/select", {
      method: "POST",
      body: JSON.stringify({ workspace_root }),
    }),
  indexProject: (projectId: number) =>
    req<{ repos_count: number; indexed_at: string }>(`/api/projects/${projectId}/index`, {
      method: "POST",
    }),
  createWorkspaceProject: (name: string, path: string, description = "") =>
    req<Project>("/api/workspace/create-project", {
      method: "POST",
      body: JSON.stringify({ name, path: path || null, description, scaffold_docs: false }),
    }),
  deleteProject: (projectId: number) =>
    req<{ deleted: boolean; project_id: number }>(`/api/projects/${projectId}`, {
      method: "DELETE",
    }),
  registerExistingProject: (path: string, scaffold_docs = false) =>
    req<Project>("/api/projects", {
      method: "POST",
      body: JSON.stringify({ path, scaffold_docs }),
    }),

  getProviders: () => req<ProviderStatusResponse>("/api/router/providers"),
  updateRouterSettings: (patch: Partial<RouterSettings>) =>
    req<RouterSettings>("/api/router/settings", {
      method: "PATCH",
      body: JSON.stringify(patch),
    }),

  getChat: (projectId: number) => req<ChatMessage[]>(`/api/projects/${projectId}/chat`),
  sendChat: (
    projectId: number,
    message: string,
    mode: "chat" | "debug" | "assign_task",
    raw_logs = "",
    require_private = false
  ) =>
    req<{
      user_message: ChatMessage;
      assistant_message: ChatMessage;
    }>(`/api/projects/${projectId}/chat`, {
      method: "POST",
      body: JSON.stringify({ message, mode, raw_logs, require_private }),
    }),

  getTasks: (projectId?: number) =>
    req<TaskItem[]>(projectId ? `/api/tasks?project_id=${projectId}` : "/api/tasks"),
  createTask: (project_id: number, title: string, description: string, task_type: string) =>
    req<TaskItem>("/api/tasks", {
      method: "POST",
      body: JSON.stringify({ project_id, title, description, task_type }),
    }),
  runTask: (taskId: number, run_gates = true) =>
    req<Record<string, unknown>>(`/api/tasks/${taskId}/run`, {
      method: "POST",
      body: JSON.stringify({ run_gates }),
    }),
  getTaskDiff: (taskId: number) =>
    req<{ status: string; diff_stat: string; diff: string }>(`/api/tasks/${taskId}/diff`),
  approveTask: (taskId: number, learned_lesson?: string) =>
    req<Record<string, unknown>>(`/api/tasks/${taskId}/approve`, {
      method: "POST",
      body: JSON.stringify({ learned_lesson: learned_lesson || null }),
    }),
  commitTask: (taskId: number, message: string) =>
    req<{ branch: string; commit_hash: string; message: string }>(`/api/tasks/${taskId}/commit`, {
      method: "POST",
      body: JSON.stringify({ message }),
    }),
  sendLeadFeedback: (projectId: number, task_id: number, content: string, auto_rework = false) =>
    req<Record<string, unknown>>(`/api/projects/${projectId}/lead-feedback`, {
      method: "POST",
      body: JSON.stringify({ task_id, content, auto_rework }),
    }),

  getEvents: (limit = 40) => req<AgentEvent[]>(`/api/events?limit=${limit}`),

  listSkills: () => req<SkillSummary[]>("/api/skills"),
  getSkill: (name: string) => req<{ name: string; content: string }>(`/api/skills/${name}`),
  learnSkill: (title: string, lesson: string, project_name: string, stack: string) =>
    req<Record<string, unknown>>("/api/skills/learn", {
      method: "POST",
      body: JSON.stringify({ title, lesson, project_name, stack }),
    }),
};
