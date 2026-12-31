import { useState } from "react";
import {
  Building2,
  CheckCircle2,
  Clock,
  ExternalLink,
  GitBranch,
  GitPullRequest,
  Loader2,
  Play,
  Rocket,
  Sparkles,
  Workflow,
  XCircle,
} from "lucide-react";
import { api } from "../api";
import type { AgentEvent, WorkflowItem } from "../types";
import { OfficeFloorplan } from "./OfficeFloorplan";

interface WorkflowCanvasProps {
  workflows: WorkflowItem[];
  events: AgentEvent[];
  wsConnected: boolean;
  onRefresh: () => Promise<void>;
  onNotify: (msg: string, isError?: boolean) => void;
}

const TIER_BADGE: Record<string, string> = {
  orchestrator: "bg-fuchsia-500/20 text-fuchsia-300 border-fuchsia-500/40",
  high: "bg-amber-500/20 text-amber-300 border-amber-500/40",
  medium: "bg-sky-500/20 text-sky-300 border-sky-500/40",
  fast: "bg-emerald-500/20 text-emerald-300 border-emerald-500/40",
};

export function WorkflowCanvas({
  workflows,
  events,
  wsConnected,
  onRefresh,
  onNotify,
}: WorkflowCanvasProps) {
  const [viewMode, setViewMode] = useState<"dynamic" | "office">("dynamic");
  const [selectedWfId, setSelectedWfId] = useState<number | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);

  const activeWorkflow =
    workflows.find((w) => w.id === selectedWfId) || workflows[0] || null;

  const handleDeployTest = async (wf: WorkflowItem) => {
    const testBranch = window.prompt(
      "Merge committed branch into test branch:",
      wf.git_plan?.test_branch || "test"
    );
    if (!testBranch) return;
    const push = window.confirm(`Also push '${testBranch}' to remote origin?`);
    setBusyAction(`deploy-${wf.id}`);
    try {
      const res = await api.deployWorkflowTest(wf.id, testBranch.trim(), push);
      await onRefresh();
      onNotify(
        `Deployed ${res.source_branch} -> ${res.test_branch}${res.pushed ? " (pushed)" : " (local)"}.`
      );
    } catch (err) {
      onNotify(String(err), true);
    } finally {
      setBusyAction(null);
    }
  };

  const handleOpenPR = async (wf: WorkflowItem) => {
    const baseBranch = window.prompt(
      "Open Pull Request targeting branch:",
      wf.git_plan?.prod_branch || "main"
    );
    if (!baseBranch) return;
    setBusyAction(`pr-${wf.id}`);
    try {
      const pr = await api.openWorkflowPR(wf.id, baseBranch.trim(), wf.title, false);
      await onRefresh();
      onNotify(`Opened PR #${pr.number || ""}: ${pr.url}`);
    } catch (err) {
      onNotify(String(err), true);
    } finally {
      setBusyAction(null);
    }
  };

  return (
    <div className="flex h-full flex-col">
      {/* Top Switcher */}
      <div className="mb-2 flex items-center justify-between text-xs">
        <div className="flex items-center gap-1 rounded-lg border border-slate-800 bg-slate-950 p-0.5">
          <button
            type="button"
            onClick={() => setViewMode("dynamic")}
            className={`flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-medium transition ${
              viewMode === "dynamic"
                ? "bg-indigo-600 text-white"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            <Workflow className="h-3 w-3" /> Dynamic Flow
          </button>
          <button
            type="button"
            onClick={() => setViewMode("office")}
            className={`flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-medium transition ${
              viewMode === "office"
                ? "bg-indigo-600 text-white"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            <Building2 className="h-3 w-3" /> Office Floor
          </button>
        </div>

        <span className="flex items-center gap-1.5 text-[11px] text-slate-400">
          <span
            className={`h-2 w-2 rounded-full ${
              wsConnected ? "bg-emerald-400" : "bg-amber-400"
            }`}
          />
          {wsConnected ? "Live" : "Sync"}
        </span>
      </div>

      {viewMode === "office" ? (
        <div className="min-h-0 flex-1">
          <OfficeFloorplan events={events} wsConnected={wsConnected} />
        </div>
      ) : (
        <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
          {/* Workflow Selector Strip */}
          {workflows.length > 1 && (
            <div className="mb-2 flex gap-1 overflow-x-auto pb-1">
              {workflows.slice(0, 6).map((wf) => (
                <button
                  key={wf.id}
                  type="button"
                  onClick={() => setSelectedWfId(wf.id)}
                  className={`shrink-0 rounded-md border px-2 py-1 text-[10px] font-medium transition ${
                    activeWorkflow?.id === wf.id
                      ? "border-indigo-500 bg-indigo-600/25 text-indigo-200"
                      : "border-slate-800 bg-slate-950 text-slate-400 hover:text-slate-200"
                  }`}
                >
                  #{wf.id} {wf.domain.replace("_", " ")}
                </button>
              ))}
            </div>
          )}

          {!activeWorkflow ? (
            <div className="rounded-xl border border-dashed border-slate-800 bg-slate-950/60 p-4 text-center text-xs text-slate-400">
              <Sparkles className="mx-auto mb-2 h-6 w-6 text-indigo-400" />
              <p className="font-medium text-slate-200">
                AI-Defined Dynamic Workflow Canvas
              </p>
              <p className="mt-1 text-[11px] text-slate-400">
                Use <b>Plan & Orchestrate</b> in Chat for ANY task (code feature,
                live hotfix, video/audio edit, game dev, research, AI bot). AI
                will build the exact custom specialist pipeline here and run it
                natively on Antigravity or Claude Code.
              </p>
            </div>
          ) : (
            <div className="flex-1 space-y-2.5 overflow-y-auto pr-1">
              {/* Workflow Header Card */}
              <div className="rounded-xl border border-slate-800 bg-slate-950 p-3">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="rounded bg-indigo-500/20 px-1.5 py-0.5 text-[10px] font-semibold uppercase text-indigo-300">
                        {activeWorkflow.domain.replace("_", " ")}
                      </span>
                      <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-medium uppercase text-emerald-300">
                        {activeWorkflow.engine}
                      </span>
                      <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] uppercase text-slate-300">
                        {activeWorkflow.status.replace("_", " ")}
                      </span>
                    </div>
                    <h4 className="mt-1.5 text-xs font-semibold text-white">
                      #{activeWorkflow.id} {activeWorkflow.title}
                    </h4>
                  </div>
                </div>

                {/* Telemetry + Git / Card Links */}
                <div className="mt-2 flex flex-wrap items-center gap-2 text-[10px] text-slate-400">
                  <span className="flex items-center gap-1">
                    <Clock className="h-3 w-3 text-sky-400" />
                    {activeWorkflow.total_duration_sec}s
                  </span>
                  {activeWorkflow.total_tokens > 0 && (
                    <span>{activeWorkflow.total_tokens.toLocaleString()} tok</span>
                  )}
                  {activeWorkflow.git_plan?.enabled && activeWorkflow.git_plan?.feature_branch && (
                    <span className="flex items-center gap-1 text-amber-300">
                      <GitBranch className="h-3 w-3" />
                      {activeWorkflow.git_plan.feature_branch}
                    </span>
                  )}
                  {activeWorkflow.github_card?.issue_url && (
                    <a
                      href={activeWorkflow.github_card.issue_url}
                      target="_blank"
                      rel="noreferrer"
                      className="flex items-center gap-0.5 text-sky-400 hover:underline"
                    >
                      Card #{activeWorkflow.github_card.issue_number}
                      <ExternalLink className="h-2.5 w-2.5" />
                    </a>
                  )}
                  {activeWorkflow.git_plan?.pr?.url && (
                    <a
                      href={activeWorkflow.git_plan.pr.url}
                      target="_blank"
                      rel="noreferrer"
                      className="flex items-center gap-0.5 text-emerald-400 hover:underline"
                    >
                      PR #{activeWorkflow.git_plan.pr.number}
                      <ExternalLink className="h-2.5 w-2.5" />
                    </a>
                  )}
                </div>

                {/* Resume Failed Workflow Button (skips already-completed stages!) */}
                {activeWorkflow.status === "failed" && (
                  <div className="mt-2.5 border-t border-slate-800/80 pt-2">
                    <button
                      type="button"
                      disabled={busyAction !== null}
                      onClick={async () => {
                        setBusyAction(`resume-${activeWorkflow.id}`);
                        try {
                          const res = await api.executeWorkflow(activeWorkflow.id, {
                            resume_failed: true,
                            create_branch: Boolean(activeWorkflow.git_plan?.enabled),
                            auto_update_skills: true,
                          });
                          await onRefresh();
                          onNotify(
                            `Resumed Workflow #${activeWorkflow.id} -> ${res.workflow.status}`
                          );
                        } catch (err) {
                          onNotify(String(err), true);
                        } finally {
                          setBusyAction(null);
                        }
                      }}
                      className="flex w-full items-center justify-center gap-1.5 rounded-lg bg-amber-600 py-1.5 text-[11px] font-semibold text-white hover:bg-amber-500 disabled:opacity-50"
                    >
                      <Play className="h-3 w-3" />
                      {busyAction === `resume-${activeWorkflow.id}`
                        ? "Resuming failed stage..."
                        : "Resume from Failed Stage (Keep Done Work)"}
                    </button>
                  </div>
                )}

                {/* Delivery Actions (Deploy to Test / Open PR to Prod) */}
                {activeWorkflow.git_plan?.enabled &&
                  activeWorkflow.status !== "planned" &&
                  activeWorkflow.status !== "running" && (
                    <div className="mt-2.5 flex flex-wrap gap-1.5 border-t border-slate-800/80 pt-2">
                      <button
                        type="button"
                        disabled={busyAction !== null}
                        onClick={() => void handleDeployTest(activeWorkflow)}
                        className="flex items-center gap-1 rounded-md border border-sky-500/40 bg-sky-500/15 px-2 py-1 text-[10px] font-medium text-sky-200 hover:bg-sky-500/25 disabled:opacity-50"
                      >
                        <Rocket className="h-3 w-3" />
                        {busyAction === `deploy-${activeWorkflow.id}`
                          ? "Deploying..."
                          : `Deploy -> ${activeWorkflow.git_plan.test_branch || "test"}`}
                      </button>
                      <button
                        type="button"
                        disabled={busyAction !== null}
                        onClick={() => void handleOpenPR(activeWorkflow)}
                        className="flex items-center gap-1 rounded-md border border-emerald-500/40 bg-emerald-500/15 px-2 py-1 text-[10px] font-medium text-emerald-200 hover:bg-emerald-500/25 disabled:opacity-50"
                      >
                        <GitPullRequest className="h-3 w-3" />
                        {busyAction === `pr-${activeWorkflow.id}`
                          ? "Opening PR..."
                          : `Open PR -> ${activeWorkflow.git_plan.prod_branch || "main"}`}
                      </button>
                    </div>
                  )}
              </div>

              {/* Dynamic Specialist Stage Nodes */}
              <div className="space-y-1.5">
                {activeWorkflow.stages.map((st, idx) => {
                  const isRunning = st.status === "running";
                  const isDone = st.status === "done";
                  const isFailed = st.status === "failed";
                  return (
                    <div key={st.id} className="relative">
                      {idx > 0 && (
                        <div className="mx-auto h-2 w-0.5 bg-slate-700" />
                      )}
                      <div
                        className={`rounded-xl border p-2.5 transition ${
                          isRunning
                            ? "border-indigo-400 bg-indigo-950/40 shadow-md shadow-indigo-500/20"
                            : isDone
                              ? "border-emerald-500/35 bg-slate-950"
                              : isFailed
                                ? "border-rose-500/50 bg-rose-950/20"
                                : "border-slate-800 bg-slate-950/70"
                        }`}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <div className="flex items-center gap-1.5 min-w-0">
                            {isRunning ? (
                              <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-indigo-400" />
                            ) : isDone ? (
                              <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-emerald-400" />
                            ) : isFailed ? (
                              <XCircle className="h-3.5 w-3.5 shrink-0 text-rose-400" />
                            ) : (
                              <span className="flex h-4 w-4 shrink-0 items-center justify-center rounded-full bg-slate-800 text-[9px] font-bold text-slate-300">
                                {idx + 1}
                              </span>
                            )}
                            <span className="truncate text-[11px] font-semibold text-white">
                              {st.name}
                            </span>
                          </div>
                          <span
                            className={`shrink-0 rounded border px-1.5 py-0.5 text-[9px] font-semibold uppercase ${
                              TIER_BADGE[st.model_tier] || TIER_BADGE.medium
                            }`}
                          >
                            {st.model_used || st.model_tier}
                          </span>
                        </div>
                        <p className="mt-0.5 text-[10px] font-medium text-indigo-300">
                          {st.role_title}
                          {st.duration_sec > 0 ? ` · ${st.duration_sec}s` : ""}
                        </p>
                        <p className="mt-1 text-[10px] leading-relaxed text-slate-400">
                          {st.description}
                        </p>
                        {st.output_preview && (
                          <details className="mt-1.5 text-[10px] text-slate-300">
                            <summary className="cursor-pointer text-emerald-300">
                              Stage Output
                            </summary>
                            <pre className="mt-1 max-h-28 overflow-y-auto whitespace-pre-wrap rounded bg-slate-900 p-1.5 font-mono text-[9.5px] text-slate-300">
                              {st.output_preview}
                            </pre>
                          </details>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          {/* Live Native Streaming Feed */}
          <div className="mt-2.5 max-h-44 shrink-0 overflow-y-auto border-t border-slate-800 pt-2">
            <p className="mb-1 text-[10px] font-medium uppercase tracking-wider text-slate-400">
              Live Agent & Tool Stream
            </p>
            <div className="space-y-1">
              {events.slice(0, 10).map((ev) => (
                <div
                  key={ev.id}
                  className="rounded-lg border border-slate-800/80 bg-slate-950/70 px-2 py-1.5 text-[10px]"
                >
                  <div className="flex items-center justify-between text-[9px] text-slate-400">
                    <span className="font-semibold uppercase text-indigo-300">
                      {ev.role.replace("_", " ")} · {ev.status}
                    </span>
                    {ev.model_tier && (
                      <span className="rounded bg-slate-800 px-1 py-0.5 text-[8.5px] text-emerald-300">
                        {ev.model_tier}
                      </span>
                    )}
                  </div>
                  <p className="mt-0.5 text-slate-200">{ev.message}</p>
                </div>
              ))}
              {events.length === 0 && (
                <p className="text-[11px] text-slate-500">No live stream events yet.</p>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
