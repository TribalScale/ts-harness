import type { LiveHealth, LiveItem, TimelineBar } from "../api/types";

/** The five steps of the progress bar on the Now tab. */
export const STAGES = ["Building", "Testing", "Code review", "QA", "Merge"] as const;

export const HEALTH_LABELS: Record<LiveHealth, string> = {
  you: "Waiting for you",
  paused: "Paused",
  loop: "Going in circles",
  queued: "Queued",
  ok: "On track",
};

/** Waiting for a person this long reads as urgent (the runtime's live_view.LONG_WAIT_SECONDS). */
export const LONG_WAIT_SECONDS = 3600;

// eslint-disable-next-line no-control-regex
const ANSI = /\u001b\[[0-?]*[ -/]*[@-~]|\u001b\][^\u0007]*\u0007|\[[0-9;]{1,8}m/g;

/** Terminal colour codes out: "\u001b[32mok\u001b[0m [0m" reads "ok ". */
export function stripAnsi(text: string | null | undefined): string {
  return String(text || "").replace(ANSI, "");
}

/** "claude-opus-5-5" reads as "Opus". */
export function modelLabel(model?: string): string {
  const text = String(model || "").split("/").pop()?.toLowerCase() || "";
  for (const name of ["opus", "sonnet", "haiku", "fable"]) if (text.includes(name)) return name[0].toUpperCase() + name.slice(1);
  return model || "";
}

/** The item's health; older servers without it get one from who it waits on. */
export function itemHealth(item: LiveItem): LiveHealth {
  if (item.health) return item.health;
  if (item.waiting_on === "you") return "you";
  if (item.waiting_on === "paused") return "paused";
  if (item.waiting_on === "queue") return "queued";
  return "ok";
}

const STEP_STAGES: Record<string, number> = {
  await_pr_checks: 1,
  review_precheck: 2,
  code_review: 2,
  finalize_code_review: 2,
  qa_gate: 3,
  ensure_fresh: 4,
  await_human_merge: 4,
  close_ticket: 4,
};

/** 0-4 into STAGES, or -1 before the first coding run starts. */
export function itemStage(item: LiveItem): number {
  if (typeof item.stage === "number") return item.stage;
  if (item.current_step in STEP_STAGES) return STEP_STAGES[item.current_step];
  return item.waiting_on === "queue" && !item.revisions ? -1 : 0;
}

/** The plain one-line status; older servers fall back to the state without tool names. */
export function statusLine(item: LiveItem): string {
  return stripAnsi(item.status_line || item.state.replace(/OpenCode/g, "The coding agent"));
}

/** The ticket's own title, or "" when unknown (never the program's request). */
export function ticketTitle(item: Pick<LiveItem, "title" | "label" | "jira_issue_key">): string {
  if (item.title) return item.title;
  return item.label && item.label !== item.jira_issue_key ? item.label : "";
}

/** "Attempt 13 · revisions for review and QA findings: 12 (automatic ones stop at 8) · …": the numbers behind the attempt. */
export function attemptNumbers(item: LiveItem): string {
  const detail = item.attempt_detail;
  const parts = [`Attempt ${item.attempt || item.revisions + 1}`];
  if (detail) {
    parts.push(`revisions for review and QA findings: ${detail.review_revisions} (automatic ones stop at ${detail.revision_ceiling})`);
    if (detail.check_revisions) parts.push(`revisions for failed checks: ${detail.check_revisions}`);
    if (detail.person_runs) parts.push(`runs a person approved: ${detail.person_runs}`);
  } else {
    parts.push(`${item.revisions} revision${item.revisions === 1 ? "" : "s"}`);
  }
  if (item.stronger_model) parts.push("stronger model");
  return parts.join(" · ");
}

const BAR_WORDS: Record<string, string> = {
  coding: "Building and testing",
  ci: "Pull request checks",
  review: "Code review",
  qa: "QA",
  merge: "Waiting for you to merge",
  decision: "Waiting for your decision",
  paused: "Paused",
};

/** The current attempt's steps in plain words: the timeline from the latest coding run on. */
export function attemptSteps(timeline: TimelineBar[] | undefined): { label: string; seconds: number; open: boolean }[] {
  const bars = timeline || [];
  let start = -1;
  bars.forEach((bar, index) => {
    if (bar.category === "coding") start = index;
  });
  const recent = start >= 0 ? bars.slice(start) : bars;
  return recent
    .filter((bar) => bar.category !== "other" || bar.open)
    .map((bar) => ({
      label: BAR_WORDS[bar.category] || bar.label.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase()),
      seconds: bar.seconds,
      open: bar.open,
    }));
}

export const OUTCOME_WORDS: Record<string, string> = {
  merged: "Merged",
  accepted: "Accepted as it is",
  done: "Closed",
  stopped: "Stopped",
  cancelled: "Cancelled",
  failed: "Failed",
  replaced: "Replaced",
};

export function isToday(iso: string, now: Date = new Date()): boolean {
  const date = new Date(iso);
  return !Number.isNaN(date.getTime()) && date.toDateString() === now.toDateString();
}

/** "10:12" in the viewer's time. */
export function clockTime(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? "" : date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}
