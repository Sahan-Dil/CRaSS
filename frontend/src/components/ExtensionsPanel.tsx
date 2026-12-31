import { useEffect, useState } from "react";
import { Plug, Plus, RefreshCw, Trash2, Wrench } from "lucide-react";
import { api } from "../api";
import type { ExtensionsOverview } from "../types";

interface ExtensionsPanelProps {
  onNotify: (msg: string, isError?: boolean) => void;
}

export function ExtensionsPanel({ onNotify }: ExtensionsPanelProps) {
  const [data, setData] = useState<ExtensionsOverview | null>(null);
  const [loading, setLoading] = useState(false);

  const [targetCli, setTargetCli] = useState<"agy" | "claude">("agy");
  const [mcpName, setMcpName] = useState("");
  const [transport, setTransport] = useState<"stdio" | "http" | "sse">("stdio");
  const [cmdOrUrl, setCmdOrUrl] = useState("");
  const [argsText, setArgsText] = useState("");
  const [adding, setAdding] = useState(false);

  const load = async () => {
    setLoading(true);
    try {
      setData(await api.getExtensions());
    } catch (err) {
      onNotify(String(err), true);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
  }, []);

  const handleAddMCP = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!mcpName.trim() || !cmdOrUrl.trim()) return;
    setAdding(true);
    try {
      const parsedArgs = argsText
        .trim()
        .split(/\s+/)
        .filter(Boolean);
      await api.addMCPServer({
        target_cli: targetCli,
        name: mcpName.trim(),
        command_or_url: cmdOrUrl.trim(),
        args: parsedArgs,
        transport,
      });
      setMcpName("");
      setCmdOrUrl("");
      setArgsText("");
      await load();
      onNotify(`Connected MCP '${mcpName}' to ${targetCli}.`);
    } catch (err) {
      onNotify(String(err), true);
    } finally {
      setAdding(false);
    }
  };

  const handleRemoveMCP = async (cli: "agy" | "claude") => {
    const name = window.prompt(`Enter MCP server name to remove from ${cli}:`);
    if (!name?.trim()) return;
    try {
      await api.removeMCPServer(cli, name.trim());
      await load();
      onNotify(`Removed MCP '${name.trim()}' from ${cli}.`);
    } catch (err) {
      onNotify(String(err), true);
    }
  };

  return (
    <div className="flex h-full flex-col gap-3 overflow-y-auto pr-1 text-xs">
      <div className="flex items-center justify-between">
        <p className="flex items-center gap-1.5 font-medium text-slate-200">
          <Plug className="h-3.5 w-3.5 text-indigo-400" />
          MCP Extensions & Local Engines
        </p>
        <button
          type="button"
          onClick={() => void load()}
          disabled={loading}
          className="rounded border border-slate-800 bg-slate-950 p-1 text-slate-400 hover:text-white"
          title="Refresh tools & MCPs"
        >
          <RefreshCw className={`h-3 w-3 ${loading ? "animate-spin" : ""}`} />
        </button>
      </div>

      {/* Connect New MCP Server */}
      <form
        onSubmit={handleAddMCP}
        className="space-y-1.5 rounded-xl border border-slate-800 bg-slate-950 p-2.5"
      >
        <p className="flex items-center gap-1 text-[11px] font-medium text-indigo-300">
          <Plus className="h-3 w-3" /> Connect MCP Server (GitHub, Blender, DB, Media, etc.)
        </p>
        <div className="grid grid-cols-2 gap-1.5">
          <select
            value={targetCli}
            onChange={(e) => setTargetCli(e.target.value as "agy" | "claude")}
            className="rounded border border-slate-800 bg-slate-900 px-2 py-1 text-[11px] text-white"
          >
            <option value="agy">Antigravity (agy)</option>
            <option value="claude">Claude Code (claude)</option>
          </select>
          <select
            value={transport}
            onChange={(e) => setTransport(e.target.value as "stdio" | "http" | "sse")}
            className="rounded border border-slate-800 bg-slate-900 px-2 py-1 text-[11px] text-white"
          >
            <option value="stdio">stdio (npx/uvx)</option>
            <option value="http">HTTP URL</option>
            <option value="sse">SSE URL</option>
          </select>
        </div>
        <input
          value={mcpName}
          onChange={(e) => setMcpName(e.target.value)}
          placeholder="Server name (e.g. playwright, blender, postgres)"
          className="w-full rounded border border-slate-800 bg-slate-900 px-2 py-1 text-[11px] text-white"
        />
        <input
          value={cmdOrUrl}
          onChange={(e) => setCmdOrUrl(e.target.value)}
          placeholder={transport === "stdio" ? "Command (e.g. npx or uvx)" : "https://..."}
          className="w-full rounded border border-slate-800 bg-slate-900 px-2 py-1 text-[11px] text-white"
        />
        {transport === "stdio" && (
          <input
            value={argsText}
            onChange={(e) => setArgsText(e.target.value)}
            placeholder="Args (e.g. -y @playwright/mcp@latest)"
            className="w-full rounded border border-slate-800 bg-slate-900 px-2 py-1 text-[11px] text-slate-200"
          />
        )}
        <button
          type="submit"
          disabled={adding || !mcpName.trim() || !cmdOrUrl.trim()}
          className="w-full rounded bg-indigo-600 py-1 text-[11px] font-medium text-white hover:bg-indigo-500 disabled:opacity-40"
        >
          {adding ? "Connecting..." : `Connect to ${targetCli}`}
        </button>
      </form>

      {/* Pro CLI MCPs & Plugins Status */}
      {data && (
        <div className="space-y-2">
          {(["agy", "claude"] as const).map((cliKey) => {
            const info = data.cli_extensions[cliKey];
            return (
              <div
                key={cliKey}
                className="rounded-xl border border-slate-800 bg-slate-950 p-2.5"
              >
                <div className="flex items-center justify-between">
                  <span className="font-semibold uppercase text-slate-200">
                    {cliKey === "agy" ? "Antigravity CLI (agy)" : "Claude Code CLI (claude)"}
                  </span>
                  <div className="flex items-center gap-1.5">
                    <span
                      className={`rounded px-1.5 py-0.5 text-[9.5px] font-medium ${
                        info.installed
                          ? "bg-emerald-500/20 text-emerald-300"
                          : "bg-slate-800 text-slate-500"
                      }`}
                    >
                      {info.installed ? "Installed" : "Not Found"}
                    </span>
                    {info.installed && (
                      <button
                        type="button"
                        onClick={() => void handleRemoveMCP(cliKey)}
                        className="rounded p-0.5 text-slate-500 hover:text-rose-300"
                        title={`Remove MCP from ${cliKey}`}
                      >
                        <Trash2 className="h-3 w-3" />
                      </button>
                    )}
                  </div>
                </div>
                <pre className="mt-1.5 max-h-24 overflow-y-auto whitespace-pre-wrap rounded bg-slate-900 p-2 font-mono text-[10px] text-slate-300">
                  {info.mcp_raw || "No MCP servers listed."}
                </pre>
                {info.plugins_raw && (
                  <details className="mt-1 text-[10px] text-slate-400">
                    <summary className="cursor-pointer text-indigo-300">
                      Installed Plugins
                    </summary>
                    <pre className="mt-1 max-h-24 overflow-y-auto whitespace-pre-wrap rounded bg-slate-900 p-1.5 font-mono text-[9.5px] text-slate-300">
                      {info.plugins_raw}
                    </pre>
                  </details>
                )}
              </div>
            );
          })}
        </div>
      )}

      {/* Local Domain Tools Detected on PC */}
      <div className="rounded-xl border border-slate-800 bg-slate-950 p-2.5">
        <p className="mb-2 flex items-center gap-1 text-[11px] font-medium text-slate-300">
          <Wrench className="h-3 w-3 text-amber-400" />
          Local Engines (Dev, Video, Photo, Audio, Game)
        </p>
        <div className="grid grid-cols-2 gap-1.5">
          {(data?.local_tools || []).map((t) => (
            <div
              key={t.name}
              className={`rounded-lg border px-2 py-1.5 ${
                t.installed
                  ? "border-emerald-500/30 bg-emerald-500/5"
                  : "border-slate-800/70 bg-slate-900/40 opacity-60"
              }`}
              title={t.path || t.description}
            >
              <div className="flex items-center justify-between">
                <span className="font-mono text-[10.5px] font-semibold text-white">
                  {t.name}
                </span>
                <span
                  className={`h-1.5 w-1.5 rounded-full ${
                    t.installed ? "bg-emerald-400" : "bg-slate-600"
                  }`}
                />
              </div>
              <p className="truncate text-[9px] text-slate-400">{t.category}</p>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
