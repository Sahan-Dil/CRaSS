import { useEffect, useState } from "react";
import {
  Database,
  FolderGit2,
  FolderOpen,
  Layers,
  Plus,
  RefreshCw,
  ScanSearch,
  ShieldCheck,
  Sparkles,
  Star,
  Zap,
} from "lucide-react";
import type { Project, ProviderStatusResponse, RouterSettings, WorkspaceState } from "../types";

interface SidebarProps {
  workspace: WorkspaceState | null;
  selectedProjectId: number | null;
  providerStatus: ProviderStatusResponse | null;
  onSelectProject: (id: number) => void;
  onChangeWorkspace: (rootPath: string) => Promise<void>;
  onIndexWorkspace: () => Promise<void>;
  onCreateProject: (name: string, description: string) => Promise<void>;
  onToggleSetting: (patch: Partial<RouterSettings>) => Promise<void>;
  onRefresh: () => void;
}

export function Sidebar({
  workspace,
  selectedProjectId,
  providerStatus,
  onSelectProject,
  onChangeWorkspace,
  onIndexWorkspace,
  onCreateProject,
  onToggleSetting,
  onRefresh,
}: SidebarProps) {
  const [wsInput, setWsInput] = useState(workspace?.workspace_root || "D:/Projects");
  const [dbUrlInput, setDbUrlInput] = useState("");
  const [showNewForm, setShowNewForm] = useState(false);
  const [showRepos, setShowRepos] = useState(false);
  const [newName, setNewName] = useState("");
  const [newDesc, setNewDesc] = useState("");
  const [busy, setBusy] = useState(false);
  const [indexing, setIndexing] = useState(false);

  useEffect(() => {
    if (workspace?.workspace_root) {
      setWsInput(workspace.workspace_root);
    }
  }, [workspace?.workspace_root]);

  useEffect(() => {
    if (providerStatus?.runtime_settings?.readonly_db_url !== undefined) {
      setDbUrlInput(providerStatus.runtime_settings.readonly_db_url || "");
    }
  }, [providerStatus?.runtime_settings?.readonly_db_url]);

  const rt = providerStatus?.runtime_settings;
  const daily = providerStatus?.daily_usage;
  const providers = providerStatus?.providers || [];
  const agyProv = providers.find((p) => p.id === "antigravity_pro");
  const claudeProv = providers.find((p) => p.id === "claude_code_pro");
  const freeReady = providers.filter((p) => p.tier === "free" && p.configured).length;
  const workspaceRepos = workspace?.directories || [];

  const handleWsSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!wsInput.trim()) return;
    setBusy(true);
    try {
      await onChangeWorkspace(wsInput.trim());
    } finally {
      setBusy(false);
    }
  };

  const handleIndex = async () => {
    setIndexing(true);
    try {
      await onIndexWorkspace();
    } finally {
      setIndexing(false);
    }
  };

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newName.trim()) return;
    setBusy(true);
    try {
      await onCreateProject(newName.trim(), newDesc.trim());
      setNewName("");
      setNewDesc("");
      setShowNewForm(false);
    } finally {
      setBusy(false);
    }
  };

  const handleSaveDbUrl = async (e: React.FormEvent) => {
    e.preventDefault();
    await onToggleSetting({ readonly_db_url: dbUrlInput.trim() });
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
            <p className="text-[11px] text-slate-400">Unified Workspace & Debugger</p>
          </div>
        </div>
        <button
          onClick={onRefresh}
          title="Refresh workspace"
          className="rounded-md p-1.5 text-slate-400 hover:bg-slate-800 hover:text-white"
        >
          <RefreshCw className="h-4 w-4" />
        </button>
      </div>

      {/* Unified Workspace Root + Scan & Learn Button */}
      <div className="border-b border-slate-800 p-3">
        <label className="mb-1.5 flex items-center gap-1.5 text-[11px] font-medium uppercase tracking-wider text-slate-400">
          <FolderOpen className="h-3.5 w-3.5" /> Workspace Root (All Repos)
        </label>
        <form onSubmit={handleWsSubmit} className="flex gap-1.5">
          <input
            value={wsInput}
            onChange={(e) => setWsInput(e.target.value)}
            placeholder="D:/Projects/MyWorkspace"
            className="w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200 focus:border-indigo-500 focus:outline-none"
          />
          <button
            type="submit"
            disabled={busy}
            className="rounded-md bg-slate-800 px-2.5 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
          >
            Set
          </button>
        </form>

        <button
          type="button"
          disabled={indexing}
          onClick={handleIndex}
          className="mt-2 flex w-full items-center justify-center gap-1.5 rounded-md border border-indigo-500/40 bg-indigo-600/20 py-1.5 text-xs font-medium text-indigo-200 hover:bg-indigo-600/35 disabled:opacity-50"
        >
          <ScanSearch className="h-3.5 w-3.5" />
          {indexing ? "Scanning repos & collecting skills..." : "Scan & Learn Codebase"}
        </button>

        {/* Compact view of repos inside this ONE unified workspace */}
        <button
          type="button"
          onClick={() => setShowRepos((s) => !s)}
          className="mt-2 flex w-full items-center justify-between text-[11px] text-slate-400 hover:text-slate-200"
        >
          <span className="flex items-center gap-1">
            <Layers className="h-3 w-3 text-sky-400" />
            Codebase folders in root ({workspaceRepos.length})
          </span>
          <span>{showRepos ? "Hide" : "Show"}</span>
        </button>

        {showRepos && (
          <div className="mt-1.5 max-h-32 space-y-0.5 overflow-y-auto rounded-md border border-slate-800 bg-slate-950 p-2 text-[11px] text-slate-400">
            {workspaceRepos.map((r) => (
              <div key={r.path} className="flex items-center justify-between truncate">
                <span className="truncate text-slate-300">{r.name}</span>
                <span className="ml-2 text-[10px] text-slate-500">
                  {r.is_git_repo ? "git" : "dir"}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Logical Projects (Default + Recordroom, Membership, etc. - all on same workspace) */}
      <div className="flex-1 overflow-y-auto p-3">
        <div className="mb-2 flex items-center justify-between">
          <span className="text-[11px] font-medium uppercase tracking-wider text-slate-400">
            Projects ({workspace?.registered_projects.length || 0})
          </span>
          <button
            onClick={() => setShowNewForm((s) => !s)}
            className="flex items-center gap-1 rounded-md bg-indigo-600/90 px-2 py-1 text-[11px] font-medium text-white hover:bg-indigo-500"
          >
            <Plus className="h-3 w-3" /> New Project
          </button>
        </div>

        {showNewForm && (
          <form
            onSubmit={handleCreate}
            className="mb-3 space-y-2 rounded-lg border border-indigo-500/40 bg-slate-950 p-2.5"
          >
            <input
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              placeholder="Project name (e.g. Recordroom, Membership)"
              className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1.5 text-xs text-white focus:border-indigo-500 focus:outline-none"
              required
            />
            <input
              value={newDesc}
              onChange={(e) => setNewDesc(e.target.value)}
              placeholder="Short scope (optional)"
              className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1.5 text-xs text-slate-200 focus:border-indigo-500 focus:outline-none"
            />
            <p className="text-[10px] text-slate-400">
              Shares the same workspace codebase (backend/frontend/mobile). No repo created.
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
                Create
              </button>
            </div>
          </form>
        )}

        <div className="space-y-1">
          {(workspace?.registered_projects || []).map((p: Project) => {
            const active = p.id === selectedProjectId;
            return (
              <button
                key={p.id}
                onClick={() => onSelectProject(p.id)}
                className={`flex w-full items-center justify-between rounded-lg px-2.5 py-2 text-left transition ${
                  active
                    ? "bg-indigo-600/20 text-white ring-1 ring-indigo-500/50"
                    : "text-slate-300 hover:bg-slate-800/70"
                }`}
              >
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-1.5 truncate text-xs font-medium">
                    {p.is_default ? (
                      <Star className="h-3.5 w-3.5 shrink-0 text-amber-400" />
                    ) : (
                      <FolderGit2 className="h-3.5 w-3.5 shrink-0 text-indigo-400" />
                    )}
                    <span className="truncate">{p.name}</span>
                  </div>
                  <div className="mt-0.5 truncate text-[10px] text-slate-400">
                    {p.is_default
                      ? "Master context of ALL projects & live issues"
                      : p.description || "Shared workspace module"}
                  </div>
                </div>
              </button>
            );
          })}
        </div>

        {/* Optional Read-Only DB Connection for Real SQL Inspection */}
        <div className="mt-4 rounded-lg border border-slate-800 bg-slate-950/70 p-2.5">
          <label className="mb-1 flex items-center gap-1.5 text-[10px] font-medium uppercase tracking-wider text-slate-400">
            <Database className="h-3 w-3 text-emerald-400" /> Read-Only DB URL (Optional)
          </label>
          <form onSubmit={handleSaveDbUrl} className="flex gap-1">
            <input
              type="password"
              value={dbUrlInput}
              onChange={(e) => setDbUrlInput(e.target.value)}
              placeholder="mysql://user:pass@localhost:3306/db"
              className="w-full rounded border border-slate-800 bg-slate-900 px-2 py-1 text-[11px] text-slate-200 placeholder-slate-500 focus:border-emerald-500 focus:outline-none"
            />
            <button
              type="submit"
              className="rounded bg-emerald-700/80 px-2 py-1 text-[10px] font-medium text-white hover:bg-emerald-600"
            >
              Save
            </button>
          </form>
          <p className="mt-1 text-[10px] text-slate-500">
            Strictly SELECT/SHOW only. Lets chat inspect real DB rows.
          </p>
        </div>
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
