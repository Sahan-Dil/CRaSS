import { useCallback, useEffect, useState } from "react";
import { BookOpen, Building2, GitPullRequest, ListTodo } from "lucide-react";
import { api } from "./api";
import { ChatPanel } from "./components/ChatPanel";
import { GitPanel } from "./components/GitPanel";
import { OfficeFloorplan } from "./components/OfficeFloorplan";
import { Sidebar } from "./components/Sidebar";
import { SkillsPanel } from "./components/SkillsPanel";
import { TasksPanel } from "./components/TasksPanel";
import type {
  AgentEvent,
  ChatMessage,
  ProviderStatusResponse,
  RouterSettings,
  TaskItem,
  WorkspaceState,
} from "./types";

export function App() {
  const [workspace, setWorkspace] = useState<WorkspaceState | null>(null);
  const [selectedProjectId, setSelectedProjectId] = useState<number | null>(null);
  const [providerStatus, setProviderStatus] = useState<ProviderStatusResponse | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [tasks, setTasks] = useState<TaskItem[]>([]);
  const [events, setEvents] = useState<AgentEvent[]>([]);
  const [wsConnected, setWsConnected] = useState(false);
  const [sending, setSending] = useState(false);
  const [showRightPanel, setShowRightPanel] = useState(true);
  const [rightTab, setRightTab] = useState<"office" | "tasks" | "git" | "skills">("office");
  const [toast, setToast] = useState<{ msg: string; isError: boolean } | null>(null);

  const notify = useCallback((msg: string, isError = false) => {
    setToast({ msg, isError });
    window.setTimeout(() => setToast(null), 4500);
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

  const refreshProjectData = useCallback(async (projectId: number | null) => {
    if (!projectId) {
      setMessages([]);
      setTasks([]);
      return;
    }
    try {
      const [chat, taskList] = await Promise.all([
        api.getChat(projectId),
        api.getTasks(projectId),
      ]);
      setMessages(chat);
      setTasks(taskList);
    } catch (err) {
      notify(String(err), true);
    }
  }, [notify]);

  useEffect(() => {
    void refreshCore();
  }, [refreshCore]);

  useEffect(() => {
    void refreshProjectData(selectedProjectId);
  }, [selectedProjectId, refreshProjectData]);

  // Live WebSocket subscription for the Virtual Office Floorplan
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
          setEvents((prev) => [data.event as AgentEvent, ...prev].slice(0, 60));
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

  const handleCreateProject = async (name: string, rootPath: string, description: string) => {
    try {
      const created = await api.createWorkspaceProject(name, rootPath, description);
      await refreshCore();
      setSelectedProjectId(created.id);
      notify(`Created project '${created.name}' and scanned its root context.`);
    } catch (err) {
      notify(String(err), true);
    }
  };

  const handleDeleteProject = async (projectId: number) => {
    try {
      await api.deleteProject(projectId);
      await refreshCore();
      notify("Project deleted from CRaSS (local files untouched).");
    } catch (err) {
      notify(String(err), true);
    }
  };

  const handleToggleSetting = async (patch: Partial<RouterSettings>) => {
    try {
      await api.updateRouterSettings(patch);
      const prov = await api.getProviders();
      setProviderStatus(prov);
    } catch (err) {
      notify(String(err), true);
    }
  };

  const handleSendChat = async (
    message: string,
    mode: "chat" | "debug" | "assign_task",
    rawLogs: string,
    requirePrivate: boolean
  ) => {
    if (!selectedProjectId) return;
    setSending(true);
    if (mode === "assign_task") {
      setShowRightPanel(true);
      setRightTab("office");
    }
    try {
      await api.sendChat(selectedProjectId, message, mode, rawLogs, requirePrivate);
      await Promise.all([refreshProjectData(selectedProjectId), refreshCore()]);
      if (mode === "assign_task") {
        setRightTab("tasks");
        notify("Task finished pipeline. Inspect uncommitted branch in VS Code!");
      }
    } catch (err) {
      notify(String(err), true);
    } finally {
      setSending(false);
    }
  };

  const handleRollbackTask = async (taskId: number) => {
    try {
      const res = await api.rollbackTask(taskId);
      await Promise.all([refreshProjectData(selectedProjectId), refreshCore()]);
      notify(res.message);
    } catch (err) {
      notify(String(err), true);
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
        onDeleteProject={handleDeleteProject}
        onToggleSetting={handleToggleSetting}
        onRefresh={() => {
          void refreshCore();
          void refreshProjectData(selectedProjectId);
        }}
      />

      <ChatPanel
        project={selectedProject}
        messages={messages}
        sending={sending}
        showRightPanel={showRightPanel}
        onToggleRightPanel={() => setShowRightPanel((s) => !s)}
        onSend={handleSendChat}
        onRollbackTask={handleRollbackTask}
      />

      {showRightPanel && (
        <section className="flex h-full w-96 shrink-0 flex-col border-l border-slate-800 bg-slate-900/70">
          {/* Embedded Dashboard Tabs */}
          <div className="flex border-b border-slate-800 p-2">
            <TabButton
              active={rightTab === "office"}
              onClick={() => setRightTab("office")}
              icon={<Building2 className="h-3.5 w-3.5" />}
              label="Floor"
            />
            <TabButton
              active={rightTab === "tasks"}
              onClick={() => setRightTab("tasks")}
              icon={<ListTodo className="h-3.5 w-3.5" />}
              label={`Tasks (${tasks.length})`}
            />
            <TabButton
              active={rightTab === "git"}
              onClick={() => setRightTab("git")}
              icon={<GitPullRequest className="h-3.5 w-3.5" />}
              label="Git/PR"
            />
            <TabButton
              active={rightTab === "skills"}
              onClick={() => setRightTab("skills")}
              icon={<BookOpen className="h-3.5 w-3.5" />}
              label="Skills"
            />
          </div>

          <div className="min-h-0 flex-1 overflow-hidden p-3">
            {rightTab === "office" && (
              <OfficeFloorplan events={events} wsConnected={wsConnected} />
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
      className={`flex flex-1 items-center justify-center gap-1.5 rounded-lg py-1.5 text-xs font-medium transition ${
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
