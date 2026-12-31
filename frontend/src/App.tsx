import { useCallback, useEffect, useRef, useState } from "react";
import { BookOpen, FolderOpen, GitPullRequest, ListTodo, Plug, Workflow } from "lucide-react";
import { api } from "./api";
import { ChatPanel } from "./components/ChatPanel";
import { ExtensionsPanel } from "./components/ExtensionsPanel";
import { FilesPanel } from "./components/FilesPanel";
import { GitPanel } from "./components/GitPanel";
import { Sidebar } from "./components/Sidebar";
import { SkillsPanel } from "./components/SkillsPanel";
import { TasksPanel } from "./components/TasksPanel";
import { WorkflowCanvas } from "./components/WorkflowCanvas";
import type {
  AgentEvent,
  ChatMessage,
  ProModelsInfo,
  ProviderStatusResponse,
  RewindResult,
  RouterSettings,
  TaskItem,
  UploadedAttachment,
  WorkflowItem,
  WorkspaceState,
} from "./types";

export function App() {
  const [workspace, setWorkspace] = useState<WorkspaceState | null>(null);
  const [selectedProjectId, setSelectedProjectId] = useState<number | null>(null);
  const [providerStatus, setProviderStatus] = useState<ProviderStatusResponse | null>(null);
  const [proModels, setProModels] = useState<ProModelsInfo | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [tasks, setTasks] = useState<TaskItem[]>([]);
  const [workflows, setWorkflows] = useState<WorkflowItem[]>([]);
  const [events, setEvents] = useState<AgentEvent[]>([]);
  const [streamingText, setStreamingText] = useState("");
  const [wsConnected, setWsConnected] = useState(false);
  const [sending, setSending] = useState(false);
  const [executingWorkflowId, setExecutingWorkflowId] = useState<number | null>(null);
  const [showRightPanel, setShowRightPanel] = useState(true);
  const [rightTab, setRightTab] = useState<"flow" | "files" | "tasks" | "git" | "tools" | "skills">(
    "flow"
  );
  const [toast, setToast] = useState<{ msg: string; isError: boolean } | null>(null);

  const selectedProjectIdRef = useRef<number | null>(null);
  selectedProjectIdRef.current = selectedProjectId;

  const notify = useCallback((msg: string, isError = false) => {
    setToast({ msg, isError });
    window.setTimeout(() => setToast(null), 5000);
  }, []);

  const refreshCore = useCallback(async () => {
    try {
      const [ws, prov, evs] = await Promise.all([
        api.getWorkspace(),
        api.getProviders(),
        api.getEvents(40),
      ]);
      setWorkspace(ws);
      setProviderStatus(prov);
      setEvents(evs);
      setSelectedProjectId((prev) => {
        if (prev && ws.registered_projects.some((p) => p.id === prev)) return prev;
        return ws.registered_projects[0]?.id ?? null;
      });
    } catch (err) {
      notify(String(err), true);
    }
  }, [notify]);

  const refreshProjectData = useCallback(
    async (projectId: number | null) => {
      if (!projectId) {
        setMessages([]);
        setTasks([]);
        setWorkflows([]);
        return;
      }
      try {
        const [chat, taskList, wfList] = await Promise.all([
          api.getChat(projectId),
          api.getTasks(projectId),
          api.listWorkflows(projectId),
        ]);
        setMessages(chat);
        setTasks(taskList);
        setWorkflows(wfList);
      } catch (err) {
        notify(String(err), true);
      }
    },
    [notify]
  );

  useEffect(() => {
    void refreshCore();
    api.getProModels().then(setProModels).catch(() => {});
  }, [refreshCore]);

  useEffect(() => {
    setStreamingText("");
    void refreshProjectData(selectedProjectId);
  }, [selectedProjectId, refreshProjectData]);

  // Live WebSocket subscription for Dynamic Workflows, Live Token Streaming & Native Agent Stream
  useEffect(() => {
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(`${proto}//${window.location.host}/ws/events`);
    ws.onopen = () => setWsConnected(true);
    ws.onclose = () => setWsConnected(false);
    ws.onmessage = (ev) => {
      try {
        const data = JSON.parse(ev.data);
        if (data.type === "snapshot" && Array.isArray(data.events)) {
          setEvents(data.events);
        } else if (data.type === "agent_event" && data.event) {
          setEvents((prev) => [data.event as AgentEvent, ...prev].slice(0, 80));
        } else if (data.type === "stream_chunk" && typeof data.delta === "string") {
          if (data.project_id === selectedProjectIdRef.current) {
            setStreamingText((prev) => (prev + data.delta).slice(-12000));
          }
        } else if (data.type === "workflow_update" && data.workflow) {
          const incoming = data.workflow as WorkflowItem;
          setWorkflows((prev) => {
            const exists = prev.some((w) => w.id === incoming.id);
            if (exists) {
              return prev.map((w) => (w.id === incoming.id ? incoming : w));
            }
            return [incoming, ...prev];
          });
        }
      } catch {
        // ignore malformed frames
      }
    };
    return () => ws.close();
  }, []);

  const selectedProject =
    workspace?.registered_projects.find((p) => p.id === selectedProjectId) || null;

  const handleIndexProject = async (projectId: number) => {
    try {
      const res = await api.indexProject(projectId);
      await refreshCore();
      notify(`Scanned ${res.repos_count} repo(s) and updated cached context for this root.`);
    } catch (err) {
      notify(String(err), true);
    }
  };

  const handleCreateProject = async (
    name: string,
    rootPath: string,
    description: string,
    autoCreateFolder: boolean
  ) => {
    try {
      const created = await api.createWorkspaceProject(
        name,
        rootPath,
        description,
        autoCreateFolder
      );
      await refreshCore();
      setSelectedProjectId(created.id);
      notify(
        autoCreateFolder
          ? `Created '${created.name}' with auto-managed output folder.`
          : `Created project '${created.name}' and scanned its root context.`
      );
    } catch (err) {
      notify(String(err), true);
    }
  };

  const handleCreateQuickChat = async (title?: string) => {
    try {
      const created = await api.createQuickChat(title || "");
      await refreshCore();
      setSelectedProjectId(created.id);
      notify(`Started '${created.name}' with automatic output storage.`);
    } catch (err) {
      notify(String(err), true);
    }
  };

  const handleRenameProject = async (projectId: number, newName: string) => {
    try {
      await api.renameProject(projectId, newName);
      await refreshCore();
      notify(`Renamed to '${newName}'.`);
    } catch (err) {
      notify(String(err), true);
    }
  };

  const handleDeleteProject = async (projectId: number, deleteManagedFiles: boolean) => {
    try {
      const res = await api.deleteProject(projectId, deleteManagedFiles);
      await refreshCore();
      notify(
        res.removed_managed_folder
          ? "Deleted along with its auto-managed output folder."
          : "Deleted from CRaSS (files on disk untouched)."
      );
    } catch (err) {
      notify(String(err), true);
    }
  };

  const handleOpenFolder = async () => {
    if (!selectedProjectId) return;
    try {
      const res = await api.openProjectFolder(selectedProjectId);
      notify(`Opened folder: ${res.path}`);
    } catch (err) {
      notify(String(err), true);
    }
  };

  const handleClearChat = async () => {
    if (!selectedProjectId) return;
    try {
      const res = await api.clearChatHistory(selectedProjectId);
      await refreshProjectData(selectedProjectId);
      notify(`Cleared ${res.deleted_messages} chat message(s).`);
    } catch (err) {
      notify(String(err), true);
    }
  };

  const handleStopAgent = async () => {
    if (!selectedProjectId) return;
    try {
      const res = await api.stopAgent(selectedProjectId);
      setStreamingText("");
      notify(`Stopped active run (${res.killed_processes} process terminated).`);
    } catch (err) {
      notify(String(err), true);
    }
  };

  const handleToggleSetting = async (patch: Partial<RouterSettings>) => {
    try {
      await api.updateRouterSettings(patch);
      const [prov, models] = await Promise.all([api.getProviders(), api.getProModels()]);
      setProviderStatus(prov);
      setProModels(models);
    } catch (err) {
      notify(String(err), true);
    }
  };

  const handleSendChat = async (
    message: string,
    mode: "chat" | "debug" | "assign_task" | "plan_workflow",
    rawLogs: string,
    requirePrivate: boolean,
    attachments: UploadedAttachment[],
    modelOverride?: string
  ) => {
    if (!selectedProjectId) return;
    setSending(true);
    setStreamingText("");
    if (mode === "assign_task" || mode === "plan_workflow") {
      setShowRightPanel(true);
      setRightTab("flow");
    }
    try {
      await api.sendChat(
        selectedProjectId,
        message,
        mode,
        rawLogs,
        requirePrivate,
        attachments,
        modelOverride
      );
      await Promise.all([refreshProjectData(selectedProjectId), refreshCore()]);
      if (mode === "plan_workflow") {
        notify("Dynamic workflow planned! Review stages & click Confirm & Execute.");
      } else if (mode === "assign_task") {
        setRightTab("tasks");
        notify("Task finished. Inspect uncommitted changes in VS Code!");
      }
    } catch (err) {
      notify(String(err), true);
    } finally {
      setSending(false);
      setStreamingText("");
    }
  };

  const handleRewindChat = async (messageId: number): Promise<RewindResult | null> => {
    if (!selectedProjectId) return null;
    try {
      const res = await api.rewindChat(selectedProjectId, messageId);
      await Promise.all([refreshProjectData(selectedProjectId), refreshCore()]);
      notify(res.message);
      return res;
    } catch (err) {
      notify(String(err), true);
      return null;
    }
  };

  const handleExecuteWorkflow = async (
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
  ) => {
    setExecutingWorkflowId(workflowId);
    setStreamingText("");
    setShowRightPanel(true);
    setRightTab("flow");
    try {
      const res = await api.executeWorkflow(workflowId, options);
      await Promise.all([refreshProjectData(selectedProjectId), refreshCore()]);
      notify(
        `Workflow #${workflowId} finished (${res.workflow.status}). ${res.written_files.length} file(s) ready for review.`
      );
    } catch (err) {
      notify(String(err), true);
    } finally {
      setExecutingWorkflowId(null);
      setStreamingText("");
    }
  };

  return (
    <div className="flex h-screen w-screen overflow-hidden bg-slate-950 text-slate-100">
      <Sidebar
        workspace={workspace}
        selectedProjectId={selectedProjectId}
        providerStatus={providerStatus}
        onSelectProject={setSelectedProjectId}
        onIndexProject={handleIndexProject}
        onCreateProject={handleCreateProject}
        onCreateQuickChat={handleCreateQuickChat}
        onRenameProject={handleRenameProject}
        onDeleteProject={handleDeleteProject}
        onToggleSetting={handleToggleSetting}
        onRefresh={() => {
          void refreshCore();
          void refreshProjectData(selectedProjectId);
          api.getProModels().then(setProModels).catch(() => {});
        }}
      />

      <ChatPanel
        project={selectedProject}
        messages={messages}
        workflows={workflows}
        proModels={proModels}
        streamingText={streamingText}
        sending={sending}
        executingWorkflowId={executingWorkflowId}
        showRightPanel={showRightPanel}
        onToggleRightPanel={() => setShowRightPanel((s) => !s)}
        onOpenFolder={handleOpenFolder}
        onClearChat={handleClearChat}
        onStopAgent={handleStopAgent}
        onNotify={notify}
        onSend={handleSendChat}
        onRewindChat={handleRewindChat}
        onExecuteWorkflow={handleExecuteWorkflow}
      />

      {showRightPanel && (
        <section className="flex h-full w-[430px] shrink-0 flex-col border-l border-slate-800 bg-slate-900/70">
          {/* Embedded Control Plane Tabs */}
          <div className="flex gap-0.5 border-b border-slate-800 p-1.5">
            <TabButton
              active={rightTab === "flow"}
              onClick={() => setRightTab("flow")}
              icon={<Workflow className="h-3.5 w-3.5" />}
              label="Flow"
            />
            <TabButton
              active={rightTab === "files"}
              onClick={() => setRightTab("files")}
              icon={<FolderOpen className="h-3.5 w-3.5" />}
              label="Files"
            />
            <TabButton
              active={rightTab === "tasks"}
              onClick={() => setRightTab("tasks")}
              icon={<ListTodo className="h-3.5 w-3.5" />}
              label={`Tasks`}
            />
            <TabButton
              active={rightTab === "git"}
              onClick={() => setRightTab("git")}
              icon={<GitPullRequest className="h-3.5 w-3.5" />}
              label="Git"
            />
            <TabButton
              active={rightTab === "tools"}
              onClick={() => setRightTab("tools")}
              icon={<Plug className="h-3.5 w-3.5" />}
              label="Tools"
            />
            <TabButton
              active={rightTab === "skills"}
              onClick={() => setRightTab("skills")}
              icon={<BookOpen className="h-3.5 w-3.5" />}
              label="Skills"
            />
          </div>

          <div className="min-h-0 flex-1 overflow-hidden p-3">
            {rightTab === "flow" && (
              <WorkflowCanvas
                workflows={workflows}
                events={events}
                wsConnected={wsConnected}
                onRefresh={async () => {
                  await refreshProjectData(selectedProjectId);
                  await refreshCore();
                }}
                onNotify={notify}
              />
            )}
            {rightTab === "files" && (
              <FilesPanel project={selectedProject} onNotify={notify} />
            )}
            {rightTab === "tasks" && (
              <TasksPanel
                project={selectedProject}
                tasks={tasks}
                onRefresh={async () => {
                  await refreshProjectData(selectedProjectId);
                  await refreshCore();
                }}
                onNotify={notify}
              />
            )}
            {rightTab === "git" && (
              <GitPanel
                project={selectedProject}
                onTaskCreated={async () => {
                  await refreshProjectData(selectedProjectId);
                  setRightTab("tasks");
                }}
                onNotify={notify}
              />
            )}
            {rightTab === "tools" && <ExtensionsPanel onNotify={notify} />}
            {rightTab === "skills" && (
              <SkillsPanel project={selectedProject} onNotify={notify} />
            )}
          </div>
        </section>
      )}

      {toast && (
        <div
          className={`fixed bottom-4 right-4 z-50 max-w-md rounded-xl border px-4 py-2.5 text-xs font-medium shadow-xl ${
            toast.isError
              ? "border-rose-500/50 bg-rose-950/95 text-rose-200"
              : "border-emerald-500/50 bg-slate-900/95 text-emerald-200"
          }`}
        >
          {toast.msg}
        </div>
      )}
    </div>
  );
}

function TabButton({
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
      className={`flex flex-1 items-center justify-center gap-1 rounded-lg px-1 py-1.5 text-[10.5px] font-medium transition ${
        active
          ? "bg-indigo-600/25 text-indigo-200 ring-1 ring-indigo-500/40"
          : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
      }`}
    >
      {icon} {label}
    </button>
  );
}

export default App;
