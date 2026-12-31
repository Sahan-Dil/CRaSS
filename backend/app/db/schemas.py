from enum import Enum
from typing import Any, Literal, Optional
from pydantic import BaseModel, Field


class TaskStatus(str, Enum):
    BACKLOG = "backlog"
    PLANNING = "planning"
    IN_PROGRESS = "in_progress"
    GATE_CHECK = "gate_check"
    QA_VERIFY = "qa_verify"
    TL_REVIEW = "tl_review"
    HUMAN_REVIEW = "human_review"
    CHANGES_REQUESTED = "changes_requested"
    DOCUMENTING = "documenting"
    DONE = "done"
    BLOCKED = "blocked"


class TaskType(str, Enum):
    FEATURE = "feature"
    BUGFIX = "bugfix"
    INCIDENT_DEBUG = "incident_debug"
    DB_SYNC = "db_sync"


class AgentRole(str, Enum):
    TECH_LEAD = "tech_lead"
    SSE = "sse"
    SE = "se"
    QA = "qa"
    DEBUGGER = "debugger"
    DOCUMENTER = "documenter"
    HUMAN = "human"


class ProjectCreate(BaseModel):
    name: Optional[str] = Field(default=None, description="Friendly project name; defaults to folder name.")
    path: str = Field(..., description="Absolute path to the project directory.")
    scaffold_docs: bool = Field(
        default=False,
        description="If true, creates AGENTS.md and docs/PROJECT_HANDBOOK.md when missing.",
    )


class ProjectOut(BaseModel):
    id: int
    name: str
    path: str
    primary_stack: str
    detected_tools: list[str]
    package_manager: str
    gates: list[dict[str, Any]]
    default_branch: str
    handbook_path: str
    agents_md_path: str
    is_default: bool = False
    kind: str = "project"
    is_managed_workspace: bool = False
    description: str = ""
    context_notes: str = ""
    vscode_uri: str
    created_at: str
    updated_at: str


class TaskCreate(BaseModel):
    project_id: int
    parent_task_id: Optional[int] = None
    title: str = Field(..., min_length=3, max_length=200)
    description: str = ""
    acceptance_criteria: str = ""
    task_type: TaskType = TaskType.FEATURE
    priority: int = Field(default=2, ge=1, le=5)
    assigned_role: AgentRole = AgentRole.SSE
    create_worktree: bool = False


class TaskUpdate(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    acceptance_criteria: Optional[str] = None
    task_type: Optional[TaskType] = None
    status: Optional[TaskStatus] = None
    assigned_role: Optional[AgentRole] = None
    priority: Optional[int] = Field(default=None, ge=1, le=5)
    last_checkpoint: Optional[dict[str, Any]] = None


class TaskOut(BaseModel):
    id: int
    project_id: int
    parent_task_id: Optional[int]
    title: str
    description: str
    acceptance_criteria: str
    task_type: TaskType
    status: TaskStatus
    assigned_role: AgentRole
    priority: int
    branch_name: Optional[str]
    worktree_path: Optional[str]
    vscode_uri: Optional[str]
    retry_count: int
    local_tokens: int
    cloud_tokens: int
    estimated_cost_usd: float
    last_checkpoint: dict[str, Any]
    created_at: str
    updated_at: str


class LeadFeedbackCreate(BaseModel):
    task_id: Optional[int] = None
    content: str = Field(..., min_length=2)
    auto_rework: bool = False


class AgentEventOut(BaseModel):
    id: int
    project_id: Optional[int]
    task_id: Optional[int]
    role: str
    status: str
    message: str
    file_path: Optional[str]
    model_tier: Optional[str]
    created_at: str


# ---- Phase 2: Router, Guardrails & Live Debugging Schemas ----


class RouterSettingsUpdate(BaseModel):
    enable_claude_code_pro: Optional[bool] = None
    enable_google_one_pro: Optional[bool] = None
    prefer_free_tier: Optional[bool] = None
    max_daily_cloud_cost_usd: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    max_task_cloud_tokens: Optional[int] = Field(default=None, ge=1000, le=5_000_000)
    compress_logs_with_tier1: Optional[bool] = None
    workspace_root: Optional[str] = None


class RouterCompleteRequest(BaseModel):
    role: AgentRole = AgentRole.SE
    prompt: str = Field(..., min_length=1)
    system_prompt: str = "You are a concise, accurate software engineering specialist."
    task_id: Optional[int] = None
    project_id: Optional[int] = None
    temperature: float = Field(default=0.1, ge=0.0, le=1.0)
    max_tokens: int = Field(default=2048, ge=64, le=16384)
    require_private: bool = False


class LogCompressRequest(BaseModel):
    raw_log: str = Field(..., min_length=1)
    use_llm: bool = True
    project_id: Optional[int] = None
    task_id: Optional[int] = None


class DebugTriageRequest(BaseModel):
    project_id: Optional[int] = None
    project_path: Optional[str] = None
    symptom: str = Field(..., min_length=3, description="What broke in live / dev / DB sync?")
    raw_logs: str = ""
    environment: str = Field(default="production", description="local | staging | production")
    issue_kind: Literal["auto", "live_error", "db_sync", "pipeline"] = "auto"
    use_llm_diagnosis: bool = True
    create_task: bool = False
    require_private: bool = False


# ---- Phase 3: Workspace, Skills, Chat, Pipeline & Explicit Commit Schemas ----


class WorkspaceSelectRequest(BaseModel):
    workspace_root: str = Field(..., min_length=2)


class WorkspaceProjectCreateRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=80)
    description: str = Field(
        default="",
        description="Short scope of this project (e.g. Recordroom, YouTube Promo Video, Image Gen).",
    )
    path: Optional[str] = Field(
        default=None,
        description="Optional root folder path. Leave blank with auto_create_folder=true for auto-managed storage.",
    )
    auto_create_folder: bool = Field(
        default=False,
        description="If true and path is blank, creates a clean isolated folder under CRaSS/workspaces/<slug>.",
    )
    scaffold_docs: bool = Field(
        default=False,
        description="Optional: scaffold AGENTS.md & docs/PROJECT_HANDBOOK.md (never creates a Git repo).",
    )


