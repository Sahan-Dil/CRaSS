export interface Project {
  id: number;
  name: string;
  path: string;
  primary_stack: string;
  detected_tools: string[];
  package_manager: string;
  gates: Array<{ name: string; command: string; required: boolean }>;
  default_branch: string;
  handbook_path: string;
  agents_md_path: string;
  is_default?: boolean;
  kind?: "project" | "quick_chat";
  is_managed_workspace?: boolean;
  description?: string;
  context_notes?: string;
  vscode_uri: string;
  created_at: string;
  updated_at: string;
}

export interface MediaFileItem {
  rel_path: string;
  filename: string;
  media_type: "image" | "video" | "audio";
  size_bytes: number;
}

export interface UploadedAttachment {
  rel_path: string;
  abs_path?: string;
  filename: string;
  original_name?: string;
  content_type?: string;
  media_type: "image" | "video" | "audio" | "file";
  size_bytes: number;
}

export interface ProjectFileEntry {
  rel_path: string;
  filename: string;
  folder: string;
  ext: string;
  media_type: "image" | "video" | "audio" | "text" | "file";
  size_bytes: number;
  modified_ts: number;
}

export interface FreeModelOption {
  id: string;
  provider_id: string;
  display_name: string;
  model: string;
  tier: string;
}

export interface ProModelsInfo {
  agy_installed: boolean;
  agy_enabled: boolean;
  agy_models: string[];
  agy_quota: string;
  claude_installed: boolean;
  claude_enabled: boolean;
  claude_models: string[];
  prefer_free_tier: boolean;
  free_models: FreeModelOption[];
  active_mode_label: string;
}

export interface WorkspaceDir {
  name: string;
  path: string;
  is_git_repo: boolean;
  sub_repo_count?: number;
  has_agents_md: boolean;
  has_handbook: boolean;
  registered_project_id?: number | null;
}

export interface WorkspaceState {
  workspace_root: string;
  exists: boolean;
  directories: WorkspaceDir[];
  registered_projects: Project[];
}

export interface TaskItem {
  id: number;
  project_id: number;
  parent_task_id: number | null;
  title: string;
  description: string;
  acceptance_criteria: string;
  task_type: "feature" | "bugfix" | "incident_debug" | "db_sync";
  status: string;
  assigned_role: string;
  priority: number;
  branch_name: string | null;
  worktree_path: string | null;
  vscode_uri: string | null;
  retry_count: number;
  local_tokens: number;
  cloud_tokens: number;
  estimated_cost_usd: number;
  last_checkpoint: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface AgentEvent {
  id: number;
  project_id: number | null;
  task_id: number | null;
  role: string;
  status: string;
  message: string;
  file_path: string | null;
  model_tier: string | null;
  created_at: string;
}

export interface ChatMessage {
  id: number;
  project_id: number;
  sender: "user" | "assistant";
  role: string;
  mode: "chat" | "debug" | "assign_task" | "plan_workflow";
  content: string;
  metadata: Record<string, unknown>;
  created_at: string;
}

export interface WorkflowStage {
  id: string;
  name: string;
  role_title: string;
  description: string;
  depends_on: string[];
  model_tier: "orchestrator" | "high" | "medium" | "fast";
  tools_needed: string[];
  estimated_minutes: number;
  status: "pending" | "running" | "done" | "failed";
  duration_sec: number;
  model_used: string;
  engine_used: string;
  tokens_used: number;
  output_preview: string;
}

export interface WorkflowItem {
  id: number;
  project_id: number;
  task_id: number | null;
  chat_message_id: number | null;
  title: string;
  goal: string;
  domain: string;
  engine: string;
  status: string;
  stages: WorkflowStage[];
  git_plan: {
    enabled?: boolean;
    target_repo?: string;
    base_branch?: string;
    feature_branch?: string;
    test_branch?: string;
    prod_branch?: string;
    branch_warning?: string;
    deployed_to_test?: { test_branch: string; source_branch: string; pushed: boolean };
    pr?: { number?: number; url?: string; title?: string };
  };
  github_card: {
    recommended?: boolean;
    issue_title?: string;
    labels?: string[];
    checklist?: string[];
    issue_number?: number | null;
    issue_url?: string | null;
    time_logged_sec?: number;
  };
  skills_plan: string[];
  options: Record<string, unknown>;
  session_id: string | null;
  total_duration_sec: number;
  total_tokens: number;
  summary: string;
  created_at: string;
  updated_at: string;
}

export interface RewindResult {
  project_id: number;
  anchor_message_id: number;
  restored_message: string;
  restored_mode: "chat" | "debug" | "assign_task" | "plan_workflow";
  deleted_messages: number;
  rolled_back_tasks: number[];
  rolled_back_workflows: number[];
  restored_files: string[];
  deleted_files: string[];
  repos_affected: string[];
  message: string;
}

export interface LocalToolInfo {
  name: string;
  category: string;
  description: string;
  installed: boolean;
  path: string | null;
}

export interface ExtensionsOverview {
  local_tools: LocalToolInfo[];
  cli_extensions: {
    agy: { installed: boolean; path: string | null; mcp_raw: string; plugins_raw: string };
    claude: { installed: boolean; path: string | null; mcp_raw: string; plugins_raw: string };
  };
}

export interface RouterSettings {
  enable_claude_code_pro: boolean;
  enable_google_one_pro: boolean;
  prefer_free_tier: boolean;
  max_daily_cloud_cost_usd: number;
  max_task_cloud_tokens: number;
  compress_logs_with_tier1: boolean;
  workspace_root: string;
}

export interface ProviderItem {
  id: string;
  display_name: string;
  tier: string;
  model: string;
  is_paid: boolean;
  is_private: boolean;
  configured: boolean;
  enabled: boolean;
}

export interface ProviderStatusResponse {
  runtime_settings: RouterSettings;
  daily_usage: {
    day_utc: string;
    calls: number;
    total_tokens: number;
    total_cost_usd: number;
  };
  providers: ProviderItem[];
  role_chains: Record<string, string[]>;
}

export interface SkillSummary {
  name: string;
  filename: string;
  path: string;
  size_bytes: number;
  preview: string;
}

export interface GitRepoInfo {
  name: string;
  path: string;
  branch: string;
  dirty_files: number;
  remote_url: string;
  github_repo: string;
}

export interface GitHubIssueItem {
  number: number;
  title: string;
  state: string;
  url: string;
  labels?: Array<{ name: string }>;
  createdAt?: string;
}

export interface GitHubPRItem {
  number: number;
  title: string;
  state: string;
  headRefName: string;
  baseRefName: string;
  url: string;
  isDraft?: boolean;
  mergeable?: string;
  author?: { login?: string };
}

export interface PRReviewResult {
  pr_number: number;
  repo: string;
  review: {
    verdict: string;
    summary: string;
    critical_issues?: string[];
    improvements?: string[];
  };
  review_markdown: string;
  provider: string;
}
