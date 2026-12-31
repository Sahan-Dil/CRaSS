import { useEffect, useRef, useState } from "react";
import {
  Copy,
  Download,
  FileCode2,
  FileImage,
  FileText,
  Film,
  FolderOpen,
  Music,
  RefreshCw,
  Search,
  Trash2,
  Upload,
} from "lucide-react";
import { api } from "../api";
import type { Project, ProjectFileEntry } from "../types";

interface FilesPanelProps {
  project: Project | null;
  onNotify: (msg: string, isError?: boolean) => void;
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function FilesPanel({ project, onNotify }: FilesPanelProps) {
  const [files, setFiles] = useState<ProjectFileEntry[]>([]);
  const [loading, setLoading] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState<ProjectFileEntry | null>(null);
  const [textPreview, setTextPreview] = useState<string>("");
  const [loadingText, setLoadingText] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const loadFiles = async () => {
    if (!project) {
      setFiles([]);
      setSelected(null);
      return;
    }
    setLoading(true);
    try {
      const res = await api.listProjectTree(project.id);
      setFiles(res.files);
      if (selected && !res.files.some((f) => f.rel_path === selected.rel_path)) {
        setSelected(null);
      }
    } catch (err) {
      onNotify(String(err), true);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    setSelected(null);
    setTextPreview("");
    void loadFiles();
  }, [project?.id]);

  useEffect(() => {
    if (!project || !selected || selected.media_type !== "text") {
      setTextPreview("");
      return;
    }
    setLoadingText(true);
    api
      .readProjectFileText(project.id, selected.rel_path)
      .then((res) => setTextPreview(res.content))
      .catch(() => setTextPreview("(Unable to preview file)"))
      .finally(() => setLoadingText(false));
  }, [project?.id, selected?.rel_path]);

  if (!project) {
    return (
      <div className="p-4 text-center text-xs text-slate-500">
        Select a project or chat to browse its files & generated artifacts.
      </div>
    );
  }

  const filtered = files.filter((f) =>
    f.rel_path.toLowerCase().includes(query.trim().toLowerCase())
  );

  const fileUrl = (relPath: string) =>
    `/api/projects/${project.id}/files/${relPath
      .split("/")
      .map(encodeURIComponent)
      .join("/")}`;

  const handleUploadChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const picked = Array.from(e.target.files || []);
    if (picked.length === 0) return;
    setUploading(true);
    try {
      for (const f of picked) {
        await api.uploadProjectFile(project.id, f);
      }
      await loadFiles();
      onNotify(`Uploaded ${picked.length} file(s) into _uploads/.`);
    } catch (err) {
      onNotify(String(err), true);
    } finally {
      setUploading(false);
      e.target.value = "";
    }
  };

  const handleDelete = async (entry: ProjectFileEntry) => {
    if (!window.confirm(`Delete "${entry.rel_path}"?`)) return;
    try {
      await api.deleteProjectFile(project.id, entry.rel_path);
      if (selected?.rel_path === entry.rel_path) setSelected(null);
      await loadFiles();
      onNotify(`Deleted ${entry.filename}.`);
    } catch (err) {
      onNotify(String(err), true);
    }
  };

  const canDelete = (entry: ProjectFileEntry) => {
    if (project.is_managed_workspace) return true;
    const top = entry.rel_path.split("/")[0]?.toLowerCase();
    return top === "_uploads" || top === "outputs" || top === "prompts";
  };

