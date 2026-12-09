import type { BadgeVariant } from "@astryxdesign/core/Badge";
import type { FileEvent, MetricsResponse } from "../api/types";

/**
 * Plain-language presentation for the Live page's Files, History and Metrics tabs: relative
 * times, the file feed grouped by ticket, and the words and badge colours for every status the
 * backend reports (never its raw values).
 */

// --- times and money ----------------------------------------------------------------------------

/** "just now", "1 min ago", "3 min ago", "2 h ago", "yesterday", "4 days ago", then "Mar 4". */
export function relativeTime(iso: string | null | undefined, now: number = Date.now()): string {
  if (!iso) return "";
  const at = new Date(iso).getTime();
  if (Number.isNaN(at)) return "";
  const seconds = Math.max(0, Math.round((now - at) / 1000));
  if (seconds < 45) return "just now";
  const minutes = Math.max(1, Math.round(seconds / 60));
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  const days = Math.round(hours / 24);
  if (days === 1) return "yesterday";
  if (days < 30) return `${days} days ago`;
  return new Date(at).toLocaleDateString([], { month: "short", day: "numeric" });
}

/** "$4.20", or "–" when unknown. */
export function money(value: number | null | undefined): string {
  return value === null || value === undefined ? "–" : `$${value.toFixed(2)}`;
}

/** "62%", or "–" when unknown. */
export function percent(value: number | null | undefined): string {
  return value === null || value === undefined ? "–" : `${Math.round(value * 100)}%`;
}

// --- Files --------------------------------------------------------------------------------------

export const FILE_CHANGE_WORDS: Record<FileEvent["kind"], string> = {
  created: "Added",
  edited: "Edited",
  deleted: "Deleted",
  renamed: "Renamed",
  restored: "Restored",
  bulk: "Many files",
};

export const FILE_CHANGE_BADGE: Record<FileEvent["kind"], BadgeVariant> = {
  created: "green",
  edited: "blue",
  deleted: "red",
  renamed: "purple",
  restored: "teal",
  bulk: "neutral",
};

/** Coding-job states in which the run is still going. */
const LIVE_JOB_STATUSES = new Set(["queued", "starting", "running"]);

export function isRunLive(status: string | null | undefined): boolean {
  return LIVE_JOB_STATUSES.has(String(status || ""));
}

/** One ticket's file changes, newest first. */
export interface TicketFiles {
  id: string;
  ticketKey: string;
  title: string;
  programId: string;
  live: boolean;
  latestAt: string | null;
  events: FileEvent[];
}

/**
 * Groups file changes (newest first) by ticket, keeping the newest-first order of both groups and
 * changes. A group is live while any of its runs is still going.
 */
export function groupByTicket(events: FileEvent[]): TicketFiles[] {
  const groups = new Map<string, TicketFiles>();
  for (const event of events) {
    const id = event.workflow_id || event.work_order_id || event.job_id;
    let group = groups.get(id);
    if (!group) {
      group = {
        id,
        ticketKey: event.work_order_id || "",
        title: event.ticket_title || "",
        programId: event.program_id || "",
        live: false,
        latestAt: event.at,
        events: [],
      };
      groups.set(id, group);
    }
    group.events.push(event);
    group.title = group.title || event.ticket_title || "";
    group.live = group.live || isRunLive(event.job_status);
  }
  return [...groups.values()];
}

// --- History ------------------------------------------------------------------------------------

export const OUTCOME_WORDS: Record<string, string> = {
  merged: "Merged",
  accepted: "Accepted",
  stopped: "Stopped",
  cancelled: "Cancelled",
  failed: "Failed",
  replaced: "Replaced",
  done: "Finished",
  running: "Running",
};

export const OUTCOME_BADGE: Record<string, BadgeVariant> = {
  merged: "green",
  accepted: "teal",
  stopped: "orange",
  cancelled: "neutral",
  failed: "red",
  replaced: "neutral",
  done: "blue",
  running: "cyan",
};

export function outcomeWords(outcome: string | null | undefined): string {
  const key = outcome || "done";
  return OUTCOME_WORDS[key] || sentence(key);
}

/** "1 attempt", "3 attempts". */
export function attempts(count: number | null | undefined): string {
  const n = Math.max(1, Number(count) || 1);
  return `${n} attempt${n === 1 ? "" : "s"}`;
}

// --- Metrics ------------------------------------------------------------------------------------

/**
 * How a person stepped in on a ticket, in words: every kind `ts_harness.improvement.guard`
 * reports (INTERVENTION_KINDS), never the raw value.
 */
export const INTERVENTION_WORDS: Record<string, string> = {
  decision_retry: "Asked for a retry",
  decision_revise: "Asked for a revision",
  decision_accept: "Accepted as it was",
  decision_stop: "Stopped it",
  jira_reply: "Answered on Jira",
  revise_grant: "Allowed another revision",
  pr_changes_requested: "Requested changes on the PR",
  pr_closed: "Closed the PR",
  human_change_requests: "Asked for changes",
  accepted_by_person: "Accepted as it was",
  stopped_by_person: "Stopped it",
};

