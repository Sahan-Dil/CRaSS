import { useState } from "react";
import {
  CheckCircle2,
  Code2,
  FileDiff,
  GitBranch,
  GitCommitHorizontal,
  MessageCircleWarning,
  Play,
  Plus,
  RotateCcw,
} from "lucide-react";
import { api } from "../api";
import type { Project, TaskItem } from "../types";

interface TasksPanelProps {
  project: Project | null;
  tasks: TaskItem[];
  onRefresh: () => Promise<void>;
  onNotify: (msg: string, isError?: boolean) => void;
}

const STATUS_COLORS: Record<string, string> = {
  backlog: "bg-slate-800 text-slate-300",
  planning: "bg-sky-500/20 text-sky-300",
  in_progress: "bg-emerald-500/20 text-emerald-300",
  gate_check: "bg-amber-500/20 text-amber-300",
  qa_verify: "bg-pink-500/20 text-pink-300",
  tl_review: "bg-indigo-500/20 text-indigo-300",
  human_review: "bg-yellow-500/20 text-yellow-200 ring-1 ring-yellow-500/40",
  changes_requested: "bg-orange-500/20 text-orange-300",
  done: "bg-emerald-600/25 text-emerald-200",
  blocked: "bg-rose-500/20 text-rose-300",
};

