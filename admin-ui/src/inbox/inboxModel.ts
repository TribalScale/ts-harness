import type { InboxItem, InboxType, StuckDecision } from "../api/types";
import { waitedText } from "../format/duration";

/** Plain-language wording for the Inbox: what each item is, why it waits, and in which order. */

export type Tone = "red" | "orange" | "green" | "grey";
export type Group = "now" | "later";

export type ArbiterView = {
  label?: string | null;
  category?: string | null;
  reason?: string | null;
  why?: string | null;
  question?: string | null;
  current?: boolean;
  recommendation?: { action: string; guidance?: string } | null;
  actions?: { action?: string; reason?: string; at?: string }[] | null;
};

export const FILTERS: { key: "all" | InboxType; label: string }[] = [
  { key: "all", label: "All" },
  { key: "stuck_step", label: "Stuck" },
  { key: "tool_approval", label: "Approvals" },
  { key: "workflow_gate", label: "Gates" },
  { key: "paused", label: "Paused" },
  { key: "knowledge_note", label: "Notes" },
  { key: "skill_draft", label: "Skills" },
  { key: "pending_proposal", label: "Proposals" },
  { key: "improvement_proposal", label: "Improvements" },
];

/** Why a step stopped, in words a client understands. */
const REASON_HEADLINE: Record<string, string> = {
  failed_run: "The coding run failed",
  revision_limit: "Used all automatic revisions",
  run_limit: "Reached the limit of coding runs",
  conflicting_feedback: "The reviewer and the tests (or QA) disagree",
  disputed_upheld: "The reviewer and the tests (or QA) disagree",
  ticket_not_ready: "Waiting for answers",
};

export function plainReason(reason: string | null | undefined, codingRun = true): string {
  const known = REASON_HEADLINE[String(reason || "")];
  if (known) return known;
  return codingRun ? "Waiting for your decision" : "A step stopped after its automatic retries";
}

/** Step names read as words: "finalize_code_review" -> "Finalize code review". */
export function humanStep(step: string | null | undefined): string {
  const text = String(step || "").replace(/[_-]+/g, " ").trim();
  return text ? text.charAt(0).toUpperCase() + text.slice(1) : "";
}

const GATE_TITLE: Record<string, string> = {
  pick_repo: "Choose the repository",
  await_ready: "Answer the open questions",
  approve_prd: "Approve the product requirements",
  approve_plan: "Approve the plan",
  approve_work_orders: "Approve the work orders",
  approve_work_order: "Approve the work order",
  approve_rfp: "Approve the proposal draft",
  approve_bug: "Approve the bug report",
  approve_rollback: "Approve the rollback",
  approve_promote_staging: "Approve the release to staging",
  approve_promote_production: "Approve the release to production",
  approve_publish: "Approve publishing",
};

export const DECISION_LABEL: Record<StuckDecision, string> = {
  retry: "Retry as is",
  revise: "Revise again",
  accept: "Accept as is",
  stop: "Stop this ticket",
};

/** The button that applies a recommendation, by what it recommends. */
export const RECOMMENDED_LABEL: Record<StuckDecision, string> = {
  retry: "Retry as recommended",
  revise: "Revise as recommended",
  accept: "Accept as recommended",
  stop: "Stop as recommended",
};

export function stuckDecisionsOf(meta: Record<string, unknown> | null | undefined): StuckDecision[] {
  const raw = Array.isArray(meta?.decisions) ? (meta?.decisions as unknown[]) : [];
  return (["revise", "retry", "accept", "stop"] as StuckDecision[]).filter((d) => raw.includes(d));
}

function str(value: unknown): string {
  return typeof value === "string" ? value : value == null ? "" : String(value);
}

export interface CardView {
  group: Group;
  /** Lower is more urgent. */
  rank: number;
  key: string;
  badge: string;
  tone: Tone;
  title: string;
  headline: string;
  since: string;
  waitVerb: string;
}