  return (
    <div className="flex h-full flex-col gap-2 text-xs">
      <div className="flex items-center justify-between gap-1.5">
        <span className="font-medium text-slate-200">
          Files & Artifacts ({files.length})
        </span>
        <div className="flex items-center gap-1">
          <input
            ref={fileInputRef}
            type="file"
            multiple
            onChange={(e) => void handleUploadChange(e)}
            className="hidden"
          />
          <button
            type="button"
            disabled={uploading}
            onClick={() => fileInputRef.current?.click()}
            className="flex items-center gap-1 rounded bg-indigo-600/90 px-2 py-1 text-[10.5px] font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
          >
            <Upload className="h-3 w-3" /> {uploading ? "..." : "Upload"}
          </button>
          <button
            type="button"
            onClick={() => void api.openProjectFolder(project.id)}
            className="rounded border border-slate-800 bg-slate-950 p-1 text-slate-400 hover:text-emerald-300"
            title="Open folder in Explorer"
          >
            <FolderOpen className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            onClick={() => void loadFiles()}
            className="rounded border border-slate-800 bg-slate-950 p-1 text-slate-400 hover:text-white"
            title="Refresh files"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
          </button>
        </div>
      </div>

      {/* Filter */}
      <div className="relative">
        <Search className="pointer-events-none absolute left-2 top-2 h-3.5 w-3.5 text-slate-500" />
        <input
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Filter outputs, uploads, scripts..."
          className="w-full rounded-lg border border-slate-800 bg-slate-950 py-1.5 pl-7 pr-2 text-[11px] text-white placeholder-slate-500 focus:border-indigo-500 focus:outline-none"
        />
      </div>

      {/* Selected Artifact Preview */}
      {selected && (
        <div className="rounded-xl border border-indigo-500/40 bg-slate-950 p-2.5">
          <div className="mb-1.5 flex items-center justify-between gap-2">
            <span className="truncate font-mono text-[10.5px] font-semibold text-indigo-200">
              {selected.rel_path}
            </span>
            <div className="flex shrink-0 items-center gap-1">
              {selected.media_type === "text" && (
                <button
                  type="button"
                  onClick={() => {
                    void navigator.clipboard.writeText(textPreview);
                    onNotify("Copied file content.");
                  }}
                  className="rounded bg-slate-800 p-1 text-slate-300 hover:text-white"
                  title="Copy content"
                >
                  <Copy className="h-3 w-3" />
                </button>
              )}
              <a
                href={fileUrl(selected.rel_path)}
                download={selected.filename}
                className="rounded bg-slate-800 p-1 text-slate-300 hover:text-emerald-300"
                title="Download"
              >
                <Download className="h-3 w-3" />
              </a>
              {canDelete(selected) && (
                <button
                  type="button"
                  onClick={() => void handleDelete(selected)}
                  className="rounded bg-slate-800 p-1 text-slate-400 hover:text-rose-300"
                  title="Delete file"
                >
                  <Trash2 className="h-3 w-3" />
                </button>
              )}
            </div>
          </div>

          {selected.media_type === "image" && (
            <a href={fileUrl(selected.rel_path)} target="_blank" rel="noreferrer">
              <img
                src={fileUrl(selected.rel_path)}
                alt={selected.filename}
                className="max-h-56 w-full rounded-lg bg-slate-900 object-contain"
              />
            </a>
          )}
          {selected.media_type === "video" && (
            <video
              src={fileUrl(selected.rel_path)}
              controls
              className="max-h-56 w-full rounded-lg bg-black"
            />
          )}
          {selected.media_type === "audio" && (
            <audio src={fileUrl(selected.rel_path)} controls className="w-full" />
          )}
          {selected.media_type === "text" && (
            <pre className="max-h-48 overflow-auto whitespace-pre-wrap rounded-lg bg-slate-900 p-2 font-mono text-[10px] text-slate-200">
              {loadingText ? "Loading preview..." : textPreview}
            </pre>
          )}
          {selected.media_type === "file" && (
            <p className="text-[10.5px] text-slate-400">
              Binary file ({formatBytes(selected.size_bytes)}). Click Download to save.
            </p>
          )}
        </div>
      )}

      {/* File List */}
      <div className="flex-1 space-y-1 overflow-y-auto pr-0.5">
        {filtered.map((f) => {
          const active = selected?.rel_path === f.rel_path;
          return (
            <button
              key={f.rel_path}
              type="button"
              onClick={() => setSelected(f)}
              className={`flex w-full items-center justify-between gap-2 rounded-lg border px-2 py-1.5 text-left transition ${
                active
                  ? "border-indigo-500/60 bg-indigo-600/20 text-white"
                  : "border-slate-800/70 bg-slate-950/60 text-slate-300 hover:border-slate-700"
              }`}
            >
              <div className="flex min-w-0 items-center gap-1.5">
                {f.media_type === "image" ? (
                  <FileImage className="h-3.5 w-3.5 shrink-0 text-emerald-400" />
                ) : f.media_type === "video" ? (
                  <Film className="h-3.5 w-3.5 shrink-0 text-fuchsia-400" />
                ) : f.media_type === "audio" ? (
                  <Music className="h-3.5 w-3.5 shrink-0 text-amber-400" />
                ) : f.media_type === "text" ? (
                  <FileCode2 className="h-3.5 w-3.5 shrink-0 text-sky-400" />
                ) : (
                  <FileText className="h-3.5 w-3.5 shrink-0 text-slate-400" />
                )}
                <div className="min-w-0">
                  <p className="truncate font-mono text-[10.5px] font-medium">
                    {f.filename}
                  </p>
                  {f.folder !== "." && (
                    <p className="truncate text-[9.5px] text-slate-500">{f.folder}</p>
                  )}
                </div>
              </div>
              <span className="shrink-0 text-[9.5px] text-slate-500">
                {formatBytes(f.size_bytes)}
              </span>
            </button>
          );
        })}
        {filtered.length === 0 && (
          <p className="py-6 text-center text-[11px] text-slate-500">
            No files found yet. Upload files or run a workflow to see artifacts here.
          </p>
        )}
      </div>
    </div>
  );
}
