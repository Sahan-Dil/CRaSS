import { useEffect, useState } from "react";
import {
  Check,
  FolderGit2,
  FolderOpen,
  Plus,
  RefreshCw,
  Search,
  ShieldCheck,
  Sparkles,
  Zap,
} from "lucide-react";
import type { Project, ProviderStatusResponse, RouterSettings, WorkspaceState } from "../types";

interface SidebarProps {
  workspace: WorkspaceState | null;
  selectedProjectId: number | null;
  providerStatus: ProviderStatusResponse | null;
  onSelectProject: (id: number) => void;
  onChangeWorkspace: (rootPath: string) => Promise<void>;
  onCreateProject: (name: string, rootPath?: string) => Promise<void>;
  onAttachFolder: (folderPath: string) => Promise<void>;
  onToggleSetting: (patch: Partial<RouterSettings>) => Promise<void>;
  onRefresh: () => void;
}

export function Sidebar({
  workspace,
  selectedProjectId,
  providerStatus,
  onSelectProject,
  onChangeWorkspace,
  onCreateProject,
  onAttachFolder,
  onToggleSetting,
  onRefresh,
}: SidebarProps) {
  const [wsInput, setWsInput] = useState(workspace?.workspace_root || "D:/Projects");
  const [showNewForm, setShowNewForm] = useState(false);
  const [newName, setNewName] = useState("");
  const [newPath, setNewPath] = useState("");
  const [dirSearch, setDirSearch] = useState("");
  const [busy, setBusy] = useState(false);

  // Always keep workspace input synced with backend workspace_root
  useEffect(() => {
    if (workspace?.workspace_root) {
      setWsInput(workspace.workspace_root);
    }
  }, [workspace?.workspace_root]);

  const rt = providerStatus?.runtime_settings;
  const daily = providerStatus?.daily_usage;
  const providers = providerStatus?.providers || [];
  const agyProv = providers.find((p) => p.id === "antigravity_pro");
  const claudeProv = providers.find((p) => p.id === "claude_code_pro");
  const freeReady = providers.filter((p) => p.tier === "free" && p.configured).length;

  const allDirs = workspace?.directories || [];
  const filteredDirs = allDirs.filter((d) =>
    d.name.toLowerCase().includes(dirSearch.trim().toLowerCase())
  );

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

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newName.trim()) return;
    setBusy(true);
    try {
      await onCreateProject(newName.trim(), newPath.trim() || undefined);
      setNewName("");
      setNewPath("");
      setShowNewForm(false);
    } finally {
      setBusy(false);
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
            <p className="text-[11px] text-slate-400">Multi-Repo Dev & Debug Hub</p>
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

      {/* Workspace Root Selector */}
      <div className="border-b border-slate-800 p-3">
        <label className="mb-1.5 flex items-center gap-1.5 text-[11px] font-medium uppercase tracking-wider text-slate-400">
          <FolderOpen className="h-3.5 w-3.5" /> Workspace Root
        </label>
        <form onSubmit={handleWsSubmit} className="flex gap-1.5">
          <input
            value={wsInput}
            onChange={(e) => setWsInput(e.target.value)}
            placeholder="D:/Projects"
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
        {workspace && !workspace.exists && (
          <p className="mt-1 text-[10px] text-amber-400">
            Folder does not exist yet. Click Set to create or pick an existing path.
          </p>
        )}
      </div>

      {/* Projects + Workspace Folders */}
      <div className="flex-1 overflow-y-auto p-3">
        <div className="mb-2 flex items-center justify-between">
          <span className="text-[11px] font-medium uppercase tracking-wider text-slate-400">
            Active Projects ({workspace?.registered_projects.length || 0})
          </span>
          <button
            onClick={() => setShowNewForm((s) => !s)}
            className="flex items-center gap-1 rounded-md bg-indigo-600/90 px-2 py-1 text-[11px] font-medium text-white hover:bg-indigo-500"
          >
            <Plus className="h-3 w-3" /> Add Project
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
              placeholder="Project name (e.g. Flexiride Workspace)"
              className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1.5 text-xs text-white focus:border-indigo-500 focus:outline-none"
              required
            />
            <input
              value={newPath}
              onChange={(e) => setNewPath(e.target.value)}
              placeholder={`Optional root path (default: ${workspace?.workspace_root || "D:/Projects"}/${newName || "name"})`}
              className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1.5 text-xs text-slate-200 focus:border-indigo-500 focus:outline-none"
            />
            <p className="text-[10px] text-slate-400">
              No language selection or git init. Points CRaSS to the folder and auto-detects all repos inside.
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
                Create Project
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
                    <FolderGit2 className="h-3.5 w-3.5 shrink-0 text-indigo-400" />
                    <span className="truncate">{p.name}</span>
                  </div>
                  <div className="mt-0.5 truncate text-[10px] text-slate-400">
                    {p.detected_tools.slice(0, 3).join(", ") || p.primary_stack}
                  </div>
                </div>
              </button>
            );
          })}

          {(workspace?.registered_projects.length || 0) === 0 && (
            <p className="rounded-lg border border-dashed border-slate-800 p-2.5 text-center text-xs text-slate-500">
              Pick any folder below or click Add Project.
            </p>
          )}
        </div>

        {/* ALL discovered folders inside Workspace Root */}
        <div className="mt-4">
          <div className="mb-1.5 flex items-center justify-between">
            <span className="text-[11px] font-medium uppercase tracking-wider text-slate-400">
              Workspace Folders ({allDirs.length})
            </span>
          </div>

          {allDirs.length > 5 && (
            <div className="relative mb-2">
              <Search className="pointer-events-none absolute left-2 top-2 h-3.5 w-3.5 text-slate-500" />
              <input
                value={dirSearch}
                onChange={(e) => setDirSearch(e.target.value)}
                placeholder="Filter folders..."
                className="w-full rounded-md border border-slate-800 bg-slate-950 py-1.5 pl-7 pr-2 text-xs text-slate-200 placeholder-slate-500 focus:border-indigo-500 focus:outline-none"
              />
            </div>
          )}

          <div className="max-h-56 space-y-1 overflow-y-auto pr-0.5">
            {filteredDirs.map((d) => {
              const isAdded = Boolean(d.registered_project_id);
              return (
                <div
                  key={d.path}
                  className="flex items-center justify-between rounded-md border border-slate-800/80 bg-slate-950/60 px-2 py-1.5 text-xs"
                >
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-slate-200">{d.name}</div>
                    <div className="text-[10px] text-slate-500">
                      {d.sub_repo_count && d.sub_repo_count > 0
                        ? `${d.sub_repo_count} sub-repos`
                        : d.is_git_repo
                          ? "git repo"
                          : "folder"}
                    </div>
                  </div>
                  {isAdded ? (
                    <button
                      onClick={() =>
                        d.registered_project_id &&
                        onSelectProject(d.registered_project_id)
                      }
                      className="ml-2 flex shrink-0 items-center gap-0.5 rounded bg-emerald-500/15 px-2 py-0.5 text-[10px] text-emerald-300 hover:bg-emerald-500/25"
                    >
                      <Check className="h-3 w-3" /> Open
                    </button>
                  ) : (
                    <button
                      onClick={() => onAttachFolder(d.path)}
                      className="ml-2 shrink-0 rounded bg-slate-800 px-2 py-0.5 text-[10px] text-indigo-300 hover:bg-indigo-600 hover:text-white"
                    >
                      + Add
                    </button>
                  )}
                </div>
              );
            })}
            {filteredDirs.length === 0 && (
              <p className="text-[11px] text-slate-500">No matching folders in root.</p>
            )}
          </div>
        </div>
      </div>

      {/* Subscription Packages & Free Pool Toggles (No Paid API Keys Needed) */}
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
