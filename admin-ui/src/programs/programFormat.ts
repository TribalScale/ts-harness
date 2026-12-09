/**
 * Plain-language presentation for the Programs page: status words, owners, relative times,
 * step names and the rules for which actions show. Kept free of React so it is easy to test.
 */
import type { SemanticStatus } from "../components/StatusPill";

// Phases whose id reads badly as words.
export const PHASE_NAMES: Record<string, string> = {
  work_orders_jira: "work orders (Jira)",
  file_jira: "file in Jira",
};

/** Statuses after which a program cannot be cancelled or advanced. */
export const CLOSED_PROGRAM_STATUSES = ["succeeded", "cancelled", "canceled", "failed"] as const;

export function isProgramClosed(status?: string | null): boolean {
  return (CLOSED_PROGRAM_STATUSES as readonly string[]).includes(String(status || "").toLowerCase());
}

/**
 * Cancel shows only while the program can still stop (not finished, failed or already
 * cancelled) and the viewer may manage it. Unknown statuses count as still open.
 */
export function canCancelProgram(status: string | null | undefined, canManage: boolean): boolean {
  if (!canManage) return false;
  if (!String(status || "").trim()) return false;
  return !isProgramClosed(status);
}

const STATUS_WORDS: Record<string, string> = {
  running: "Running",
  in_progress: "Running",
  waiting: "Waiting",
  blocked: "Blocked",
  paused: "Paused",
  pending: "Not started",
  queued: "Queued",
  succeeded: "Done",
  completed: "Done",
  complete: "Done",
  failed: "Failed",
  cancelled: "Cancelled",
  canceled: "Cancelled",
  cancelling: "Cancelling",
};

/** Short phase name, matching the chat offer: "prd" -> "PRD", "work_orders" -> "Work orders". */
export function phaseLabel(phase?: string): string {
  const named = PHASE_NAMES[String(phase || "")];
  if (named) return named[0].toUpperCase() + named.slice(1);
  const text = String(phase || "")
    .replace(/_/g, " ")
    .trim();
  if (!text) return "Unknown";
  return text.length <= 3 ? text.toUpperCase() : text[0].toUpperCase() + text.slice(1);
}

/** The phase a succeeded program stopped at when it may still continue (a may_end node). */
export function endedAtPhase(program?: { status?: string; artifacts?: Record<string, unknown> }): string | undefined {
  if (String(program?.status || "").toLowerCase() !== "succeeded") return undefined;
  const ended = program?.artifacts?.ended_at_phase;
  return typeof ended === "string" && ended ? ended : undefined;
}

/** "Running", "Done", "Done at PRD", "Cancelled": the full status in plain words. */
export function programStatusLabel(program?: { status?: string; artifacts?: Record<string, unknown> }): string {
  const ended = endedAtPhase(program);
  if (ended) return `Done at ${phaseLabel(ended)}`;
  const raw = String(program?.status || "").toLowerCase();
  if (!raw) return "Unknown";
  return STATUS_WORDS[raw] || raw[0].toUpperCase() + raw.slice(1).replace(/_/g, " ");
}

export function programStatusTone(status?: string): SemanticStatus {
  switch (String(status || "").toLowerCase()) {
    case "waiting":
    case "paused":
    case "blocked":
      return "warning";
    case "succeeded":
    case "completed":
    case "complete":
      return "success";
    case "failed":
      return "danger";
    case "cancelled":
    case "canceled":
    case "pending":
    case "queued":
      return "muted";
    default:
      return "neutral";
  }
}

const PHASE_STATE_WORDS: Record<string, string> = {
  not_started: "Not started",
  pending: "Not started",
  skipped: "Skipped",
  running: "In progress",
  in_progress: "In progress",
  active: "In progress",
  waiting: "Waiting",
  blocked: "Blocked",
  succeeded: "Done",
  complete: "Done",
  completed: "Done",
  failed: "Failed",
  cancelled: "Cancelled",
  canceled: "Cancelled",
};

export function phaseStateLabel(state?: string): string {
  const raw = String(state || "not_started").toLowerCase();
  return PHASE_STATE_WORDS[raw] || raw[0].toUpperCase() + raw.slice(1).replace(/_/g, " ");
}