export function cardView(item: InboxItem): CardView {
  const meta = (item.meta || {}) as Record<string, unknown>;
  const since = str(meta.waiting_since) || item.created_at || str(meta.updated_at);
  switch (item.type) {
    case "stuck_step": {
      const reason = str(meta.reason);
      const workOrder = str(meta.work_order);
      const decisions = stuckDecisionsOf(meta);
      const codingRun = decisions.includes("revise");
      const question = reason === "ticket_not_ready";
      return {
        group: "now",
        rank: 0,
        key: str(meta.ticket_key) || (workOrder && workOrder !== "this work order" ? workOrder : "Ticket"),
        badge: question ? "Questions" : "Decision",
        tone: question ? "orange" : "red",
        title: str(meta.ticket_title) || humanStep(str(meta.step_name)) || item.title,
        headline: plainReason(reason, codingRun),
        since,
        waitVerb: "Waiting",
      };
    }
    case "workflow_gate": {
      const step = str(meta.step_name) || item.title;
      const reply = (meta.reply || {}) as { kind?: string };
      const question = reply.kind === "answer";
      return {
        group: "now",
        rank: 0,
        key: str(meta.program_label) || item.subtitle?.replace(/^Program\s+/, "") || "Program",
        badge: question ? "Questions" : reply.kind === "repo" ? "Choose" : "Approval",
        tone: "orange",
        title: GATE_TITLE[step] || humanStep(step),
        headline: question
          ? "Waiting for answers before building"
          : reply.kind === "repo"
            ? "Pick the repository to work in"
            : "Waiting for your approval to continue",
        since,
        waitVerb: "Waiting",
      };
    }
    case "tool_approval":
      return {
        group: "now",
        rank: 0,
        key: "Tool request",
        badge: "Approval",
        tone: "orange",
        title: item.title,
        headline: item.subtitle || "An agent asks to run a tool",
        since,
        waitVerb: "Waiting",
      };
    case "paused":
      return {
        group: "now",
        rank: 1,
        key: "Paused",
        badge: "Paused",
        tone: "grey",
        title: item.title,
        headline: item.subtitle || "Waiting for someone to resume it",
        since,
        waitVerb: "Paused for",
      };
    case "knowledge_note":
      return {
        group: "later",
        rank: 2,
        key: "Lesson",
        badge: "Suggested",
        tone: "grey",
        title: item.title,
        headline: "A lesson learned from recent tickets",
        since,
        waitVerb: "Suggested",
      };
    case "skill_draft":
      return {
        group: "later",
        rank: 2,
        key: "Skill",
        badge: "Suggested",
        tone: "grey",
        title: item.title,
        headline: item.subtitle || "A proposed skill",
        since,
        waitVerb: "Suggested",
      };
    case "improvement_proposal":
      return {
        group: "later",
        rank: 2,
        key: "Improvement",
        badge: "Suggested",
        tone: "grey",
        title: item.title,
        headline: item.subtitle || "A proposed improvement to the harness",
        since,
        waitVerb: "Suggested",
      };
    case "pending_proposal":
    default:
      return {
        group: "later",
        rank: 3,
        key: "Chat offer",
        badge: "Waiting in chat",
        tone: "grey",
        title: item.title,
        headline: item.subtitle || "Waiting for a yes or no in chat",
        since,
        waitVerb: "Waiting",
      };
  }
}

/** "Waiting 2 h 10 m" (or "Suggested 3 d 04 h ago" for suggestions). */
export function waitedFor(view: CardView, now = Date.now()): string {
  const text = waitedText(view.since, now, view.waitVerb);
  if (!text) return "";
  return view.waitVerb === "Suggested" ? `${text} ago` : text;
}

function age(view: CardView): number {
  const at = new Date(view.since).getTime();
  return Number.isNaN(at) ? Number.MAX_SAFE_INTEGER : at;
}

/** Decisions above suggestions; within each group the most urgent, then the longest waiting, first. */
export function groupItems(items: InboxItem[]): { now: InboxItem[]; later: InboxItem[] } {
  const viewed = items.map((item) => ({ item, view: cardView(item) }));
  viewed.sort((a, b) => a.view.rank - b.view.rank || age(a.view) - age(b.view));
  return {
    now: viewed.filter((v) => v.view.group === "now").map((v) => v.item),
    later: viewed.filter((v) => v.view.group === "later").map((v) => v.item),
  };
}

/** Why a coding step is waiting and what each decision does, without internal names. Only a
 * revision limit means the automatic revisions are used up; a failed first run is not. */
export function stuckSummary(reason: string, workOrder: string, step: string): string {
  const who = workOrder && workOrder !== "this work order" ? workOrder : "This ticket";
  const where = step ? ` at the ${step.toLowerCase()} step` : "";
  switch (reason) {
    case "revision_limit":
      return `${who} stopped${where} after using all automatic revisions. Revise again gives the coding agent a fresh set of revisions, accept continues the delivery as it is, and stop ends the work on it.`;
    case "run_limit":
      return `${who} stopped${where} after reaching the limit of coding runs for one ticket. Revise runs it again anyway, with your note; stop ends the work on it.`;
    case "failed_run":
      return `${who}'s coding run failed${where} (it has not run out of revisions). It may be retried on its own; Revise runs it again now, with your note if you add one, and stop ends the work on it.`;
    case "conflicting_feedback":
    case "disputed_upheld":
      return `${who} stopped${where} because the reviewer and the tests (or QA) ask for opposite changes. Revise with a note on which way to go, accept continues as it is, and stop ends the work on it.`;
    case "ticket_not_ready":
      return `${who} is waiting${where} for answers to its open questions before it can be built.`;
    default:
      return `${who} stopped${where} and is waiting for your decision. Revise runs it again with your note, accept continues as it is, and stop ends the work on it.`;
  }
}

/** The decision a recommendation leaves as the other choice: revise <-> accept, retry <-> accept. */
export function alternativeDecision(recommended: StuckDecision, allowed: StuckDecision[]): StuckDecision | null {
  const order: StuckDecision[] =
    recommended === "accept" ? ["revise", "retry"] : recommended === "stop" ? ["revise", "retry", "accept"] : ["accept", "revise", "retry"];
  return order.find((d) => d !== recommended && allowed.includes(d)) || null;
}

/** "PROJ-45 pull request" for a PR link, "Pull request #18" when the ticket is unknown. */
export function pullRequestLabel(url: string, key = ""): string {
  if (key) return `${key} pull request`;
  const number = /\/pull\/(\d+)/.exec(url)?.[1];
  return number ? `Pull request #${number}` : "Pull request";
}
