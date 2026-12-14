import { useState } from "react";
import {
  FolderGit2,
  Plus,
  RefreshCw,
  ScanSearch,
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
  onCreateProject: (name: string, rootPath: string, description: string) => Promise<void>;
  onDeleteProject: (projectId: number) => Promise<void>;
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
  onDeleteProject,
  onToggleSetting,
  onRefresh,
}: SidebarProps) {
  const [showNewForm, setShowNewForm] = useState(false);
  const [newName, setNewName] = useState("");
  const [newRoot, setNewRoot] = useState("");
  const [newDesc, setNewDesc] = useState("");
  const [busy, setBusy] = useState(false);
  const [indexing, setIndexing] = useState(false);

  const projects = workspace?.registered_projects || [];
  const activeProject = projects.find((p) => p.id === selectedProjectId) || null;
  const rt = providerStatus?.runtime_settings;
  const daily = providerStatus?.daily_usage;
  const providers = providerStatus?.providers || [];
  const agyProv = providers.find((p) => p.id === "antigravity_pro");
  const claudeProv = providers.find((p) => p.id === "claude_code_pro");
  const freeReady = providers.filter((p) => p.tier === "free" && p.configured).length;

  const openNewForm = () => {
    setNewRoot(activeProject?.path || workspace?.workspace_root || "D:/Projects");
    setShowNewForm((s) => !s);
  };

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newName.trim() || !newRoot.trim()) return;
    setBusy(true);
    try {
      await onCreateProject(newName.trim(), newRoot.trim(), newDesc.trim());
      setNewName("");
      setNewDesc("");
      setShowNewForm(false);
    } finally {
      setBusy(false);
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

  const handleDelete = async (e: React.MouseEvent, p: Project) => {
    e.stopPropagation();
    if (!window.confirm(`Delete project "${p.name}" from CRaSS? (Your local files on disk will NOT be touched.)`)) {
      return;
    }
    await onDeleteProject(p.id);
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
            <p className="text-[11px] text-slate-400">Multi-Repo Dev & Live Debug</p>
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

      {/* Projects List + Per-Project Root Creation & Deletion */}
      <div className="flex-1 overflow-y-auto p-3">
        <div className="mb-2 flex items-center justify-between">
          <span className="text-[11px] font-medium uppercase tracking-wider text-slate-400">
            Projects ({projects.length})
          </span>
          <button
            type="button"
            onClick={openNewForm}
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
              value={newRoot}
              onChange={(e) => setNewRoot(e.target.value)}
              placeholder="Root folder path (e.g. D:/Projects/MyApp)"
              className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1.5 text-xs text-slate-200 focus:border-indigo-500 focus:outline-none"
              required
            />
            <input
              value={newDesc}
              onChange={(e) => setNewDesc(e.target.value)}
              placeholder="Short scope (optional)"
              className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1.5 text-xs text-slate-200 focus:border-indigo-500 focus:outline-none"
            />
            <p className="text-[10px] text-slate-400">
              Auto-scans and caches context for this root (all repos inside). Never runs git init.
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
                {busy ? "Scanning..." : "Create"}
              </button>
            </div>
          </form>
        )}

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
                    ) : (
                      <FolderGit2 className="h-3.5 w-3.5 shrink-0 text-indigo-400" />
                    )}
                    <span className="truncate">{p.name}</span>
                  </div>
                  <div className="mt-0.5 truncate text-[10px] text-slate-400">
                    {p.is_default
                      ? "All projects master context"
                      : p.description || p.path}
                  </div>
                </div>

                {!p.is_default && (
                  <button
                    type="button"
                    title={`Delete ${p.name}`}
                    onClick={(e) => void handleDelete(e, p)}
                    className="ml-1.5 shrink-0 rounded p-1 text-slate-500 opacity-0 transition hover:bg-rose-500/20 hover:text-rose-300 group-hover:opacity-100"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                )}
              </div>
            );
          })}
        </div>

        {/* Active Project Context Refresh Button */}
        {activeProject && (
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