export function phaseStateTone(state?: string): SemanticStatus {
  const raw = String(state || "").toLowerCase();
  if (["succeeded", "complete", "completed"].includes(raw)) return "success";
  if (["failed"].includes(raw)) return "danger";
  if (["waiting", "blocked"].includes(raw)) return "warning";
  if (["running", "in_progress", "active"].includes(raw)) return "neutral";
  return "muted";
}

const AGENT_OWNERS = new Set(["orchestrator", "agent", "assistant", "chat", "web", "slack", "bot"]);
const SCHEDULE_OWNERS = new Set(["cron", "scheduler", "schedule", "system"]);

/**
 * Who started the program, for people: a person's name, "Started from chat" when the chat
 * agent started it, or "Started on a schedule". Raw ids never show.
 */
export function ownerLabel(owner?: string | null): string {
  const value = String(owner || "").trim();
  if (!value) return "Started from chat";
  const lower = value.toLowerCase();
  if (AGENT_OWNERS.has(lower) || lower.startsWith("agent:") || lower.endsWith("-agent")) return "Started from chat";
  if (SCHEDULE_OWNERS.has(lower) || lower.startsWith("cron:")) return "Started on a schedule";
  const local = value.includes("@") ? value.split("@")[0] : value.replace(/^(user|slack|github):/i, "");
  // A bare id (uuid, hex, U012ABC) is not a name.
  if (/^[0-9a-f-]{8,}$/i.test(local) || /^[UW][0-9A-Z]{6,}$/.test(local)) return "A teammate";
  const words = local
    .split(/[._\-\s]+/)
    .filter(Boolean)
    .map((word) => word[0].toUpperCase() + word.slice(1));
  return words.join(" ") || value;
}

/** "just now", "5 min ago", "3 h ago", "yesterday", "4 days ago", then the date. */
export function relativeTime(value?: string | number | null, now: number = Date.now()): string {
  if (value == null || value === "") return "";
  const time = typeof value === "number" ? value * (value < 1e12 ? 1000 : 1) : new Date(value).getTime();
  if (!Number.isFinite(time)) return "";
  const seconds = Math.round((now - time) / 1000);
  if (seconds < 0) return "just now";
  if (seconds < 45) return "just now";
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  const days = Math.round(hours / 24);
  if (days === 1) return "yesterday";
  if (days < 7) return `${days} days ago`;
  if (days < 28) {
    const weeks = Math.round(days / 7);
    return weeks === 1 ? "last week" : `${weeks} weeks ago`;
  }
  return new Date(time).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
}

/** A wait age in seconds as "45 min", "2 h", "3 days". */
export function formatAge(seconds?: number | null): string | undefined {
  if (seconds == null || !Number.isFinite(seconds)) return undefined;
  if (seconds < 3600) return `${Math.max(1, Math.round(seconds / 60))} min`;
  if (seconds < 86400) return `${Math.round(seconds / 3600)} h`;
  const days = Math.round(seconds / 86400);
  return `${days} ${days === 1 ? "day" : "days"}`;
}

/** Step ids of the delivery workflows, in the words a client team uses. */
export const STEP_LABELS: Record<string, string> = {
  pick: "Pick the tickets",
  pick_assigned_jira: "Pick the tickets",
  prepare_ticket_delivery: "Get the ticket ready",
  deliver_work_order: "Write the code",
  revise_work_order: "Make the requested changes",
  await_pr_checks: "Run the automated checks",
  review_precheck: "Check against the work order",
  code_review: "Review",
  finalize_code_review: "Finish the review",
  qa_gate: "Test it (QA)",
  ensure_fresh: "Bring the branch up to date",
  await_human_merge: "Merge",
  close_ticket: "Close the ticket",
  draft_prd: "Write the PRD",
  approve_prd: "Approve the PRD",
  draft_work_orders: "Write the work orders",
  approve_work_orders: "Approve the work orders",
  file_jira: "File the tickets in Jira",
  collect_delivery_results: "Collect the results",
};

const TOOL_WORDS: Array<[RegExp, string]> = [
  [/^opencode$/i, "Write the code"],
  [/^claude code$/i, "Write the code"],
  [/^codex$/i, "Write the code"],
];