export function TasksPanel({ project, tasks, onRefresh, onNotify }: TasksPanelProps) {
  const [showAdd, setShowAdd] = useState(false);
  const [title, setTitle] = useState("");
  const [desc, setDesc] = useState("");
  const [taskType, setTaskType] = useState("feature");
  const [busyTaskId, setBusyTaskId] = useState<number | null>(null);
  const [expandedDiffId, setExpandedDiffId] = useState<number | null>(null);
  const [diffText, setDiffText] = useState("");
  const [feedbackMap, setFeedbackMap] = useState<Record<number, string>>({});
  const [commitMap, setCommitMap] = useState<Record<number, string>>({});

  if (!project) {
    return <p className="text-xs text-slate-500">Select a project to view its tasks.</p>;
  }

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!title.trim()) return;
    try {
      await api.createTask(project.id, title.trim(), desc.trim(), taskType);
      setTitle("");
      setDesc("");
      setShowAdd(false);
      await onRefresh();
      onNotify("Task added to backlog.");
    } catch (err) {
      onNotify(String(err), true);
    }
  };

  const handleRun = async (taskId: number) => {
    setBusyTaskId(taskId);
    try {
      await api.runTask(taskId, true);
      await onRefresh();
      onNotify(`Task #${taskId} pipeline completed (uncommitted on branch for VS Code review).`);
    } catch (err) {
      onNotify(String(err), true);
    } finally {
      setBusyTaskId(null);
    }
  };

  const handleToggleDiff = async (taskId: number) => {
    if (expandedDiffId === taskId) {
      setExpandedDiffId(null);
      return;
    }
    try {
      const res = await api.getTaskDiff(taskId);
      setDiffText(res.diff || res.status || "No uncommitted changes on branch.");
      setExpandedDiffId(taskId);
    } catch (err) {
      onNotify(String(err), true);
    }
  };

  const handleApprove = async (taskId: number) => {
    setBusyTaskId(taskId);
    try {
      await api.approveTask(taskId);
      await onRefresh();
      onNotify(`Task #${taskId} approved and PROJECT_HANDBOOK.md updated (still uncommitted).`);
    } catch (err) {
      onNotify(String(err), true);
    } finally {
      setBusyTaskId(null);
    }
  };

  const handleFeedback = async (taskId: number, autoRework = false) => {
    const content = (feedbackMap[taskId] || "").trim();
    if (!content) return;
    setBusyTaskId(taskId);
    try {
      await api.sendLeadFeedback(project.id, taskId, content, autoRework);
      setFeedbackMap((m) => ({ ...m, [taskId]: "" }));
      await onRefresh();
      onNotify(
        autoRework
          ? `Tech Lead completed rework for Task #${taskId}. Inspect updated diff in VS Code.`
          : `Feedback queued for Tech Lead on Task #${taskId}.`
      );
    } catch (err) {
      onNotify(String(err), true);
    } finally {
      setBusyTaskId(null);
    }
  };

  const handleCommit = async (taskId: number) => {
    const msg = (commitMap[taskId] || "").trim();
    if (!msg) return;
    setBusyTaskId(taskId);
    try {
      const res = await api.commitTask(taskId, msg);
      setCommitMap((m) => ({ ...m, [taskId]: "" }));
      await onRefresh();
      onNotify(`Committed ${res.commit_hash} on ${res.branch}.`);
    } catch (err) {
      onNotify(String(err), true);
    } finally {
      setBusyTaskId(null);
    }
  };

  const handleRollback = async (taskId: number) => {
    if (
      !window.confirm(
        `Undo / Rollback ONLY files touched by Task #${taskId}? Your other uncommitted work across all repos stays untouched.`
      )
    ) {
      return;
    }
    setBusyTaskId(taskId);
    try {
      const res = await api.rollbackTask(taskId);
      await onRefresh();
      onNotify(res.message);
    } catch (err) {
      onNotify(String(err), true);
    } finally {
      setBusyTaskId(null);
    }
  };

  return (
    <div className="flex h-full flex-col">
      <div className="mb-2 flex items-center justify-between">
        <span className="text-xs font-medium text-slate-300">
          Project Tasks ({tasks.length})
        </span>
        <button
          type="button"
          onClick={() => setShowAdd((s) => !s)}
          className="flex items-center gap-1 rounded bg-indigo-600 px-2 py-1 text-[11px] font-medium text-white hover:bg-indigo-500"
        >
          <Plus className="h-3 w-3" /> Add Task
        </button>
      </div>

      {showAdd && (
        <form
          onSubmit={handleCreate}
          className="mb-3 space-y-2 rounded-xl border border-indigo-500/40 bg-slate-950 p-3"
        >
          <input
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="Task title..."
            className="w-full rounded border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white"
            required
          />
          <textarea
            value={desc}
            onChange={(e) => setDesc(e.target.value)}
            rows={2}
            placeholder="Details or acceptance criteria..."
            className="w-full rounded border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-slate-200"
          />
          <div className="flex items-center justify-between gap-2">
            <select
              value={taskType}
              onChange={(e) => setTaskType(e.target.value)}
              className="rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-slate-200"
            >
              <option value="feature">Feature</option>
              <option value="bugfix">Bugfix</option>
              <option value="incident_debug">Live Incident Debug</option>
              <option value="db_sync">DB Sync Issue</option>
            </select>
            <button
              type="submit"
              className="rounded bg-indigo-600 px-3 py-1 text-xs font-medium text-white hover:bg-indigo-500"
            >
              Save
            </button>
          </div>
        </form>
      )}

      <div className="flex-1 space-y-2.5 overflow-y-auto pr-1">
        {tasks.map((t) => {
          const isBusy = busyTaskId === t.id;
          return (
            <div
              key={t.id}
              className="rounded-xl border border-slate-800 bg-slate-950/80 p-3 text-xs"
            >
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <div className="font-medium text-white">
                    #{t.id} {t.title}
                  </div>
                  <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[10px]">
                    <span
                      className={`rounded-full px-2 py-0.5 font-medium ${
                        STATUS_COLORS[t.status] || "bg-slate-800 text-slate-300"
                      }`}
                    >
                      {t.status.replace("_", " ")}
                    </span>
                    <span className="rounded bg-slate-800 px-1.5 py-0.5 text-slate-400">
                      {t.task_type}
                    </span>
                    {t.branch_name && (
                      <span className="flex items-center gap-0.5 text-sky-300">
                        <GitBranch className="h-3 w-3" /> {t.branch_name}
                      </span>
                    )}
                  </div>
                </div>
                <span className="shrink-0 font-mono text-[10px] text-emerald-400">
                  ${t.estimated_cost_usd.toFixed(4)}
                </span>
              </div>

              {/* Action Row */}
              <div className="mt-2.5 flex flex-wrap gap-1.5">
                <button
                  type="button"
                  disabled={isBusy}
                  onClick={() => handleRun(t.id)}
                  className="flex items-center gap-1 rounded bg-indigo-600/90 px-2 py-1 text-[11px] font-medium text-white hover:bg-indigo-500 disabled:opacity-40"
                >
                  <Play className="h-3 w-3" /> {isBusy ? "Running..." : "Run Team"}
                </button>

                {t.vscode_uri && (
                  <a
                    href={t.vscode_uri}
                    className="flex items-center gap-1 rounded border border-slate-700 bg-slate-800 px-2 py-1 text-[11px] text-sky-300 hover:border-sky-400"
                  >
                    <Code2 className="h-3 w-3" /> VS Code
                  </a>
                )}

                {t.worktree_path && (
                  <button
                    type="button"
                    onClick={() => handleToggleDiff(t.id)}
                    className="flex items-center gap-1 rounded border border-slate-700 bg-slate-800 px-2 py-1 text-[11px] text-slate-200 hover:border-slate-500"
                  >
                    <FileDiff className="h-3 w-3" /> Diff
                  </button>
                )}

                {t.status === "human_review" && (
                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => handleApprove(t.id)}
                    className="flex items-center gap-1 rounded bg-emerald-600/90 px-2 py-1 text-[11px] font-medium text-white hover:bg-emerald-500"
                  >
                    <CheckCircle2 className="h-3 w-3" /> Approve + Handbook
                  </button>
                )}

                {t.worktree_path && (
                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => handleRollback(t.id)}
                    className="flex items-center gap-1 rounded border border-rose-500/40 bg-rose-500/15 px-2 py-1 text-[11px] text-rose-200 hover:bg-rose-500/25 disabled:opacity-40"
                  >
                    <RotateCcw className="h-3 w-3" /> Undo
                  </button>
                )}
              </div>

              {/* Inline Uncommitted Diff */}
              {expandedDiffId === t.id && (
                <pre className="mt-2 max-h-48 overflow-auto rounded-lg border border-slate-800 bg-slate-900 p-2 font-mono text-[10px] text-slate-300">
                  {diffText}
                </pre>
              )}

              {/* Real Quality Gates & Execution Trace */}
              {(() => {
                const cp = (t.last_checkpoint || {}) as {
                  gates?: { results?: Array<{ name: string; passed: boolean; output_summary?: string }> };
                  execution_trace?: Array<{ step: number; tool: string; passed?: boolean; summary?: string }>;
                };
                const gateResults = cp.gates?.results || [];
                const trace = cp.execution_trace || [];
                if (gateResults.length === 0 && trace.length === 0) return null;
                return (
                  <div className="mt-2 space-y-1.5">
                    {gateResults.length > 0 && (
                      <div className="flex flex-wrap gap-1">
                        {gateResults.map((g, idx) => (
                          <span
                            key={idx}
                            title={g.output_summary || g.name}
                            className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${
                              g.passed
                                ? "bg-emerald-500/15 text-emerald-300"
                                : "bg-rose-500/20 text-rose-300"
                            }`}
                          >
                            {g.name}: {g.passed ? "PASS" : "FAIL"}
                          </span>
                        ))}
                      </div>
                    )}
                    {trace.length > 0 && (
                      <details className="rounded-lg border border-slate-800 bg-slate-900/70 px-2 py-1 text-[10px] text-slate-400">
                        <summary className="cursor-pointer text-sky-300">
                          Execution Trace ({trace.length} real tool steps)
                        </summary>
                        <ul className="mt-1 space-y-0.5 font-mono">
                          {trace.map((st) => (
                            <li key={st.step} className="truncate">
                              {st.step}. [{st.passed === false ? "ERR" : "OK"}] {st.tool} - {st.summary?.slice(0, 90)}
                            </li>
                          ))}
                        </ul>
                      </details>
                    )}
                  </div>
                );
              })()}

              {/* Feedback to Tech Lead (with 1-click Auto-Fix Rework) */}
              <div className="mt-2 flex gap-1.5">
                <input
                  value={feedbackMap[t.id] || ""}
                  onChange={(e) =>
                    setFeedbackMap((m) => ({ ...m, [t.id]: e.target.value }))
                  }
                  placeholder="Tell Tech Lead what to fix..."
                  className="flex-1 rounded border border-slate-800 bg-slate-900 px-2 py-1 text-[11px] text-slate-200 placeholder-slate-500"
                />
                <button
                  type="button"
                  disabled={isBusy || !(feedbackMap[t.id] || "").trim()}
                  onClick={() => handleFeedback(t.id, true)}
                  className="flex items-center gap-1 rounded bg-amber-600/85 px-2 py-1 text-[11px] text-white hover:bg-amber-500 disabled:opacity-40"
                >
                  <MessageCircleWarning className="h-3 w-3" /> {isBusy ? "Fixing..." : "Lead & Fix"}
                </button>
              </div>

              {/* Explicit Owner-Only Commit */}
              {t.worktree_path && (
                <div className="mt-1.5 flex gap-1.5">
                  <input
                    value={commitMap[t.id] || ""}
                    onChange={(e) =>
                      setCommitMap((m) => ({ ...m, [t.id]: e.target.value }))
                    }
                    placeholder="Commit message (only commits when clicked)..."
                    className="flex-1 rounded border border-slate-800 bg-slate-900 px-2 py-1 text-[11px] text-slate-200 placeholder-slate-500"
                  />
                  <button
                    type="button"
                    disabled={isBusy || !(commitMap[t.id] || "").trim()}
                    onClick={() => handleCommit(t.id)}
                    className="flex items-center gap-1 rounded bg-emerald-700 px-2 py-1 text-[11px] text-white hover:bg-emerald-600 disabled:opacity-40"
                  >
                    <GitCommitHorizontal className="h-3 w-3" /> Commit
                  </button>
                </div>
              )}
            </div>
          );
        })}

        {tasks.length === 0 && (
          <p className="rounded-xl border border-dashed border-slate-800 p-4 text-center text-xs text-slate-500">
            No tasks yet. Add one here or switch the chat box to "Assign Task".
          </p>
        )}
      </div>
    </div>
  );
}
