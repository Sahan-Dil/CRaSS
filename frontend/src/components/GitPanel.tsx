import { useCallback, useEffect, useState } from "react";
import {
  ArrowRightCircle,
  ExternalLink,
  GitMerge,
  GitPullRequest,
  Plus,
  RefreshCw,
  Send,
  ShieldAlert,
  Ticket,
} from "lucide-react";
import { api } from "../api";
import type {
  GitHubIssueItem,
  GitHubPRItem,
  GitRepoInfo,
  PRReviewResult,
  Project,
} from "../types";

interface GitPanelProps {
  project: Project | null;
  onTaskCreated: () => Promise<void>;
  onNotify: (msg: string, isError?: boolean) => void;
}

export function GitPanel({ project, onTaskCreated, onNotify }: GitPanelProps) {
  const [repos, setRepos] = useState<GitRepoInfo[]>([]);
  const [selectedRepo, setSelectedRepo] = useState("");
  const [subTab, setSubTab] = useState<"prs" | "issues">("prs");
  const [prs, setPrs] = useState<GitHubPRItem[]>([]);
  const [issues, setIssues] = useState<GitHubIssueItem[]>([]);
  const [loading, setLoading] = useState(false);

  // Create PR form
  const [showNewPR, setShowNewPR] = useState(false);
  const [prTitle, setPrTitle] = useState("");
  const [prBody, setPrBody] = useState("");
  const [prBase, setPrBase] = useState("");
  const [prDraft, setPrDraft] = useState(false);

  // Create Issue/Card form
  const [showNewIssue, setShowNewIssue] = useState(false);
  const [issueTitle, setIssueTitle] = useState("");
  const [issueBody, setIssueBody] = useState("");
  const [issueLabels, setIssueLabels] = useState("");
  const [issueBoard, setIssueBoard] = useState("");

  // Active AI PR review results keyed by PR number
  const [reviews, setReviews] = useState<Record<number, PRReviewResult>>({});
  const [busyKey, setBusyKey] = useState<string | null>(null);

  const loadRepos = useCallback(async () => {
    if (!project) return;
    try {
      const list = await api.listGitRepos(project.id);
      setRepos(list);
      setSelectedRepo((prev) =>
        list.some((r) => r.name === prev) ? prev : list[0]?.name || ""
      );
    } catch (err) {
      onNotify(String(err), true);
    }
  }, [project, onNotify]);

  const loadGitData = useCallback(async () => {
    if (!project || !selectedRepo) return;
    setLoading(true);
    try {
      const [prList, issueList] = await Promise.all([
        api.listGitPRs(project.id, selectedRepo).catch(() => []),
        api.listGitIssues(project.id, selectedRepo).catch(() => []),
      ]);
      setPrs(prList);
      setIssues(issueList);
    } finally {
      setLoading(false);
    }
  }, [project, selectedRepo]);

  useEffect(() => {
    void loadRepos();
  }, [loadRepos]);

  useEffect(() => {
    void loadGitData();
  }, [loadGitData]);

  if (!project) {
    return <p className="text-xs text-slate-500">Select a project to manage GitHub PRs and cards.</p>;
  }

  const activeRepoObj = repos.find((r) => r.name === selectedRepo);

  const handleCreatePR = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!prTitle.trim()) return;
    setBusyKey("create-pr");
    try {
      const created = await api.createGitPR(
        project.id,
        selectedRepo,
        prTitle.trim(),
        prBody.trim(),
        prBase.trim(),
        prDraft
      );
      setPrTitle("");
      setPrBody("");
      setPrBase("");
      setShowNewPR(false);
      await loadGitData();
      onNotify(`Created PR #${created.number || ""} on GitHub.`);
    } catch (err) {
      onNotify(String(err), true);
    } finally {
      setBusyKey(null);
    }
  };

  const handleCreateIssue = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!issueTitle.trim()) return;
    setBusyKey("create-issue");
    try {
      const labels = issueLabels
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      const created = await api.createGitIssue(
        project.id,
        selectedRepo,
        issueTitle.trim(),
        issueBody.trim(),
        labels,
        issueBoard.trim()
      );
      setIssueTitle("");
      setIssueBody("");
      setIssueLabels("");
      setShowNewIssue(false);
      await loadGitData();
      onNotify(`Created GitHub card/issue #${created.number || ""}.`);
    } catch (err) {
      onNotify(String(err), true);
    } finally {
      setBusyKey(null);
    }
  };

  const handleReviewPR = async (prNumber: number, postToGithub = false) => {
    setBusyKey(`review-${prNumber}`);
    try {
      const res = await api.reviewGitPR(project.id, prNumber, selectedRepo, postToGithub);
      setReviews((prev) => ({ ...prev, [prNumber]: res }));
      onNotify(
        postToGithub
          ? `Tech Lead review posted to PR #${prNumber} on GitHub (${res.review.verdict}).`
          : `Tech Lead reviewed PR #${prNumber}: ${res.review.verdict}`
      );
    } catch (err) {
      onNotify(String(err), true);
    } finally {
      setBusyKey(null);
    }
  };

  const handleMergePR = async (pr: GitHubPRItem) => {
    if (
      !window.confirm(
        `Squash-merge PR #${pr.number} ("${pr.title}") into ${pr.baseRefName} on GitHub?`
      )
    ) {
      return;
    }
    setBusyKey(`merge-${pr.number}`);
    try {
      await api.mergeGitPR(project.id, pr.number, selectedRepo, "squash", false);
      await loadGitData();
      onNotify(`Merged PR #${pr.number} cleanly.`);
    } catch (err) {
      onNotify(String(err), true);
    } finally {
      setBusyKey(null);
    }
  };

  const handleSendIssueToTasks = async (issue: GitHubIssueItem) => {
    try {
      await api.createTask(
        project.id,
        `[GH #${issue.number}] ${issue.title}`,
        `GitHub Issue #${issue.number} in ${selectedRepo}: ${issue.url}`,
        "feature"
      );
      await onTaskCreated();
      onNotify(`Imported GitHub card #${issue.number} into CRaSS Tasks.`);
    } catch (err) {
      onNotify(String(err), true);
    }
  };

  return (
    <div className="flex h-full flex-col text-xs">
      {/* Repo Picker */}
      <div className="mb-2 flex items-center gap-1.5">
        <select
          value={selectedRepo}
          onChange={(e) => setSelectedRepo(e.target.value)}
          className="flex-1 rounded-md border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs text-slate-200"
        >
          {repos.map((r) => (
            <option key={r.path} value={r.name}>
              {r.name} ({r.branch}{r.dirty_files > 0 ? `, ${r.dirty_files} dirty` : ""})
            </option>
          ))}
        </select>
        <button
          type="button"
          onClick={() => {
            void loadRepos();
            void loadGitData();
          }}
          className="rounded-md bg-slate-800 p-1.5 text-slate-300 hover:bg-slate-700"
          title="Refresh GitHub PRs & Cards"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
        </button>
      </div>

      {activeRepoObj?.github_repo && (
        <p className="mb-2 truncate text-[10px] text-slate-400">
          GitHub: <span className="text-indigo-300">{activeRepoObj.github_repo}</span>
        </p>
      )}

      {/* Sub-tabs: PRs vs Cards/Issues */}
      <div className="mb-2 flex items-center justify-between gap-1.5">
        <div className="flex gap-1">
          <button
            type="button"
            onClick={() => setSubTab("prs")}
            className={`flex items-center gap-1 rounded-md px-2.5 py-1 text-[11px] font-medium ${
              subTab === "prs"
                ? "bg-indigo-600 text-white"
                : "bg-slate-800 text-slate-300 hover:bg-slate-700"
            }`}
          >
            <GitPullRequest className="h-3 w-3" /> PRs ({prs.length})
          </button>
          <button
            type="button"
            onClick={() => setSubTab("issues")}
            className={`flex items-center gap-1 rounded-md px-2.5 py-1 text-[11px] font-medium ${
              subTab === "issues"
                ? "bg-indigo-600 text-white"
                : "bg-slate-800 text-slate-300 hover:bg-slate-700"
            }`}
          >
            <Ticket className="h-3 w-3" /> Cards ({issues.length})
          </button>
        </div>

        <button
          type="button"
          onClick={() =>
            subTab === "prs" ? setShowNewPR((s) => !s) : setShowNewIssue((s) => !s)
          }
          className="flex items-center gap-1 rounded bg-emerald-600/90 px-2 py-1 text-[11px] font-medium text-white hover:bg-emerald-500"
        >
          <Plus className="h-3 w-3" /> {subTab === "prs" ? "Make PR" : "New Card"}
        </button>
      </div>

      {/* Create PR Form */}
      {subTab === "prs" && showNewPR && (
        <form
          onSubmit={handleCreatePR}
          className="mb-2.5 space-y-1.5 rounded-xl border border-indigo-500/40 bg-slate-950 p-2.5"
        >
          <input
            value={prTitle}
            onChange={(e) => setPrTitle(e.target.value)}
            placeholder="PR title..."
            className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-white"
            required
          />
          <textarea
            value={prBody}
            onChange={(e) => setPrBody(e.target.value)}
            rows={2}
            placeholder="PR description..."
            className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-slate-200"
          />
          <div className="flex items-center justify-between gap-2">
            <input
              value={prBase}
              onChange={(e) => setPrBase(e.target.value)}
              placeholder="Base branch (optional)"
              className="w-36 rounded border border-slate-700 bg-slate-900 px-2 py-1 text-[11px] text-slate-200"
            />
            <label className="flex items-center gap-1 text-[11px] text-slate-400">
              <input
                type="checkbox"
                checked={prDraft}
                onChange={(e) => setPrDraft(e.target.checked)}
              />
              Draft
            </label>
            <button
              type="submit"
              disabled={busyKey === "create-pr"}
              className="rounded bg-indigo-600 px-2.5 py-1 text-[11px] font-medium text-white"
            >
              {busyKey === "create-pr" ? "Creating..." : "Create PR"}
            </button>
          </div>
        </form>
      )}

      {/* Create GitHub Card / Issue Form */}
      {subTab === "issues" && showNewIssue && (
        <form
          onSubmit={handleCreateIssue}
          className="mb-2.5 space-y-1.5 rounded-xl border border-emerald-500/40 bg-slate-950 p-2.5"
        >
          <input
            value={issueTitle}
            onChange={(e) => setIssueTitle(e.target.value)}
            placeholder="GitHub card / issue title..."
            className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-white"
            required
          />
          <textarea
            value={issueBody}
            onChange={(e) => setIssueBody(e.target.value)}
            rows={2}
            placeholder="Details, acceptance criteria..."
            className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-slate-200"
          />
          <div className="flex gap-1.5">
            <input
              value={issueLabels}
              onChange={(e) => setIssueLabels(e.target.value)}
              placeholder="Labels (bug, enhancement)"
              className="flex-1 rounded border border-slate-700 bg-slate-900 px-2 py-1 text-[11px] text-slate-200"
            />
            <input
              value={issueBoard}
              onChange={(e) => setIssueBoard(e.target.value)}
              placeholder="Project board (opt)"
              className="w-32 rounded border border-slate-700 bg-slate-900 px-2 py-1 text-[11px] text-slate-200"
            />
          </div>
          <div className="flex justify-end">
            <button
              type="submit"
              disabled={busyKey === "create-issue"}
              className="rounded bg-emerald-600 px-2.5 py-1 text-[11px] font-medium text-white"
            >
              {busyKey === "create-issue" ? "Creating..." : "Create Card"}
            </button>
          </div>
        </form>
      )}

      {/* List Content */}
      <div className="flex-1 space-y-2 overflow-y-auto pr-0.5">
        {subTab === "prs" &&
          prs.map((pr) => {
            const rev = reviews[pr.number];
            const isReviewing = busyKey === `review-${pr.number}`;
            const isMerging = busyKey === `merge-${pr.number}`;
            return (
              <div
                key={pr.number}
                className="rounded-xl border border-slate-800 bg-slate-950/80 p-2.5"
              >
                <div className="flex items-start justify-between gap-1.5">
                  <a
                    href={pr.url}
                    target="_blank"
                    rel="noreferrer"
                    className="flex items-center gap-1 font-medium text-white hover:text-indigo-300"
                  >
                    <span>
                      #{pr.number} {pr.title}
                    </span>
                    <ExternalLink className="h-3 w-3 shrink-0" />
                  </a>
                </div>
                <p className="mt-0.5 text-[10px] text-slate-400">
                  {pr.headRefName} -&gt; {pr.baseRefName}
                  {pr.isDraft ? " · draft" : ""}
                </p>

                <div className="mt-2 flex flex-wrap gap-1.5">
                  <button
                    type="button"
                    disabled={isReviewing}
                    onClick={() => void handleReviewPR(pr.number, false)}
                    className="flex items-center gap-1 rounded bg-indigo-600/90 px-2 py-1 text-[10px] font-medium text-white hover:bg-indigo-500 disabled:opacity-40"
                  >
                    <ShieldAlert className="h-3 w-3" />
                    {isReviewing ? "Reviewing..." : "AI Review"}
                  </button>
                  <button
                    type="button"
                    disabled={isReviewing}
                    onClick={() => void handleReviewPR(pr.number, true)}
                    className="flex items-center gap-1 rounded bg-slate-800 px-2 py-1 text-[10px] text-sky-300 hover:bg-slate-700 disabled:opacity-40"
                  >
                    <Send className="h-3 w-3" /> Post to GH
                  </button>
                  <button
                    type="button"
                    disabled={isMerging}
                    onClick={() => void handleMergePR(pr)}
                    className="flex items-center gap-1 rounded bg-emerald-700/90 px-2 py-1 text-[10px] font-medium text-white hover:bg-emerald-600 disabled:opacity-40"
                  >
                    <GitMerge className="h-3 w-3" />
                    {isMerging ? "Merging..." : "Merge"}
                  </button>
                </div>

                {rev && (
                  <div className="mt-2 rounded-lg border border-slate-800 bg-slate-900 p-2 text-[11px]">
                    <div className="flex items-center justify-between">
                      <span className="font-semibold text-indigo-300">
                        Verdict: {rev.review.verdict}
                      </span>
                      <span className="text-[10px] text-emerald-400">{rev.provider}</span>
                    </div>
                    <p className="mt-1 text-slate-200">{rev.review.summary}</p>
                    {(rev.review.critical_issues || []).length > 0 && (
                      <ul className="mt-1 list-disc pl-4 text-[10px] text-rose-300">
                        {rev.review.critical_issues!.map((c, i) => (
                          <li key={i}>{c}</li>
                        ))}
                      </ul>
                    )}
                  </div>
                )}
              </div>
            );
          })}

        {subTab === "prs" && prs.length === 0 && !loading && (
          <p className="rounded-xl border border-dashed border-slate-800 p-4 text-center text-slate-500">
            No open PRs in {selectedRepo || "this repo"}.
          </p>
        )}

        {subTab === "issues" &&
          issues.map((iss) => (
            <div
              key={iss.number}
              className="rounded-xl border border-slate-800 bg-slate-950/80 p-2.5"
            >
              <a
                href={iss.url}
                target="_blank"
                rel="noreferrer"
                className="flex items-center gap-1 font-medium text-white hover:text-indigo-300"
              >
                <span>
                  #{iss.number} {iss.title}
                </span>
                <ExternalLink className="h-3 w-3 shrink-0" />
              </a>
              <div className="mt-1.5 flex items-center justify-between">
                <div className="flex flex-wrap gap-1">
                  {(iss.labels || []).map((l) => (
                    <span
                      key={l.name}
                      className="rounded bg-slate-800 px-1.5 py-0.5 text-[9px] text-slate-300"
                    >
                      {l.name}
                    </span>
                  ))}
                </div>
                <button
                  type="button"
                  onClick={() => void handleSendIssueToTasks(iss)}
                  className="flex items-center gap-1 rounded bg-indigo-600/80 px-2 py-0.5 text-[10px] text-white hover:bg-indigo-500"
                >
                  <ArrowRightCircle className="h-3 w-3" /> To Task
                </button>
              </div>
            </div>
          ))}

        {subTab === "issues" && issues.length === 0 && !loading && (
          <p className="rounded-xl border border-dashed border-slate-800 p-4 text-center text-slate-500">
            No open GitHub cards/issues in {selectedRepo || "this repo"}.
          </p>
        )}
      </div>
    </div>
  );
}
