import { useEffect, useRef, useState } from "react";
import {
  Bot,
  Bug,
  Code2,
  Download,
  FolderOpen,
  GitBranch,
  Lock,
  MessageSquare,
  PanelRight,
  Play,
  Rocket,
  RotateCcw,
  Send,
  Sparkles,
  Trash2,
  User,
} from "lucide-react";
import type { ChatMessage, MediaFileItem, Project, RewindResult, WorkflowItem } from "../types";

interface ChatPanelProps {
  project: Project | null;
  messages: ChatMessage[];
  workflows: WorkflowItem[];
  sending: boolean;
  executingWorkflowId: number | null;
  showRightPanel: boolean;
  onToggleRightPanel: () => void;
  onOpenFolder: () => Promise<void>;
  onClearChat: () => Promise<void>;
  onSend: (
    message: string,
    mode: "chat" | "debug" | "assign_task" | "plan_workflow",
    rawLogs: string,
    requirePrivate: boolean
  ) => Promise<void>;
  onRewindChat: (messageId: number) => Promise<RewindResult | null>;
  onExecuteWorkflow: (
    workflowId: number,
    options: {
      create_branch: boolean;
      feature_branch: string;
      create_github_card: boolean;
      track_time: boolean;
      auto_update_skills: boolean;
      preferred_engine: "auto" | "agy" | "claude" | "free";
      require_private: boolean;
      resume_failed?: boolean;
    }
  ) => Promise<void>;
}

