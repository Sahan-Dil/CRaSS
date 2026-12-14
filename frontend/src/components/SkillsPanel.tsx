import { useEffect, useState } from "react";
import { BookOpen, Plus } from "lucide-react";
import { api } from "../api";
import type { Project, SkillSummary } from "../types";

interface SkillsPanelProps {
  project: Project | null;
  onNotify: (msg: string, isError?: boolean) => void;
}

export function SkillsPanel({ project, onNotify }: SkillsPanelProps) {
  const [skills, setSkills] = useState<SkillSummary[]>([]);
  const [selectedName, setSelectedName] = useState<string | null>(null);
  const [content, setContent] = useState("");
  const [title, setTitle] = useState("");
  const [lesson, setLesson] = useState("");

  const loadSkills = async () => {
    const list = await api.listSkills();
    setSkills(list);
    if (!selectedName && list.length > 0) {
      setSelectedName(list[0].name);
    }
  };

  useEffect(() => {
    void loadSkills();
  }, []);

  useEffect(() => {
    if (!selectedName) return;
    api
      .getSkill(selectedName)
      .then((res) => setContent(res.content))
      .catch(() => setContent(""));
  }, [selectedName]);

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
        Shared Skills (Main CRaSS Repo)
      </p>

      <div className="mb-2 flex flex-wrap gap-1">
        {skills.map((s) => (
          <button
            key={s.name}
            type="button"
            onClick={() => setSelectedName(s.name)}
            className={`rounded-md px-2 py-1 text-[11px] transition ${
              selectedName === s.name
                ? "bg-indigo-600 text-white"
                : "bg-slate-800 text-slate-300 hover:bg-slate-700"
            }`}
          >
            {s.name}
          </button>
        ))}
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