function sentence(text: string): string {
  const clean = text.replace(/_/g, " ").replace(/\s+/g, " ").trim();
  return clean ? clean[0].toUpperCase() + clean.slice(1) : "";
}

/**
 * The plain name of a workflow step: a known step id wins, then the step's own label (with
 * tool names like "OpenCode" replaced), then the id in words.
 */
export function stepLabel(stepName?: string, label?: string): string {
  const name = String(stepName || "").trim();
  if (STEP_LABELS[name]) return STEP_LABELS[name];
  const own = String(label || "").trim();
  for (const [pattern, words] of TOOL_WORDS) if (pattern.test(own)) return words;
  if (own && own !== name) return sentence(own);
  return sentence(name) || "Step";
}

const STEP_STATUS_WORDS: Record<string, string> = {
  pending: "Not started",
  queued: "Queued",
  running: "In progress",
  coding: "Coding",
  waiting: "Waiting",
  succeeded: "Done",
  completed: "Done",
  failed: "Failed",
  skipped: "Skipped",
  cancelled: "Cancelled",
  canceled: "Cancelled",
  blocked: "Blocked",
};

export function stepStatusLabel(step: { status?: string; approval_pending?: boolean }): string {
  if (step.approval_pending) return "Waiting for approval";
  const raw = String(step.status || "").toLowerCase();
  return STEP_STATUS_WORDS[raw] || sentence(raw) || "Unknown";
}

export function stepStatusTone(step: { status?: string; approval_pending?: boolean }): SemanticStatus {
  if (step.approval_pending) return "warning";
  const raw = String(step.status || "").toLowerCase();
  if (raw === "succeeded" || raw === "completed") return "success";
  if (raw === "failed") return "danger";
  if (raw === "waiting" || raw === "blocked") return "warning";
  if (raw === "running" || raw === "coding") return "neutral";
  return "muted";
}

const TICKET = /\b[A-Z][A-Z0-9]{1,9}-\d+\b/g;

function stringsFrom(value: unknown): string[] {
  if (typeof value === "string") return [value];
  if (Array.isArray(value)) return value.filter((item): item is string => typeof item === "string");
  return [];
}

/** Ticket keys (PROJ-12) the program works on, from its artifacts and then its title. */
export function programTickets(program?: {
  summary?: string;
  display_name?: string;
  artifacts?: Record<string, unknown>;
}): string[] {
  const artifacts = program?.artifacts || {};
  const found: string[] = [];
  for (const key of ["jira_issue_key", "jira_issue_keys", "ticket_key", "ticket_keys", "issue_keys", "work_order_ids"]) {
    for (const text of stringsFrom(artifacts[key])) found.push(...(text.match(TICKET) || []));
  }
  for (const text of [program?.display_name, program?.summary]) found.push(...(String(text || "").match(TICKET) || []));
  return Array.from(new Set(found));
}

/** The program's name for people; never its id. */
export function programTitle(program?: { display_name?: string; summary?: string }): string {
  return String(program?.display_name || program?.summary || "").trim() || "Untitled program";
}

/** "jira_to_pr" -> "Jira to PR". */
export function definitionName(programType?: string): string {
  const text = String(programType || "").trim();
  if (!text) return "";
  const words = text.split("_").map((word) => {
    if (["pr", "prd", "qa", "ci", "api"].includes(word.toLowerCase())) return word.toUpperCase();
    if (word.toLowerCase() === "jira") return "Jira";
    return word;
  });
  const joined = words.join(" ");
  return joined[0].toUpperCase() + joined.slice(1);
}

/** Who a program waits on, in words: "Waiting for approval for 2 h". */
export function waitingLabel(kind?: string, ageSeconds?: number | null): string {
  if (!kind) return "";
  const what: Record<string, string> = {
    approval: "Waiting for approval",
    external: "Waiting on another system",
    person: "Waiting for a person",
    intake: "Waiting for an answer",
    merge: "Waiting for a merge",
  };
  const age = formatAge(ageSeconds);
  const base = what[kind.toLowerCase()] || `Waiting on ${kind.replace(/_/g, " ")}`;
  return age ? `${base} for ${age}` : base;
}
