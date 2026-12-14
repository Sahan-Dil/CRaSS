import { useEffect, useRef, useState } from "react";
import {
  Bot,
  Bug,
  Code2,
  Lock,
  MessageSquare,
  PanelRight,
  Rocket,
  RotateCcw,
  Send,
  User,
} from "lucide-react";
import type { ChatMessage, Project } from "../types";

interface ChatPanelProps {
  project: Project | null;
  messages: ChatMessage[];
  sending: boolean;
  showRightPanel: boolean;
  onToggleRightPanel: () => void;
  onSend: (
    message: string,
    mode: "chat" | "debug" | "assign_task",
    rawLogs: string,
    requirePrivate: boolean
  ) => Promise<void>;
  onRollbackTask: (taskId: number) => Promise<void>;
}

export function ChatPanel({
  project,
  messages,
  sending,
  showRightPanel,
  onToggleRightPanel,
  onSend,
  onRollbackTask,
}: ChatPanelProps) {
  const [input, setInput] = useState("");
  const [rawLogs, setRawLogs] = useState("");
  const [mode, setMode] = useState<"chat" | "debug" | "assign_task">("chat");
  const [requirePrivate, setRequirePrivate] = useState(false);
  const [rollingBackId, setRollingBackId] = useState<number | null>(null);
  const [rolledBackIds, setRolledBackIds] = useState<Record<number, boolean>>({});
  const bottomRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages.length, sending]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!project || !input.trim() || sending) return;
    const text = input.trim();
    const logs = mode === "debug" ? rawLogs : "";
    setInput("");
    if (mode === "debug") setRawLogs("");
    await onSend(text, mode, logs, requirePrivate);
  };

  if (!project) {
    return (
      <main className="flex flex-1 flex-col items-center justify-center bg-slate-950 p-8 text-center">
        <div className="max-w-md rounded-2xl border border-slate-800 bg-slate-900/60 p-6">
          <Bot className="mx-auto mb-3 h-10 w-10 text-indigo-400" />
          <h2 className="text-lg font-semibold text-white">
            Welcome to CRaSS Virtual Office
          </h2>
          <p className="mt-2 text-sm text-slate-400">
            Select your Workspace Root on the left, then create a new project or
            attach an existing repo to start chatting, debugging live/DB issues,
            or assigning automated engineering tasks.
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

        <div className="flex items-center gap-2">
          <a
            href={project.vscode_uri}
            className="flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 hover:border-indigo-500 hover:text-white"
          >
            <Code2 className="h-3.5 w-3.5 text-sky-400" /> Open in VS Code
          </a>
          <button
            type="button"
            onClick={onToggleRightPanel}
            className={`flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition ${
              showRightPanel
                ? "border-indigo-500/60 bg-indigo-600/20 text-indigo-200"
                : "border-slate-700 bg-slate-800 text-slate-300 hover:text-white"
            }`}
          >
            <PanelRight className="h-3.5 w-3.5" /> Office UI
          </button>
        </div>
      </header>

      {/* Chat Stream */}
      <div className="flex-1 space-y-4 overflow-y-auto px-5 py-4">
        {messages.length === 0 && (
          <div className="mx-auto mt-10 max-w-lg rounded-xl border border-slate-800 bg-slate-900/40 p-5 text-center">
            <p className="text-sm font-medium text-slate-200">
              Context loaded for {project.name}
            </p>
            <p className="mt-1 text-xs text-slate-400">
              Includes AGENTS.md, PROJECT_HANDBOOK.md, Git status, and shared
              CRaSS skills. Choose Chat, Debug Live/DB, or Assign Task below.
            </p>
          </div>
        )}

        {messages.map((m) => {
          const isUser = m.sender === "user";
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
                <div className="mb-1 flex items-center gap-2 text-[10px] uppercase tracking-wider opacity-75">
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
                <pre className="whitespace-pre-wrap font-sans text-[13px]">
                  {m.content}
                </pre>
                {!isUser && typeof m.metadata?.task_id === "number" && (
                  <div className="mt-2 flex items-center gap-2">
                    <button
                      type="button"
                      disabled={
                        rollingBackId === Number(m.metadata.task_id) ||
                        Boolean(rolledBackIds[Number(m.metadata.task_id)])
                      }
                      onClick={async () => {
                        const tid = Number(m.metadata.task_id);
                        const files = Array.isArray(m.metadata?.written_files)
                          ? (m.metadata.written_files as string[]).join("\n- ")
                          : "files modified by this task";
                        if (
                          !window.confirm(
                            `Undo / Rollback ONLY Task #${tid} changes?\n\nFiles to revert/remove:\n- ${files}\n\nYour other uncommitted files across all repos will NOT be touched.`
                          )
                        ) {
                          return;
                        }
                        setRollingBackId(tid);
                        try {
                          await onRollbackTask(tid);
                          setRolledBackIds((prev) => ({ ...prev, [tid]: true }));
                        } finally {
                          setRollingBackId(null);
                        }
                      }}
                      className="flex items-center gap-1 rounded-md border border-rose-500/40 bg-rose-500/15 px-2.5 py-1 text-[11px] font-medium text-rose-200 hover:bg-rose-500/25 disabled:opacity-50"
                    >
                      <RotateCcw className="h-3 w-3" />
                      {rolledBackIds[Number(m.metadata.task_id)]
                        ? `Task #${m.metadata.task_id} Rolled Back`
                        : rollingBackId === Number(m.metadata.task_id)
                          ? "Rolling back..."
                          : `Undo / Rollback Task #${m.metadata.task_id}`}
                    </button>
                  </div>
                )}
                {Array.isArray(m.metadata?.tool_trace) &&
                  (m.metadata.tool_trace as Array<{ step: number; tool: string; args: Record<string, unknown> }>).length > 0 && (
                    <details className="mt-2 rounded-lg border border-slate-800 bg-slate-950/70 px-2.5 py-1.5 text-[11px] text-slate-400">
                      <summary className="cursor-pointer font-medium text-emerald-300">
                        Verified with {(m.metadata.tool_trace as unknown[]).length} live tool call(s)
                      </summary>
                      <ul className="mt-1.5 space-y-1 font-mono text-[10px]">
                        {(m.metadata.tool_trace as Array<{ step: number; tool: string; args: Record<string, unknown> }>).map((t) => (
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

        {sending && (
          <div className="flex items-center gap-2 text-xs text-indigo-300">
            <span className="h-2 w-2 animate-ping rounded-full bg-indigo-400" />
            {mode === "assign_task"
              ? "Office team running pipeline (SSE -> SE -> Gates -> QA -> Tech Lead)..."
              : mode === "debug"
                ? "Debugger compressing logs and checking DB/env drift..."
                : "Thinking with full project context..."}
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
          <div className="flex items-center gap-1.5">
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
              label="Assign Task (No Commit)"
            />
          </div>

          <label className="flex cursor-pointer items-center gap-1.5 text-[11px] text-slate-400 hover:text-slate-200">
            <input
              type="checkbox"
              checked={requirePrivate}
              onChange={(e) => setRequirePrivate(e.target.checked)}
              className="rounded border-slate-700 bg-slate-950"
            />
            <Lock className="h-3 w-3" /> Private Providers Only
          </label>
        </div>

        {mode === "debug" && (
          <textarea
            value={rawLogs}
            onChange={(e) => setRawLogs(e.target.value)}
            rows={3}
            placeholder="Optional: Paste raw error logs / stack trace / Prisma or DB migration error here (auto-compressed for 0 tokens first)..."
            className="mb-2 w-full rounded-lg border border-amber-500/30 bg-slate-950 px-3 py-2 font-mono text-xs text-amber-100 placeholder-slate-500 focus:border-amber-400 focus:outline-none"
          />
        )}

        <div className="flex items-end gap-2">
          <textarea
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
              mode === "chat"
                ? `Ask anything about ${project.name}, plan features, or discuss code...`
                : mode === "debug"
                  ? "Describe the live bug or DB sync issue..."
                  : "Describe the task or feature to build on an uncommitted branch..."
            }
            className="flex-1 resize-none rounded-xl border border-slate-700 bg-slate-950 px-3.5 py-2.5 text-sm text-white placeholder-slate-500 focus:border-indigo-500 focus:outline-none"
          />
          <button
            type="submit"
            disabled={sending || !input.trim()}
            className="flex h-11 items-center gap-1.5 rounded-xl bg-indigo-600 px-4 text-xs font-semibold text-white hover:bg-indigo-500 disabled:opacity-40"
          >
            <Send className="h-4 w-4" /> Send
          </button>
        </div>
      </form>
    </main>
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
