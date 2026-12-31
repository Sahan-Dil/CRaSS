import type {
  AgentEvent,
  ChatMessage,
  ExtensionsOverview,
  GitHubIssueItem,
  GitHubPRItem,
  GitRepoInfo,
  PRReviewResult,
  ProModelsInfo,
  Project,
  ProjectFileEntry,
  ProviderStatusResponse,
  RewindResult,
  RouterSettings,
  SkillSummary,
  TaskItem,
  UploadedAttachment,
  WorkflowItem,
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
  createWorkspaceProject: (
    name: string,
    path: string,
    description = "",
    auto_create_folder = false
  ) =>
    req<Project>("/api/workspace/create-project", {
      method: "POST",
      body: JSON.stringify({
        name,
        path: path.trim() ? path.trim() : null,
        description,
        auto_create_folder,
        scaffold_docs: false,
      }),
    }),
  createQuickChat: (title = "", description = "") =>
    req<Project>("/api/chats/new", {
      method: "POST",
      body: JSON.stringify({ title: title.trim() || null, description }),
    }),
  deleteProject: (projectId: number, delete_managed_files = false) =>
    req<{
      deleted: boolean;
      project_id: number;
      kind?: string;
      removed_managed_folder?: boolean;
    }>(`/api/projects/${projectId}?delete_managed_files=${delete_managed_files ? "true" : "false"}`, {
      method: "DELETE",
    }),
  clearChatHistory: (projectId: number) =>
    req<{ cleared: boolean; deleted_messages: number }>(`/api/projects/${projectId}/chat`, {
      method: "DELETE",
    }),
  openProjectFolder: (projectId: number) =>
    req<{ opened: boolean; path: string }>(`/api/projects/${projectId}/open-folder`, {
      method: "POST",
    }),
  renameProject: (projectId: number, name: string) =>
    req<Project>(`/api/projects/${projectId}`, {
      method: "PATCH",
      body: JSON.stringify({ name }),
    }),
  uploadProjectFile: async (projectId: number, file: File): Promise<UploadedAttachment> => {
    const fd = new FormData();
    fd.append("file", file);
    const res = await fetch(`/api/projects/${projectId}/upload`, {
      method: "POST",
      body: fd,
    });
    if (!res.ok) {
      let detail = `Upload failed (HTTP ${res.status})`;
      try {
        const body = await res.json();
        if (body?.detail) detail = String(body.detail);
      } catch {
        // ignore
      }
      throw new Error(detail);
    }
    return res.json() as Promise<UploadedAttachment>;
  },
  stopAgent: (projectId: number) =>
    req<{ project_id: number; cancelled: boolean; killed_processes: number }>(
      `/api/projects/${projectId}/stop`,
      { method: "POST" }
    ),
  listProjectTree: (projectId: number, subpath = "") =>
    req<{ root: string; files: ProjectFileEntry[] }>(
      `/api/projects/${projectId}/tree?subpath=${encodeURIComponent(subpath)}`
    ),
  readProjectFileText: (projectId: number, path: string) =>
    req<{ rel_path: string; filename: string; content: string; truncated: boolean }>(
      `/api/projects/${projectId}/file-text?path=${encodeURIComponent(path)}`
    ),
  deleteProjectFile: (projectId: number, relPath: string) =>
    req<{ deleted: boolean; rel_path: string }>(
      `/api/projects/${projectId}/files/${relPath.split("/").map(encodeURIComponent).join("/")}`,
      { method: "DELETE" }
    ),
  getProModels: () => req<ProModelsInfo>("/api/pro/models"),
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
    mode: "chat" | "debug" | "assign_task" | "plan_workflow",
    raw_logs = "",
    require_private = false,
    attachments: UploadedAttachment[] = [],
    model_override?: string
  ) =>
    req<{
      user_message: ChatMessage;
      assistant_message: ChatMessage;
      workflow?: WorkflowItem;
    }>(`/api/projects/${projectId}/chat`, {
      method: "POST",
      body: JSON.stringify({
        message,
        mode,
        raw_logs,
        require_private,
        attachments,
        model_override: model_override || null,
      }),
    }),
  rewindChat: (projectId: number, messageId: number) =>
    req<RewindResult>(`/api/projects/${projectId}/chat/${messageId}/rewind`, {
      method: "POST",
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
  rollbackTask: (taskId: number) =>
    req<{
      task_id: number;
      rolled_back: boolean;
      already_rolled_back: boolean;
      message: string;
      restored: string[];
      deleted: string[];
      repos_affected: string[];
    }>(`/api/tasks/${taskId}/rollback`, {
      method: "POST",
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

  // Phase 7: Multi-Repo Git & GitHub Cards/Issues, PR Create, AI PR Review & Merge
  listGitRepos: (projectId: number) =>
    req<GitRepoInfo[]>(`/api/projects/${projectId}/git/repos`),
  listGitIssues: (projectId: number, repo = "") =>
    req<GitHubIssueItem[]>(
      `/api/projects/${projectId}/git/issues?repo=${encodeURIComponent(repo)}`
    ),
  createGitIssue: (
    projectId: number,
    repo: string,
    title: string,
    body: string,
    labels: string[],
    project_board: string
  ) =>
    req<{ number: number | null; title: string; url: string }>(
      `/api/projects/${projectId}/git/issues`,
      {
        method: "POST",
        body: JSON.stringify({ repo, title, body, labels, project_board }),
      }
    ),
  listGitPRs: (projectId: number, repo = "") =>
    req<GitHubPRItem[]>(
      `/api/projects/${projectId}/git/prs?repo=${encodeURIComponent(repo)}`
    ),
  createGitPR: (
    projectId: number,
    repo: string,
    title: string,
    body: string,
    base_branch: string,
    draft: boolean
  ) =>
    req<{ number: number | null; title: string; url: string }>(
      `/api/projects/${projectId}/git/prs`,
      {
        method: "POST",
        body: JSON.stringify({ repo, title, body, base_branch, draft, push_branch_first: true }),
      }
    ),
  reviewGitPR: (projectId: number, prNumber: number, repo: string, post_to_github = false) =>
    req<PRReviewResult>(`/api/projects/${projectId}/git/prs/${prNumber}/review`, {
      method: "POST",
      body: JSON.stringify({ repo, post_to_github }),
    }),
  mergeGitPR: (
    projectId: number,
    prNumber: number,
    repo: string,
    method: "squash" | "merge" | "rebase" = "squash",
    delete_branch = false
  ) =>
    req<{ merged: boolean; pr_number: number; method: string }>(
      `/api/projects/${projectId}/git/prs/${prNumber}/merge`,
      {
        method: "POST",
        body: JSON.stringify({ repo, method, delete_branch }),
      }
    ),

  // Phase 9: Dynamic Workflows, Pro Orchestrator, Extensions/MCP & Project Skills
  listWorkflows: (projectId: number) =>
    req<WorkflowItem[]>(`/api/projects/${projectId}/workflows`),
  planWorkflow: (
    projectId: number,
    goal: string,
    preferred_engine: "auto" | "agy" | "claude" | "free" = "auto",
    require_private = false
  ) =>
    req<WorkflowItem>(`/api/projects/${projectId}/workflows/plan`, {
      method: "POST",
      body: JSON.stringify({ goal, preferred_engine, require_private }),
    }),
  executeWorkflow: (
    workflowId: number,
    options: {
      create_branch?: boolean;
      feature_branch?: string;
      target_repo?: string;
      create_github_card?: boolean;
      track_time?: boolean;
      auto_update_skills?: boolean;
      preferred_engine?: "auto" | "agy" | "claude" | "free";
      require_private?: boolean;
      resume_failed?: boolean;
    }
  ) =>
    req<{
      workflow: WorkflowItem;
      task: TaskItem | null;
      written_files: string[];
      updated_skills: string[];
    }>(`/api/workflows/${workflowId}/execute`, {
      method: "POST",
      body: JSON.stringify(options),
    }),
  deployWorkflowTest: (workflowId: number, test_branch = "test", push = false) =>
    req<{ deployed: boolean; source_branch: string; test_branch: string; pushed: boolean }>(
      `/api/workflows/${workflowId}/deploy-test`,
      {
        method: "POST",
        body: JSON.stringify({ test_branch, push }),
      }
    ),
  openWorkflowPR: (
    workflowId: number,
    base_branch = "main",
    title?: string,
    draft = false
  ) =>
    req<{ number: number | null; url: string; title: string }>(
      `/api/workflows/${workflowId}/open-pr`,
      {
        method: "POST",
        body: JSON.stringify({ base_branch, title: title || null, draft, push_branch_first: true }),
      }
    ),
  getExtensions: () => req<ExtensionsOverview>("/api/extensions"),
  addMCPServer: (payload: {
    target_cli: "agy" | "claude";
    name: string;
    command_or_url: string;
    args: string[];
    transport: "stdio" | "http" | "sse";
  }) =>
    req<{ added: boolean; cli: string; name: string; output: string }>("/api/extensions/mcp", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  removeMCPServer: (target_cli: "agy" | "claude", name: string) =>
    req<{ removed: boolean }>(`/api/extensions/mcp/${target_cli}/${encodeURIComponent(name)}`, {
      method: "DELETE",
    }),
  listProjectSkills: (projectId: number) =>
    req<{ project_skills: SkillSummary[]; shared_skills: SkillSummary[] }>(
      `/api/projects/${projectId}/skills`
    ),
  generateProjectSkill: (projectId: number, topic = "") =>
    req<{ skill: SkillSummary; provider: string; content: string }>(
      `/api/projects/${projectId}/skills/generate`,
      {
        method: "POST",
        body: JSON.stringify({ topic }),
      }
    ),
};
