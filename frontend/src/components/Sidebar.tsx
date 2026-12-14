import { useState } from "react";
import {
  FolderGit2,
  FolderOpen,
  Plus,
  RefreshCw,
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
  onCreateProject: (name: string, stack: string) => Promise<void>;
  onAttachFolder: (folderPath: string) => Promise<void>;
  onToggleSetting: (patch: Partial<RouterSettings>) => Promise<void>;
  onRefresh: () => void;
}

const STACKS = [
  { value: "nextjs-react", label: "Next.js / React" },
  { value: "node-nest-express", label: "Node / NestJS / Express" },
  { value: "react-native", label: "React Native (Mobile)" },
  { value: "python-ml", label: "Python / FastAPI / ML" },
  { value: "generic", label: "Generic Repo" },
];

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
  const [newStack, setNewStack] = useState("nextjs-react");
  const [busy, setBusy] = useState(false);

  const rt = providerStatus?.runtime_settings;
  const daily = providerStatus?.daily_usage;
  const activeProviders = (providerStatus?.providers || []).filter(
    (p) => p.configured && p.enabled
  ).length;

  const unregisteredDirs = (workspace?.directories || []).filter(
    (d) => !d.registered_project_id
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
      await onCreateProject(newName.trim(), newStack);
      setNewName("");
      setShowNewForm(false);
    } finally {
      setBusy(false);
    }
  };

  return (
    <aside className="flex h-full w-72 shrink-0 flex-col border-r border-slate-800 bg-slate-900/80">
      {/* Brand */}
      <div className="flex items-center justify-between border-b border-slate-800 px-4 py-3">
        <div className="flex items-center gap-2">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-indigo-600 font-bold text-white">
            C
          </div>
          <div>
            <h1 className="text-sm font-semibold text-white">CRaSS Office</h1>
            <p className="text-[11px] text-slate-400">Local AI Dev & Debug Hub</p>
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
      </div>

      {/* Projects List */}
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
              placeholder="Project name (e.g. billing-api)"
              className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1.5 text-xs text-white focus:border-indigo-500 focus:outline-none"
              required
            />
            <select
              value={newStack}
              onChange={(e) => setNewStack(e.target.value)}
              className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1.5 text-xs text-slate-200"
            >
              {STACKS.map((s) => (
                <option key={s.value} value={s.value}>
                  {s.label}
                </option>
              ))}
            </select>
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
                Create Repo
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
                    {p.primary_stack} · {p.default_branch}
                  </div>
                </div>
              </button>
            );
          })}

          {(workspace?.registered_projects.length || 0) === 0 && (
            <p className="rounded-lg border border-dashed border-slate-800 p-3 text-center text-xs text-slate-500">
              Create a project or attach an existing folder below.
            </p>
          )}
        </div>

        {/* Discovered folders in workspace root */}
        {unregisteredDirs.length > 0 && (
          <div className="mt-4">
            <p className="mb-1.5 text-[11px] font-medium uppercase tracking-wider text-slate-500">
              Found in Workspace
            </p>
            <div className="space-y-1">
              {unregisteredDirs.slice(0, 8).map((d) => (
                <div
                  key={d.path}
                  className="flex items-center justify-between rounded-md border border-slate-800/80 bg-slate-950/60 px-2 py-1.5 text-xs"
                >
                  <span className="truncate text-slate-300">{d.name}</span>
                  <button
                    onClick={() => onAttachFolder(d.path)}
                    className="ml-2 shrink-0 rounded bg-slate-800 px-2 py-0.5 text-[10px] text-indigo-300 hover:bg-indigo-600 hover:text-white"
                  >
                    Attach
                  </button>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>

      {/* Pro Subscription & Free-Pool Live Toggles */}
      <div className="border-t border-slate-800 bg-slate-950/70 p-3">
        <div className="mb-2 flex items-center justify-between">
          <span className="flex items-center gap-1 text-[11px] font-medium uppercase tracking-wider text-slate-400">
            <Zap className="h-3.5 w-3.5 text-amber-400" /> Model Routing
          </span>
          <span className="text-[10px] text-emerald-400">
            {activeProviders} ready
          </span>
        </div>

        <div className="space-y-1.5 text-xs">
          <ToggleRow
            label="Claude Code Pro"
            icon={<Sparkles className="h-3.5 w-3.5 text-orange-400" />}
            checked={Boolean(rt?.enable_claude_code_pro)}
            onChange={(val) => onToggleSetting({ enable_claude_code_pro: val })}
          />
          <ToggleRow
            label="Google One Pro"
            icon={<Sparkles className="h-3.5 w-3.5 text-sky-400" />}
            checked={Boolean(rt?.enable_google_one_pro)}
            onChange={(val) => onToggleSetting({ enable_google_one_pro: val })}
          />
          <ToggleRow
            label="Prefer Free APIs"
            icon={<ShieldCheck className="h-3.5 w-3.5 text-emerald-400" />}
            checked={Boolean(rt?.prefer_free_tier)}
            onChange={(val) => onToggleSetting({ prefer_free_tier: val })}
          />
        </div>

        <div className="mt-2.5 flex items-center justify-between rounded-md bg-slate-900 px-2.5 py-1.5 text-[11px]">
          <span className="text-slate-400">Today Spend</span>
          <span className="font-mono font-medium text-emerald-400">
            ${(daily?.total_cost_usd || 0).toFixed(4)} / $
            {(rt?.max_daily_cloud_cost_usd || 2).toFixed(2)}
          </span>
        </div>
      </div>
    </aside>
  );
}

function ToggleRow({
  label,
  icon,
  checked,
  onChange,
}: {
  label: string;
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
        {icon} {label}
      </span>
      <span
        className={`inline-flex h-4 w-8 items-center rounded-full p-0.5 transition ${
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