class QuickChatCreateRequest(BaseModel):
    title: Optional[str] = Field(default=None, max_length=80)
    description: str = ""


class ProjectRenameRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)


class SkillAppendRequest(BaseModel):
    title: str = Field(..., min_length=2, max_length=120)
    lesson: str = Field(..., min_length=4, max_length=1000)
    project_name: str = "general"
    stack: str = "generic"
    skill_file: str = "learned-patterns"


class ProjectChatRequest(BaseModel):
    message: str = Field(..., min_length=1)
    mode: Literal["chat", "debug", "assign_task", "plan_workflow"] = "chat"
    raw_logs: str = ""
    require_private: bool = False
    attachments: list[dict[str, Any]] = Field(default_factory=list)
    model_override: Optional[str] = None


class WorkflowPlanRequest(BaseModel):
    goal: str = Field(..., min_length=2)
    require_private: bool = False
    preferred_engine: Literal["auto", "agy", "claude", "free"] = "auto"


class WorkflowExecuteRequest(BaseModel):
    create_branch: bool = True
    feature_branch: Optional[str] = None
    target_repo: Optional[str] = None
    create_github_card: bool = False
    track_time: bool = True
    auto_update_skills: bool = True
    deploy_to_test_branch: bool = False
    test_branch: str = "test"
    open_pr_to_prod: bool = False
    prod_branch: str = "main"
    preferred_engine: Literal["auto", "agy", "claude", "free"] = "auto"
    require_private: bool = False
    resume_failed: bool = False
    stages_override: Optional[list[dict[str, Any]]] = None


class WorkflowDeployTestRequest(BaseModel):
    test_branch: str = "test"
    push: bool = False


class WorkflowOpenPRRequest(BaseModel):
    base_branch: str = "main"
    title: Optional[str] = None
    body: Optional[str] = None
    draft: bool = False
    push_branch_first: bool = True


class MCPServerAddRequest(BaseModel):
    target_cli: Literal["agy", "claude"] = "agy"
    name: str = Field(..., min_length=1, max_length=80)
    command_or_url: str = Field(..., min_length=1)
    args: list[str] = Field(default_factory=list)
    transport: Literal["stdio", "http", "sse"] = "stdio"


class ProjectSkillGenerateRequest(BaseModel):
    topic: str = ""
    require_private: bool = False


class TaskRunRequest(BaseModel):
    require_private: bool = False
    run_gates: bool = True


class TaskApproveRequest(BaseModel):
    short_summary: Optional[str] = None
    dependencies: list[str] = Field(default_factory=list)
    migrations: list[dict[str, str]] = Field(default_factory=list)
    permissions: list[dict[str, str]] = Field(default_factory=list)
    learned_lesson: Optional[str] = None


class TaskCommitRequest(BaseModel):
    message: str = Field(..., min_length=3, max_length=200)


# ---- Phase 7: GitHub Issues/Cards, PR Create, AI PR Review & Explicit Merge ----


class GitHubIssueCreateRequest(BaseModel):
    repo: str = ""
    title: str = Field(..., min_length=3, max_length=200)
    body: str = ""
    labels: list[str] = Field(default_factory=list)
    project_board: str = ""


class GitHubPRCreateRequest(BaseModel):
    repo: str = ""
    title: str = Field(..., min_length=3, max_length=200)
    body: str = ""
    base_branch: str = ""
    draft: bool = False
    push_branch_first: bool = True


class GitHubPRReviewRequest(BaseModel):
    repo: str = ""
    post_to_github: bool = False
    require_private: bool = False


class GitHubPRMergeRequest(BaseModel):
    repo: str = ""
    method: Literal["squash", "merge", "rebase"] = "squash"
    delete_branch: bool = False