/** One intervention kind in words ("Stepped in" for a kind this console does not know yet). */
export function interventionWord(kind: string): string {
  return INTERVENTION_WORDS[kind] || "Stepped in";
}

/**
 * The "Stepped in" cell: each distinct way a person stepped in, in words, or "No" for a merged
 * ticket nobody touched and "–" when it is not finished.
 */
export function steppedInWords(interventions: string[] | null | undefined, outcome: string): string {
  const words = [...new Set((interventions || []).map(interventionWord))];
  if (words.length > 0) return words.join(", ");
  return outcome === "merged" ? "No" : "–";
}

const SHORT_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/**
 * "Week of Nov 23" for the backend's week start (`2026-11-23`, a Monday), with the year added
 * when it is not this year ("Week of Dec 29, 2025"). Read as a calendar date, never shifted by
 * the time zone; anything else is shown as it came.
 */
export function weekLabel(week: string, now: number = Date.now()): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(week || "");
  if (!match) return week || "–";
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  if (month < 1 || month > 12 || day < 1 || day > 31) return week;
  const date = `${SHORT_MONTHS[month - 1]} ${day}`;
  return `Week of ${year === new Date(now).getFullYear() ? date : `${date}, ${year}`}`;
}

export interface Trend {
  direction: "up" | "down" | "flat";
  /** Better for the team: true when it moved the good way. */
  better: boolean | null;
  text: string;
}

type WeekKey = "first_try_rate" | "autonomy_rate" | "revisions_mean";

/**
 * The change from the week before to the latest week, or null with fewer than two weeks of data.
 * Rates read in percentage points; ``higherIsBetter`` says which way is good.
 */
export function weeklyTrend(weeks: MetricsResponse["weekly"] | undefined, key: WeekKey, higherIsBetter = true): Trend | null {
  const rows = (weeks || []).filter((w) => w[key] !== null && w[key] !== undefined);
  if (rows.length < 2) return null;
  const before = Number(rows[rows.length - 2][key]);
  const latest = Number(rows[rows.length - 1][key]);
  const rate = key !== "revisions_mean";
  const delta = rate ? Math.round((latest - before) * 100) : Math.round((latest - before) * 10) / 10;
  if (delta === 0) return { direction: "flat", better: null, text: "Same as the week before" };
  const direction = delta > 0 ? "up" : "down";
  const amount = rate ? `${Math.abs(delta)} point${Math.abs(delta) === 1 ? "" : "s"}` : String(Math.abs(delta));
  return { direction, better: (delta > 0) === higherIsBetter, text: `${direction === "up" ? "Up" : "Down"} ${amount} on the week before` };
}

/** Self-improvement proposal statuses in plain words. */
export const PROPOSAL_WORDS: Record<string, string> = {
  proposed: "Suggested",
  evaluating: "Being checked",
  canary: "Being tried",
  awaiting_approval: "Waiting for approval",
  promoted: "Adopted",
  rolled_back: "Rolled back",
  rejected: "Not adopted",
};

export const PROPOSAL_BADGE: Record<string, BadgeVariant> = {
  proposed: "blue",
  evaluating: "cyan",
  canary: "purple",
  awaiting_approval: "orange",
  promoted: "green",
  rolled_back: "neutral",
  rejected: "neutral",
};

/** Offline check results (evaluation.status) in plain words. */
export const CHECK_WORDS: Record<string, string> = {
  passed: "Passed",
  failed: "Did not pass",
  inconclusive: "No clear result",
  unavailable: "No check available",
  not_needed: "Not needed",
  rejected: "Not adopted",
  running: "Running",
};

export const CHECK_BADGE: Record<string, BadgeVariant> = {
  passed: "green",
  failed: "red",
  inconclusive: "orange",
  unavailable: "neutral",
  not_needed: "neutral",
  rejected: "neutral",
  running: "cyan",
};

/** Self-fix states for issues the harness filed against itself. */
export const FIX_WORDS: Record<string, string> = {
  none: "Not started",
  not_fixable: "Needs a person (not a code fix)",
  needs_human: "Needs a person",
  started: "Fix in progress",
  pr_open: "Draft fix ready",
  merged: "Fixed",
  closed: "Fix closed",
  failed: "Fix failed",
};

export const FIX_BADGE: Record<string, BadgeVariant> = {
  none: "neutral",
  not_fixable: "orange",
  needs_human: "orange",
  started: "cyan",
  pr_open: "blue",
  merged: "green",
  closed: "neutral",
  failed: "red",
};

/** Words for a status from one of the maps above, or the raw value as a sentence ("not_needed" reads "Not needed"). */
export function statusWords(map: Record<string, string>, status: string | null | undefined): string {
  if (!status) return "–";
  return map[status] || sentence(status);
}

function sentence(value: string): string {
  const text = value.replace(/_/g, " ").trim();
  return text.charAt(0).toUpperCase() + text.slice(1);
}