export function ChatPanel({
  project,
  messages,
  workflows,
  sending,
  executingWorkflowId,
  showRightPanel,
  onToggleRightPanel,
  onOpenFolder,
  onClearChat,
  onSend,
  onRewindChat,
  onExecuteWorkflow,
}: ChatPanelProps) {
  const [input, setInput] = useState("");
  const [rawLogs, setRawLogs] = useState("");
  const [mode, setMode] = useState<"chat" | "debug" | "assign_task" | "plan_workflow">(
    "plan_workflow"
  );
  const [requirePrivate, setRequirePrivate] = useState(false);
  const [rewindingMsgId, setRewindingMsgId] = useState<number | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages.length, sending, executingWorkflowId]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!project || !input.trim() || sending) return;
    const text = input.trim();
    const logs = mode === "debug" ? rawLogs : "";
    setInput("");
    if (mode === "debug") setRawLogs("");
    await onSend(text, mode, logs, requirePrivate);
  };

  const handleRewind = async (msg: ChatMessage) => {
    if (
      !window.confirm(
        "Undo & Rewind to this message?\n\n" +
          "- All file edits made from this message onward across all repos will be surgically reverted (your other uncommitted work is untouched).\n" +
          "- Messages from this point onward will be cleared.\n" +
          "- Your previous typed message will be restored right into the input box to edit."
      )
    ) {
      return;
    }
    setRewindingMsgId(msg.id);
    try {
      const res = await onRewindChat(msg.id);
      if (res) {
        if (res.restored_message) {
          setInput(res.restored_message);
        }
        if (res.restored_mode) {
          setMode(res.restored_mode);
        }
        window.setTimeout(() => inputRef.current?.focus(), 60);
      }
    } finally {
      setRewindingMsgId(null);
    }
  };

  if (!project) {
    return (
      <main className="flex flex-1 flex-col items-center justify-center bg-slate-950 p-8 text-center">
        <div className="max-w-md rounded-2xl border border-slate-800 bg-slate-900/60 p-6">
          <Bot className="mx-auto mb-3 h-10 w-10 text-indigo-400" />
          <h2 className="text-lg font-semibold text-white">
            Welcome to CRaSS AI Orchestrator
          </h2>
          <p className="mt-2 text-sm text-slate-400">
            Select or create a project on the left. CRaSS routes real work directly
            through Antigravity (Google One Pro) or Claude Code Pro with dynamic
            AI-defined workflows, Git/PR lifecycle, and instant Time-Travel Undo.
          </p>
        </div>
      </main>
    );
  }

  return (
    <main className="flex min-w-0 flex-1 flex-col bg-slate-950">
      {/* Header */}
      <header className="flex items-center justify-between border-b border-slate-800 bg-slate-900/50 px-5 py-3">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <h2 className="truncate text-sm font-semibold text-white">
              {project.name}
            </h2>
            <span className="rounded-full bg-indigo-500/15 px-2 py-0.5 text-[11px] font-medium text-indigo-300">
              {project.primary_stack}
            </span>
          </div>
          <p className="truncate text-[11px] text-slate-400">{project.path}</p>
        </div>

        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => void onOpenFolder()}
            title="Open output / workspace folder in Explorer"
            className="flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1.5 text-xs font-medium text-slate-200 hover:border-emerald-500 hover:text-white"
          >
            <FolderOpen className="h-3.5 w-3.5 text-emerald-400" /> Folder
          </button>
          <a
            href={project.vscode_uri}
            className="flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1.5 text-xs font-medium text-slate-200 hover:border-indigo-500 hover:text-white"
          >
            <Code2 className="h-3.5 w-3.5 text-sky-400" /> VS Code
          </a>
          {messages.length > 0 && (
            <button
              type="button"
              onClick={() => {
                if (window.confirm(`Clear all chat messages in "${project.name}"?`)) {
                  void onClearChat();
                }
              }}
              title="Clear chat history"
              className="flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1.5 text-xs font-medium text-slate-300 hover:border-rose-500/60 hover:text-rose-200"
            >
              <Trash2 className="h-3.5 w-3.5" /> Clear
            </button>
          )}
          <button
            type="button"
            onClick={onToggleRightPanel}
            className={`flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition ${
              showRightPanel
                ? "border-indigo-500/60 bg-indigo-600/20 text-indigo-200"
                : "border-slate-700 bg-slate-800 text-slate-300 hover:text-white"
            }`}
          >
            <PanelRight className="h-3.5 w-3.5" /> Panel
          </button>
        </div>
      </header>

      {/* Chat Stream */}
      <div className="flex-1 space-y-4 overflow-y-auto px-5 py-4">
        {messages.length === 0 && (
          <div className="mx-auto mt-10 max-w-xl rounded-xl border border-slate-800 bg-slate-900/40 p-5 text-center">
            <Sparkles className="mx-auto mb-2 h-6 w-6 text-indigo-400" />
            <p className="text-sm font-medium text-slate-200">
              Ready to orchestrate {project.name}
            </p>
            <p className="mt-1 text-xs text-slate-400">
              Use <b>Plan & Orchestrate</b> for ANY project (feature build, live
              bugfix, video/photo/audio editing, game dev, AI bot, research).
              AI designs the custom workflow, asks you to confirm, then executes
              natively through Antigravity or Claude Code.
            </p>
          </div>
        )}

        {messages.map((m) => {
          const isUser = m.sender === "user";
          const wfId =
            typeof m.metadata?.workflow_id === "number"
              ? Number(m.metadata.workflow_id)
              : null;
          const liveWf = wfId ? workflows.find((w) => w.id === wfId) : null;
          const embeddedWf =
            (m.metadata?.workflow as WorkflowItem | undefined) || liveWf || null;
          const isPlanCard =
            !isUser &&
            Boolean(m.metadata?.awaiting_confirmation) &&
            embeddedWf !== null;

          return (
            <div
              key={m.id}
              className={`flex gap-3 ${isUser ? "justify-end" : "justify-start"}`}
            >
              {!isUser && (
                <div className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-indigo-600/20 text-indigo-300 ring-1 ring-indigo-500/40">
                  <Bot className="h-4 w-4" />
                </div>
              )}

              <div
                className={`max-w-2xl rounded-2xl px-4 py-3 text-sm leading-relaxed ${
                  isUser
                    ? "bg-indigo-600 text-white"
                    : "border border-slate-800 bg-slate-900 text-slate-100"
                }`}
              >
                <div className="mb-1 flex items-center justify-between gap-3 text-[10px] uppercase tracking-wider opacity-80">
                  <div className="flex items-center gap-2">
                    <span>{isUser ? "You" : m.role.replace("_", " ")}</span>
                    <span>·</span>
                    <span>{m.mode.replace("_", " ")}</span>
                    {typeof m.metadata?.provider === "string" && (
                      <>
                        <span>·</span>
                        <span className="text-emerald-300">
                          {String(m.metadata.provider)}
                        </span>
                      </>
                    )}
                  </div>

                  {/* Time-Travel Undo & Edit on EVERY user message */}
                  {isUser && (
                    <button
                      type="button"
                      disabled={rewindingMsgId === m.id}
                      onClick={() => void handleRewind(m)}
                      className="flex items-center gap-1 rounded bg-white/15 px-1.5 py-0.5 text-[9.5px] font-medium normal-case text-white hover:bg-white/25 disabled:opacity-40"
                      title="Undo all changes from this message onward & restore into input box"
                    >
                      <RotateCcw className="h-2.5 w-2.5" />
                      {rewindingMsgId === m.id ? "Rewinding..." : "Undo & Edit"}
                    </button>
                  )}
                </div>

                <pre className="whitespace-pre-wrap font-sans text-[13px]">
                  {m.content}
                </pre>

                {/* Inline Media Previews (Generated Images, Videos, Audio) */}
                {!isUser &&
                  Array.isArray(m.metadata?.media_files) &&
                  (m.metadata.media_files as MediaFileItem[]).length > 0 && (
                    <div className="mt-3 grid grid-cols-1 gap-2 sm:grid-cols-2">
                      {(m.metadata.media_files as MediaFileItem[]).map((mf) => {
                        const url = `/api/projects/${project.id}/files/${mf.rel_path
                          .split("/")
                          .map(encodeURIComponent)
                          .join("/")}`;
                        return (
                          <div
                            key={mf.rel_path}
                            className="overflow-hidden rounded-xl border border-slate-800 bg-slate-950 p-2"
                          >
                            {mf.media_type === "image" && (
                              <a href={url} target="_blank" rel="noreferrer">
                                <img
                                  src={url}
                                  alt={mf.filename}
                                  className="max-h-60 w-full rounded-lg object-contain bg-slate-900"
                                />
                              </a>
                            )}
                            {mf.media_type === "video" && (
                              <video
                                src={url}
                                controls
                                className="max-h-60 w-full rounded-lg bg-black"
                              />
                            )}
                            {mf.media_type === "audio" && (
                              <audio src={url} controls className="w-full" />
                            )}
                            <div className="mt-1.5 flex items-center justify-between gap-2 text-[10.5px] text-slate-400">
                              <span className="truncate font-mono">{mf.filename}</span>
                              <a
                                href={url}
                                download={mf.filename}
                                className="flex shrink-0 items-center gap-1 rounded bg-slate-800 px-1.5 py-0.5 text-slate-200 hover:bg-indigo-600"
                              >
                                <Download className="h-3 w-3" /> Save
                              </a>
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  )}

                {/* Interactive Workflow Plan Approval Card */}
                {isPlanCard && embeddedWf && (
                  <WorkflowPlanCard
                    workflow={liveWf || embeddedWf}
                    executing={executingWorkflowId === embeddedWf.id}
                    requirePrivate={requirePrivate}
                    onConfirm={(opts) =>
                      onExecuteWorkflow(embeddedWf.id, {
                        ...opts,
                        require_private: requirePrivate,
                      })
                    }
                  />
                )}

                {/* Resume shortcut on failed workflow bubbles + Undo & Rewind */}
                {!isUser &&
                  (typeof m.metadata?.task_id === "number" ||
                    Boolean(m.metadata?.rollback_available) ||
                    Boolean(m.metadata?.can_resume)) && (
                    <div className="mt-2.5 flex flex-wrap items-center gap-2">
                      {Boolean(m.metadata?.can_resume) &&
                        typeof m.metadata?.workflow_id === "number" && (
                          <button
                            type="button"
                            disabled={executingWorkflowId !== null}
                            onClick={() =>
                              void onExecuteWorkflow(Number(m.metadata.workflow_id), {
                                create_branch: false,
                                feature_branch: "",
                                create_github_card: false,
                                track_time: true,
                                auto_update_skills: true,
                                preferred_engine: "auto",
                                require_private: requirePrivate,
                                resume_failed: true,
                              })
                            }
                            className="flex items-center gap-1 rounded-md border border-amber-500/40 bg-amber-500/20 px-2.5 py-1 text-[11px] font-medium text-amber-200 hover:bg-amber-500/30 disabled:opacity-50"
                          >
                            <Play className="h-3 w-3" />
                            Resume Failed Stage
                          </button>
                        )}
                      <button
                        type="button"
                        disabled={rewindingMsgId === m.id}
                        onClick={() => void handleRewind(m)}
                        className="flex items-center gap-1 rounded-md border border-rose-500/40 bg-rose-500/15 px-2.5 py-1 text-[11px] font-medium text-rose-200 hover:bg-rose-500/25 disabled:opacity-50"
                      >
                        <RotateCcw className="h-3 w-3" />
                        {rewindingMsgId === m.id
                          ? "Rewinding state..."
                          : "Undo & Restore Previous Message"}
                      </button>
                    </div>
                  )}

                {Array.isArray(m.metadata?.tool_trace) &&
                  (
                    m.metadata.tool_trace as Array<{
                      step: number;
                      tool: string;
                      args: Record<string, unknown>;
                    }>
                  ).length > 0 && (
                    <details className="mt-2 rounded-lg border border-slate-800 bg-slate-950/70 px-2.5 py-1.5 text-[11px] text-slate-400">
                      <summary className="cursor-pointer font-medium text-emerald-300">
                        Verified with {(m.metadata.tool_trace as unknown[]).length} live tool call(s)
                      </summary>
                      <ul className="mt-1.5 space-y-1 font-mono text-[10px]">
                        {(
                          m.metadata.tool_trace as Array<{
                            step: number;
                            tool: string;
                            args: Record<string, unknown>;
                          }>
                        ).map((t) => (
                          <li key={t.step} className="truncate text-slate-300">
                            {t.step}. {t.tool}({JSON.stringify(t.args)})
                          </li>
                        ))}
                      </ul>
                    </details>
                  )}
              </div>

              {isUser && (
                <div className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-slate-800 text-slate-300">
                  <User className="h-4 w-4" />
                </div>
              )}
            </div>
          );
        })}

        {(sending || executingWorkflowId !== null) && (
          <div className="flex items-center gap-2 text-xs text-indigo-300">
            <span className="h-2 w-2 animate-ping rounded-full bg-indigo-400" />
            {executingWorkflowId !== null
              ? `Executing Workflow #${executingWorkflowId} via Pro Orchestrator (watch live stream on the right)...`
              : mode === "plan_workflow"
                ? "AI Orchestrator designing your custom dynamic workflow..."
                : mode === "assign_task"
                  ? "Running task pipeline..."
                  : mode === "debug"
                    ? "Investigating live/DB issue..."
                    : "Inspecting project context..."}
          </div>
        )}
        <div ref={bottomRef} />
      </div>

      {/* Composer */}
      <form
        onSubmit={handleSubmit}
        className="border-t border-slate-800 bg-slate-900/60 p-4"
      >
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-1.5">
            <ModePill
              active={mode === "plan_workflow"}
              onClick={() => setMode("plan_workflow")}
              icon={<Sparkles className="h-3.5 w-3.5" />}
              label="Plan & Orchestrate"
            />
            <ModePill
              active={mode === "chat"}
              onClick={() => setMode("chat")}
              icon={<MessageSquare className="h-3.5 w-3.5" />}
              label="Chat"
            />
            <ModePill
              active={mode === "debug"}
              onClick={() => setMode("debug")}
              icon={<Bug className="h-3.5 w-3.5" />}
              label="Debug Live / DB"
            />
            <ModePill
              active={mode === "assign_task"}
              onClick={() => setMode("assign_task")}
              icon={<Rocket className="h-3.5 w-3.5" />}
              label="Quick Run"
            />
          </div>

          <label className="flex cursor-pointer items-center gap-1.5 text-[11px] text-slate-400 hover:text-slate-200">
            <input
              type="checkbox"
              checked={requirePrivate}
              onChange={(e) => setRequirePrivate(e.target.checked)}
              className="rounded border-slate-700 bg-slate-950"
            />
            <Lock className="h-3 w-3" /> Private Only
          </label>
        </div>

        {mode === "debug" && (
          <textarea
            value={rawLogs}
            onChange={(e) => setRawLogs(e.target.value)}
            rows={3}
            placeholder="Optional: Paste raw error logs / stack trace / DB sync error here (compressed for 0 tokens first)..."
            className="mb-2 w-full rounded-lg border border-amber-500/30 bg-slate-950 px-3 py-2 font-mono text-xs text-amber-100 placeholder-slate-500 focus:border-amber-400 focus:outline-none"
          />
        )}

        <div className="flex items-end gap-2">
          <textarea
            ref={inputRef}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                void handleSubmit(e);
              }
            }}
            rows={2}
            placeholder={
              mode === "plan_workflow"
                ? "Describe ANY goal (feature build, live hotfix, video/audio edit, game dev, AI bot, research)... AI plans first & asks you to confirm!"
                : mode === "chat"
                  ? `Ask anything about ${project.name} (routes to native Pro CLI when enabled)...`
                  : mode === "debug"
                    ? "Describe the live bug or DB sync issue..."
                    : "Quick direct task run on uncommitted workspace..."
            }
            className="flex-1 resize-none rounded-xl border border-slate-700 bg-slate-950 px-3.5 py-2.5 text-sm text-white placeholder-slate-500 focus:border-indigo-500 focus:outline-none"
          />
          <button
            type="submit"
            disabled={sending || executingWorkflowId !== null || !input.trim()}
            className="flex h-11 items-center gap-1.5 rounded-xl bg-indigo-600 px-4 text-xs font-semibold text-white hover:bg-indigo-500 disabled:opacity-40"
          >
            <Send className="h-4 w-4" /> Send
          </button>
        </div>
      </form>
    </main>
  );
}

