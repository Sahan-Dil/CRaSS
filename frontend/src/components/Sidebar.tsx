import { useState } from "react";
import {
  FolderGit2,
  FolderOpen,
  MessageSquarePlus,
  Pencil,
  Plus,
  RefreshCw,
  ScanSearch,
  Search,
  ShieldCheck,
  Sparkles,
  Star,
  Trash2,
  Zap,
} from "lucide-react";
import type { Project, ProviderStatusResponse, RouterSettings, WorkspaceState } from "../types";

interface SidebarProps {
  workspace: WorkspaceState | null;
  selectedProjectId: number | null;
  providerStatus: ProviderStatusResponse | null;
  onSelectProject: (id: number) => void;
  onIndexProject: (projectId: number) => Promise<void>;
  onCreateProject: (
    name: string,
    rootPath: string,
    description: string,
    autoCreateFolder: boolean
  ) => Promise<void>;
  onCreateQuickChat: (title?: string) => Promise<void>;
  onRenameProject: (projectId: number, newName: string) => Promise<void>;
  onDeleteProject: (projectId: number, deleteManagedFiles: boolean) => Promise<void>;
  onToggleSetting: (patch: Partial<RouterSettings>) => Promise<void>;
  onRefresh: () => void;
}

export function Sidebar({
  workspace,
  selectedProjectId,
  providerStatus,
  onSelectProject,
  onIndexProject,
  onCreateProject,
  onCreateQuickChat,
  onRenameProject,
  onDeleteProject,
  onToggleSetting,
  onRefresh,
}: SidebarProps) {
  const [showNewForm, setShowNewForm] = useState(false);
  const [newName, setNewName] = useState("");
  const [newRoot, setNewRoot] = useState("");
  const [newDesc, setNewDesc] = useState("");
  const [busy, setBusy] = useState(false);
  const [creatingChat, setCreatingChat] = useState(false);
  const [indexing, setIndexing] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");

  const allItems = workspace?.registered_projects || [];
  const filteredItems = allItems.filter((p) =>
    p.name.toLowerCase().includes(searchQuery.trim().toLowerCase())
  );
  const projects = filteredItems.filter((p) => p.kind !== "quick_chat");
  const quickChats = filteredItems.filter((p) => p.kind === "quick_chat");
  const activeProject = allItems.find((p) => p.id === selectedProjectId) || null;

  const rt = providerStatus?.runtime_settings;
  const daily = providerStatus?.daily_usage;
  const providers = providerStatus?.providers || [];
  const agyProv = providers.find((p) => p.id === "antigravity_pro");
  const claudeProv = providers.find((p) => p.id === "claude_code_pro");
  const freeReady = providers.filter((p) => p.tier === "free" && p.configured).length;

  const openNewForm = () => {
    setNewRoot("");
    setShowNewForm((s) => !s);
  };

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newName.trim()) return;
    setBusy(true);
    try {
      const hasPath = Boolean(newRoot.trim());
      await onCreateProject(
        newName.trim(),
        newRoot.trim(),
        newDesc.trim(),
        !hasPath // auto-create isolated folder when root path is left blank!
      );
      setNewName("");
      setNewRoot("");
      setNewDesc("");
      setShowNewForm(false);
    } finally {
      setBusy(false);
    }
  };

  const handleQuickChat = async () => {
    setCreatingChat(true);
    try {
      await onCreateQuickChat();
    } finally {
      setCreatingChat(false);
    }
  };

  const handleIndex = async () => {
    if (!selectedProjectId) return;
    setIndexing(true);
    try {
      await onIndexProject(selectedProjectId);
    } finally {
      setIndexing(false);
    }
  };

  const handleRename = async (e: React.MouseEvent, p: Project) => {
    e.stopPropagation();
    const updated = window.prompt("Rename:", p.name);
    if (!updated?.trim() || updated.trim() === p.name) return;
    await onRenameProject(p.id, updated.trim());
  };

  const handleDelete = async (e: React.MouseEvent, p: Project) => {
    e.stopPropagation();
    const label = p.kind === "quick_chat" ? "quick chat" : "project";
    if (p.is_managed_workspace) {
      if (!window.confirm(`Delete ${label} "${p.name}"?`)) {
        return;
      }
      const removeFiles = window.confirm(
        `Also delete its auto-created output files on disk?\n(${p.path})\n\nClick OK to delete outputs, or Cancel to keep the files.`
      );
      await onDeleteProject(p.id, removeFiles);
    } else {
      if (
        !window.confirm(
          `Delete project "${p.name}" from CRaSS?\n(Your external code files at ${p.path} will NOT be touched.)`
        )
      ) {
        return;
      }
      await onDeleteProject(p.id, false);
    }
  };

  return (
    <aside className="flex h-full w-80 shrink-0 flex-col border-r border-slate-800 bg-slate-900/80">
      {/* Brand */}
      <div className="flex items-center justify-between border-b border-slate-800 px-4 py-3">
        <div className="flex items-center gap-2">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-indigo-600 font-bold text-white">
            C
          </div>
          <div>
            <h1 className="text-sm font-semibold text-white">CRaSS Office</h1>
            <p className="text-[11px] text-slate-400">Dynamic AI Orchestrator</p>
          </div>
        </div>
        <button
          onClick={onRefresh}
          title="Refresh"
          className="rounded-md p-1.5 text-slate-400 hover:bg-slate-800 hover:text-white"
        >
          <RefreshCw className="h-4 w-4" />
        </button>
      </div>

      {/* Quick Action Bar: New Quick Chat + New Project */}
      <div className="grid grid-cols-2 gap-1.5 border-b border-slate-800/80 p-3 pb-2.5">
        <button
          type="button"
          disabled={creatingChat}
          onClick={() => void handleQuickChat()}
          className="flex items-center justify-center gap-1.5 rounded-lg border border-emerald-500/40 bg-emerald-600/20 px-2.5 py-1.5 text-xs font-medium text-emerald-200 hover:bg-emerald-600/35 disabled:opacity-50"
          title="Zero-setup chat for image gen, video, brainstorming, or quick scripts"
        >
          <MessageSquarePlus className="h-3.5 w-3.5" />
          {creatingChat ? "Creating..." : "New Chat"}
        </button>
        <button
          type="button"
          onClick={openNewForm}
          className="flex items-center justify-center gap-1.5 rounded-lg bg-indigo-600/90 px-2.5 py-1.5 text-xs font-medium text-white hover:bg-indigo-500"
        >
          <Plus className="h-3.5 w-3.5" /> New Project
        </button>
      </div>

      {/* Projects & Quick Chats List */}
      <div className="flex-1 overflow-y-auto p-3">
        {allItems.length > 3 && (
          <div className="relative mb-2.5">
            <Search className="pointer-events-none absolute left-2 top-2 h-3.5 w-3.5 text-slate-500" />
            <input
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search chats & projects..."
              className="w-full rounded-lg border border-slate-800 bg-slate-950 py-1.5 pl-7 pr-2 text-[11px] text-white placeholder-slate-500 focus:border-indigo-500 focus:outline-none"
            />
          </div>
        )}
        {showNewForm && (
          <form
            onSubmit={handleCreate}
            className="mb-3 space-y-2 rounded-lg border border-indigo-500/40 bg-slate-950 p-2.5"
          >
            <input
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              placeholder="Project name (e.g. Promo Video, Fused App)"
              className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1.5 text-xs text-white focus:border-indigo-500 focus:outline-none"
              required
            />
            <input
              value={newRoot}
              onChange={(e) => setNewRoot(e.target.value)}
              placeholder="Root folder (OPTIONAL - leave blank for auto folder)"
              className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1.5 text-xs text-slate-200 focus:border-indigo-500 focus:outline-none"
            />
            <input
              value={newDesc}
              onChange={(e) => setNewDesc(e.target.value)}
              placeholder="Short scope (optional)"
              className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1.5 text-xs text-slate-200 focus:border-indigo-500 focus:outline-none"
            />
            <p className="text-[10px] text-slate-400">
              Leave root folder blank for image/video/audio/research projects (auto-creates
              isolated output storage). Enter a path for existing codebases. Never runs git init.
            </p>
            <div className="flex justify-end gap-1.5">
              <button
                type="button"
                onClick={() => setShowNewForm(false)}
                className="rounded px-2 py-1 text-xs text-slate-400 hover:text-white"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={busy}
                className="rounded bg-indigo-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
              >
                {busy ? "Creating..." : "Create"}
              </button>
            </div>
          </form>
        )}

        {/* Quick Chats Section */}
        {quickChats.length > 0 && (
          <div className="mb-3">
            <span className="mb-1.5 block text-[10.5px] font-medium uppercase tracking-wider text-emerald-400/90">
              Quick Chats ({quickChats.length})
            </span>
            <div className="space-y-1">
              {quickChats.map((c) => {
                const active = c.id === selectedProjectId;
                return (
                  <div
                    key={c.id}
                    onClick={() => onSelectProject(c.id)}
                    role="button"
                    tabIndex={0}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") onSelectProject(c.id);
                    }}
                    className={`group flex w-full cursor-pointer items-center justify-between rounded-lg px-2.5 py-1.5 text-left transition ${
                      active
                        ? "bg-emerald-600/20 text-white ring-1 ring-emerald-500/50"
                        : "text-slate-300 hover:bg-slate-800/70"
                    }`}
                  >
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-1.5 truncate text-xs font-medium">
                        <MessageSquarePlus className="h-3.5 w-3.5 shrink-0 text-emerald-400" />
                        <span className="truncate">{c.name}</span>
                      </div>
                      <div className="mt-0.5 truncate text-[10px] text-slate-400">
                        Auto scratch storage
                      </div>
                    </div>
                    <div className="ml-1 flex shrink-0 items-center gap-0.5">
                      <button
                        type="button"
                        title={`Rename ${c.name}`}
                        onClick={(e) => void handleRename(e, c)}
                        className="rounded p-1 text-slate-500 transition hover:bg-slate-800 hover:text-indigo-300"
                      >
                        <Pencil className="h-3 w-3" />
                      </button>
                      <button
                        type="button"
                        title={`Delete ${c.name}`}
                        onClick={(e) => void handleDelete(e, c)}
                        className="rounded p-1 text-slate-500 transition hover:bg-rose-500/20 hover:text-rose-300"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        )}

        {/* Projects Section */}
        <span className="mb-1.5 block text-[10.5px] font-medium uppercase tracking-wider text-slate-400">
          Projects ({projects.length})
        </span>
        <div className="space-y-1">
          {projects.map((p: Project) => {
            const active = p.id === selectedProjectId;
            return (
              <div
                key={p.id}
                onClick={() => onSelectProject(p.id)}
                role="button"
                tabIndex={0}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") onSelectProject(p.id);
                }}
                className={`group flex w-full cursor-pointer items-center justify-between rounded-lg px-2.5 py-2 text-left transition ${
                  active
                    ? "bg-indigo-600/20 text-white ring-1 ring-indigo-500/50"
                    : "text-slate-300 hover:bg-slate-800/70"
                }`}
              >
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-1.5 truncate text-xs font-medium">
                    {p.is_default ? (
                      <Star className="h-3.5 w-3.5 shrink-0 text-amber-400" />
                    ) : p.is_managed_workspace ? (
                      <FolderOpen className="h-3.5 w-3.5 shrink-0 text-sky-400" />
                    ) : (
                      <FolderGit2 className="h-3.5 w-3.5 shrink-0 text-indigo-400" />
                    )}
                    <span className="truncate">{p.name}</span>
                  </div>
                  <div className="mt-0.5 truncate text-[10px] text-slate-400">
                    {p.is_default
                      ? "All projects master context"
                      : p.is_managed_workspace
                        ? p.description || "Auto-managed output folder"
                        : p.description || p.path}
                  </div>
                </div>

                {!p.is_default && (
                  <div className="ml-1 flex shrink-0 items-center gap-0.5">
                    <button
                      type="button"
                      title={`Rename ${p.name}`}
                      onClick={(e) => void handleRename(e, p)}
                      className="rounded p-1 text-slate-500 transition hover:bg-slate-800 hover:text-indigo-300"
                    >
                      <Pencil className="h-3 w-3" />
                    </button>
                    <button
                      type="button"
                      title={`Delete ${p.name}`}
                      onClick={(e) => void handleDelete(e, p)}
                      className="rounded p-1 text-slate-500 transition hover:bg-rose-500/20 hover:text-rose-300"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                )}
              </div>
            );
          })}
        </div>

        {/* Active Project Context Refresh Button (only for codebases) */}
        {activeProject && !activeProject.is_managed_workspace && (
          <div className="mt-4 rounded-lg border border-slate-800 bg-slate-950/70 p-2.5">
            <p className="truncate text-[10px] text-slate-400" title={activeProject.path}>
              Root: <span className="text-slate-200">{activeProject.path}</span>
            </p>
            <button
              type="button"
              disabled={indexing}
              onClick={handleIndex}
              className="mt-2 flex w-full items-center justify-center gap-1.5 rounded-md border border-indigo-500/40 bg-indigo-600/20 py-1.5 text-xs font-medium text-indigo-200 hover:bg-indigo-600/35 disabled:opacity-50"
            >
              <ScanSearch className="h-3.5 w-3.5" />
              {indexing ? "Scanning root codebase..." : "Scan & Refresh Root Context"}
            </button>
          </div>
        )}
      </div>

      {/* Subscription Packages & Free Pool Toggles */}
      <div className="border-t border-slate-800 bg-slate-950/70 p-3">
        <div className="mb-2 flex items-center justify-between">
          <span className="flex items-center gap-1 text-[11px] font-medium uppercase tracking-wider text-slate-400">
            <Zap className="h-3.5 w-3.5 text-amber-400" /> Subscription & Free Pool
          </span>
          <span className="text-[10px] text-emerald-400">
            {freeReady} free ready
          </span>
        </div>

        <div className="space-y-1.5 text-xs">
          <ToggleRow
            label="Google One Pro"
            status={agyProv?.configured ? "ready" : "setup"}
            icon={<Sparkles className="h-3.5 w-3.5 text-sky-400" />}
            checked={Boolean(rt?.enable_google_one_pro)}
            onChange={(val) => onToggleSetting({ enable_google_one_pro: val })}
          />
          <ToggleRow
            label="Claude Code Pro"
            status={claudeProv?.configured ? "CLI ready" : "not installed"}
            icon={<Sparkles className="h-3.5 w-3.5 text-orange-400" />}
            checked={Boolean(rt?.enable_claude_code_pro)}
            onChange={(val) => onToggleSetting({ enable_claude_code_pro: val })}
          />
          <ToggleRow
            label="Free Pool ($0)"
            status={`${freeReady} active`}
            icon={<ShieldCheck className="h-3.5 w-3.5 text-emerald-400" />}
            checked={Boolean(rt?.prefer_free_tier)}
            onChange={(val) => onToggleSetting({ prefer_free_tier: val })}
          />
        </div>

        <div className="mt-2.5 flex items-center justify-between rounded-md bg-slate-900 px-2.5 py-1.5 text-[11px]">
          <span className="text-slate-400">API Spend Today</span>
          <span className="font-mono font-medium text-emerald-400">
            ${(daily?.total_cost_usd || 0).toFixed(4)}
          </span>
        </div>
      </div>
    </aside>
  );
}

function ToggleRow({
  label,
  status,
  icon,
  checked,
  onChange,
}: {
  label: string;
  status: string;
  icon: React.ReactNode;
  checked: boolean;
  onChange: (val: boolean) => void;
}) {
  return (
    <button
      type="button"
      onClick={() => onChange(!checked)}
      className="flex w-full items-center justify-between rounded-md px-2 py-1 hover:bg-slate-900"
    >
      <span className="flex items-center gap-1.5 text-slate-300">
        {icon}
        <span>{label}</span>
        <span className="text-[10px] text-slate-500">({status})</span>
      </span>
      <span
        className={`inline-flex h-4 w-8 shrink-0 items-center rounded-full p-0.5 transition ${
          checked ? "bg-indigo-600" : "bg-slate-700"
        }`}
      >
        <span
          className={`h-3 w-3 rounded-full bg-white transition ${
            checked ? "translate-x-4" : "translate-x-0"
          }`}
        />
      </span>
    </button>
  );
}
