import { useEffect, useState } from "react";
import { BookOpen, Plus, Sparkles } from "lucide-react";
import { api } from "../api";
import type { Project, SkillSummary } from "../types";

interface SkillsPanelProps {
  project: Project | null;
  onNotify: (msg: string, isError?: boolean) => void;
}

export function SkillsPanel({ project, onNotify }: SkillsPanelProps) {
  const [sharedSkills, setSharedSkills] = useState<SkillSummary[]>([]);
  const [projectSkills, setProjectSkills] = useState<SkillSummary[]>([]);
  const [selectedName, setSelectedName] = useState<string | null>(null);
  const [selectedScope, setSelectedScope] = useState<"shared" | "project">("shared");
  const [content, setContent] = useState("");
  const [title, setTitle] = useState("");
  const [lesson, setLesson] = useState("");
  const [aiTopic, setAiTopic] = useState("");
  const [generating, setGenerating] = useState(false);

  const loadSkills = async () => {
    if (project) {
      const res = await api.listProjectSkills(project.id);
      setProjectSkills(res.project_skills);
      setSharedSkills(res.shared_skills);
      if (!selectedName && res.project_skills.length > 0) {
        setSelectedScope("project");
        setSelectedName(res.project_skills[0].name);
        setContent(res.project_skills[0].preview);
      } else if (!selectedName && res.shared_skills.length > 0) {
        setSelectedScope("shared");
        setSelectedName(res.shared_skills[0].name);
      }
    } else {
      const list = await api.listSkills();
      setSharedSkills(list);
      setProjectSkills([]);
      if (!selectedName && list.length > 0) {
        setSelectedScope("shared");
        setSelectedName(list[0].name);
      }
    }
  };

  useEffect(() => {
    void loadSkills();
  }, [project?.id]);

  useEffect(() => {
    if (!selectedName) return;
    if (selectedScope === "shared") {
      api
        .getSkill(selectedName)
        .then((res) => setContent(res.content))
        .catch(() => setContent(""));
    } else {
      const found = projectSkills.find((s) => s.name === selectedName);
      if (found) setContent(found.preview);
    }
  }, [selectedName, selectedScope, projectSkills]);

  const handleGenerateAISkill = async () => {
    if (!project) return;
    setGenerating(true);
    try {
      const res = await api.generateProjectSkill(project.id, aiTopic.trim());
      setAiTopic("");
      await loadSkills();
      setSelectedScope("project");
      setSelectedName(res.skill.name);
      setContent(res.content);
      onNotify(`AI created project skill '${res.skill.filename}' (${res.provider}).`);
    } catch (err) {
      onNotify(String(err), true);
    } finally {
      setGenerating(false);
    }
  };

  const handleAddLesson = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!title.trim() || !lesson.trim()) return;
    try {
      await api.learnSkill(
        title.trim(),
        lesson.trim(),
        project?.name || "general",
        project?.primary_stack || "generic"
      );
      setTitle("");
      setLesson("");
      setSelectedScope("shared");
      setSelectedName("learned-patterns");
      const updated = await api.getSkill("learned-patterns");
      setContent(updated.content);
      await loadSkills();
      onNotify("Saved learned skill inside main CRaSS/skills repo.");
    } catch (err) {
      onNotify(String(err), true);
    }
  };

  return (
    <div className="flex h-full flex-col text-xs">
      <p className="mb-2 flex items-center gap-1.5 font-medium text-slate-300">
        <BookOpen className="h-3.5 w-3.5 text-indigo-400" />
        Project-Wise & Shared AI Skills
      </p>

      {/* AI Auto-Generate Project Skill */}
      {project && (
        <div className="mb-2.5 space-y-1.5 rounded-xl border border-indigo-500/30 bg-indigo-950/20 p-2">
          <div className="flex gap-1.5">
            <input
              value={aiTopic}
              onChange={(e) => setAiTopic(e.target.value)}
              placeholder="Optional topic (e.g. Video Pipeline, Fineract DB)..."
              className="min-w-0 flex-1 rounded border border-slate-800 bg-slate-950 px-2 py-1 text-[11px] text-white"
            />
            <button
              type="button"
              disabled={generating}
              onClick={() => void handleGenerateAISkill()}
              className="flex shrink-0 items-center gap-1 rounded bg-indigo-600 px-2.5 py-1 text-[10.5px] font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
            >
              <Sparkles className="h-3 w-3" />
              {generating ? "Building..." : "AI Skill"}
            </button>
          </div>
        </div>
      )}

      {/* Project Skills Strip */}
      {project && (
        <div className="mb-2">
          <p className="mb-1 text-[10px] font-medium uppercase text-emerald-300">
            {project.name} Skills ({projectSkills.length})
          </p>
          <div className="flex flex-wrap gap-1">
            {projectSkills.map((s) => (
              <button
                key={`proj-${s.name}`}
                type="button"
                onClick={() => {
                  setSelectedScope("project");
                  setSelectedName(s.name);
                  setContent(s.preview);
                }}
                className={`rounded-md px-2 py-1 text-[10.5px] transition ${
                  selectedScope === "project" && selectedName === s.name
                    ? "bg-emerald-600 text-white"
                    : "bg-slate-800 text-emerald-200 hover:bg-slate-700"
                }`}
              >
                {s.name}
              </button>
            ))}
            {projectSkills.length === 0 && (
              <span className="text-[10px] text-slate-500">
                Auto-created by AI when workflows run or click AI Skill above.
              </span>
            )}
          </div>
        </div>
      )}

      {/* Shared Skills Strip */}
      <div className="mb-2">
        <p className="mb-1 text-[10px] font-medium uppercase text-slate-400">
          Shared CRaSS Skills ({sharedSkills.length})
        </p>
        <div className="flex flex-wrap gap-1">
          {sharedSkills.map((s) => (
            <button
              key={`shared-${s.name}`}
              type="button"
              onClick={() => {
                setSelectedScope("shared");
                setSelectedName(s.name);
              }}
              className={`rounded-md px-2 py-1 text-[10.5px] transition ${
                selectedScope === "shared" && selectedName === s.name
                  ? "bg-indigo-600 text-white"
                  : "bg-slate-800 text-slate-300 hover:bg-slate-700"
              }`}
            >
              {s.name}
            </button>
          ))}
        </div>
      </div>

      <pre className="flex-1 overflow-y-auto whitespace-pre-wrap rounded-xl border border-slate-800 bg-slate-950 p-3 font-mono text-[11px] text-slate-300">
        {content || "Select a skill file above."}
      </pre>

      <form
        onSubmit={handleAddLesson}
        className="mt-2.5 space-y-1.5 rounded-xl border border-slate-800 bg-slate-950 p-2.5"
      >
        <p className="flex items-center gap-1 text-[11px] font-medium text-slate-300">
          <Plus className="h-3 w-3 text-emerald-400" /> Add Shared Rule / Lesson
        </p>
        <input
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          placeholder="Short rule title..."
          className="w-full rounded border border-slate-800 bg-slate-900 px-2 py-1 text-[11px] text-white"
        />
        <input
          value={lesson}
          onChange={(e) => setLesson(e.target.value)}
          placeholder="What every project agent must follow..."
          className="w-full rounded border border-slate-800 bg-slate-900 px-2 py-1 text-[11px] text-slate-200"
        />
        <button
          type="submit"
          className="w-full rounded bg-emerald-600/90 py-1 text-[11px] font-medium text-white hover:bg-emerald-500"
        >
          Save to CRaSS/skills/learned-patterns.md
        </button>
      </form>
    </div>
  );
}