function WorkflowPlanCard({
  workflow,
  executing,
  onConfirm,
}: {
  workflow: WorkflowItem;
  executing: boolean;
  requirePrivate: boolean;
  onConfirm: (opts: {
    create_branch: boolean;
    feature_branch: string;
    create_github_card: boolean;
    track_time: boolean;
    auto_update_skills: boolean;
    preferred_engine: "auto" | "agy" | "claude" | "free";
  }) => Promise<void>;
}) {
  const [createBranch, setCreateBranch] = useState(Boolean(workflow.git_plan?.enabled));
  const [featureBranch, setFeatureBranch] = useState(
    workflow.git_plan?.feature_branch || "feat/crass-task"
  );
  const [createCard, setCreateCard] = useState(false);
  const [trackTime, setTrackTime] = useState(true);
  const [autoSkills, setAutoSkills] = useState(true);
  const [engine, setEngine] = useState<"auto" | "agy" | "claude" | "free">("auto");

  const alreadyRan = workflow.status !== "planned";

  return (
    <div className="mt-3 rounded-xl border border-indigo-500/40 bg-slate-950/90 p-3 text-xs">
      <div className="mb-2 flex items-center justify-between">
        <span className="font-semibold text-indigo-300">
          Confirm Workflow #{workflow.id} ({workflow.stages.length} dynamic stages)
        </span>
        <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] uppercase text-slate-300">
          {workflow.status.replace("_", " ")}
        </span>
      </div>

      {!alreadyRan && (
        <div className="space-y-2">
          <div className="grid grid-cols-2 gap-2">
            <label className="flex items-center gap-1.5 text-[11px] text-slate-300">
              <span>Engine:</span>
              <select
                value={engine}
                onChange={(e) =>
                  setEngine(e.target.value as "auto" | "agy" | "claude" | "free")
                }
                className="flex-1 rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 text-[11px] text-white"
              >
                <option value="auto">Auto (Pro if ON)</option>
                <option value="agy">Antigravity (agy)</option>
                <option value="claude">Claude Code</option>
                <option value="free">Free Pool</option>
              </select>
            </label>

            {workflow.git_plan?.enabled && (
              <label className="flex items-center gap-1 text-[11px] text-amber-200">
                <GitBranch className="h-3 w-3 shrink-0" />
                <input
                  value={featureBranch}
                  onChange={(e) => setFeatureBranch(e.target.value)}
                  disabled={!createBranch}
                  className="min-w-0 flex-1 rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 font-mono text-[10.5px] text-white disabled:opacity-40"
                />
              </label>
            )}
          </div>

          <div className="flex flex-wrap gap-3 text-[11px] text-slate-300">
            {workflow.git_plan?.enabled && (
              <label className="flex cursor-pointer items-center gap-1">
                <input
                  type="checkbox"
                  checked={createBranch}
                  onChange={(e) => setCreateBranch(e.target.checked)}
                />
                Create Branch
              </label>
            )}
            {workflow.git_plan?.enabled && (
              <label className="flex cursor-pointer items-center gap-1">
                <input
                  type="checkbox"
                  checked={createCard}
                  onChange={(e) => setCreateCard(e.target.checked)}
                />
                Create & Update GitHub Card
              </label>
            )}
            <label className="flex cursor-pointer items-center gap-1">
              <input
                type="checkbox"
                checked={trackTime}
                onChange={(e) => setTrackTime(e.target.checked)}
              />
              Track Time
            </label>
            <label className="flex cursor-pointer items-center gap-1">
              <input
                type="checkbox"
                checked={autoSkills}
                onChange={(e) => setAutoSkills(e.target.checked)}
              />
              Auto-Update Skills
            </label>
          </div>

          <button
            type="button"
            disabled={executing}
            onClick={() =>
              void onConfirm({
                create_branch: createBranch,
                feature_branch: featureBranch,
                create_github_card: createCard,
                track_time: trackTime,
                auto_update_skills: autoSkills,
                preferred_engine: engine,
              })
            }
            className="flex w-full items-center justify-center gap-1.5 rounded-lg bg-emerald-600 py-2 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
          >
            <Play className="h-3.5 w-3.5" />
            {executing
              ? "Orchestrating Native Agents..."
              : "Confirm & Execute Workflow"}
          </button>
        </div>
      )}
    </div>
  );
}

function ModePill({
  active,
  onClick,
  icon,
  label,
}: {
  active: boolean;
  onClick: () => void;
  icon: React.ReactNode;
  label: string;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`flex items-center gap-1.5 rounded-full px-3 py-1 text-xs font-medium transition ${
        active
          ? "bg-indigo-600 text-white shadow-sm"
          : "bg-slate-800 text-slate-300 hover:bg-slate-700"
      }`}
    >
      {icon} {label}
    </button>
  );
}
