/**
 * Extra gateway answers for review screenshots only (e2e/screenshots.capture.ts with
 * SHOTS_FIXTURES=review): one Inbox item of each main kind, a busier Live → Now, and a program
 * board with tickets. The e2e suite never loads this file.
 */
import type { BoardResponse, InboxItem, LiveItem, LiveResponse } from "../src/api/types";
import { PROGRAM_ID, REPO, inboxItems, liveResponse, stuckItem } from "./fixtures";
import { RUNNING_PROGRAM_ID } from "./fixtures.programs";

function ago(seconds: number): string {
  return new Date(Date.now() - seconds * 1000).toISOString();
}

const questionItem: InboxItem = {
  type: "workflow_gate",
  id: "task-gate-ready-2",
  title: "await_ready",
  subtitle: "DEMO-19 · Export reading lists",
  created_at: ago(3 * 3600),
  meta: {
    program_id: PROGRAM_ID,
    task_id: "task-gate-ready-2",
    step_name: "await_ready",
    waiting_on: { kind: "question", since: ago(3 * 3600) },
    reply: { kind: "answer" },
    question: "Should the export include books that are on loan right now?",
  },
};

const recommendedStuck: InboxItem = {
  ...stuckItem,
  id: "task-review-9",
  title: "DEMO-21 · code_review",
  meta: {
    ...stuckItem.meta,
    workflow_id: "wf-demo-21",
    task_id: "task-review-9",
    work_order: "DEMO-21",
    ticket_key: "DEMO-21",
    reason: "conflicting_feedback",
    decisions: ["revise", "retry", "accept", "stop"],
    error: "Code review asks to restore the shared test helper; the tests pass either way.",
    feedback: "Restored the fixture, then the reviewer flagged the same line again.",
    arbiter: {
      current: true,
      reason: "The reviewer and the tests disagree about a shared test helper the ticket does not cover.",
      why: "The change to the shared fixture is outside the ticket's scope.",
      recommendation: { action: "revise", guidance: "Restore the shared test helper to the base version and keep the ticket's own tests." },
      actions: [{ action: "revise", reason: "first disagreement", at: ago(5400) }],
    },
  },
};

const toolApproval: InboxItem = {
  type: "tool_approval",
  id: "appr-31",
  title: "Run database migration on staging",
  subtitle: "Requested by the coding agent",
  created_at: ago(900),
  meta: { workflow_id: "wf-demo-14" },
};

const improvementItem: InboxItem = {
  type: "improvement_proposal",
  id: "14",
  title: "Ask for a test when fixing a date bug",
  subtitle: "Seen on 3 tickets",
  created_at: ago(2 * 86400),
  meta: {
    proposal: {
      id: 14,
      type: "skill_edit",
      status: "awaiting_approval",
      target: "skills/fix-bug/SKILL.md",
      title: "Ask for a test when fixing a date bug",
      summary: "Date fixes came back from QA three times without a regression test.",
      pattern_key: "date-fix-no-test",
      metric: "autonomy",
      expected_effect: "Fewer QA round trips on date bugs.",
      risk: "Slightly longer coding runs.",
      change: { diff: "--- a/skills/fix-bug/SKILL.md\n+++ b/skills/fix-bug/SKILL.md\n@@ -4,3 +4,4 @@\n Reproduce the bug first.\n+When the bug is about dates or time zones, add a regression test.\n Keep the fix small.\n" },
      evidence: { tickets: 3, pattern: "date-fix-no-test", examples: ["DEMO-8 came back from QA twice", "DEMO-12 missed a daylight-saving case"], refs: [{ jira_issue_key: "DEMO-8", pr_url: `https://github.com/${REPO}/pull/30` }, { jira_issue_key: "DEMO-12" }] },
      evaluation: { status: "passed", scores: { current: { blocks: 6, caught: 4, catch_rate: 0.67, passes: 4, false_blocks: 1, false_block_rate: 0.25, agreement: 0.7 }, candidate: { blocks: 6, caught: 6, catch_rate: 1, passes: 4, false_blocks: 0, false_block_rate: 0, agreement: 0.9 } } },
      canary: { variant: "proposal-14", share: 0.5, started_at: ago(6 * 86400), latest: { checked_at: ago(3600),
        candidate: { tickets: 8, finished: 8, merged: 8, autonomy_rate: 0.75, problem_rate: 0, tickets_with_problems: 0, cost_median_usd: 1.9 },
        control: { tickets: 8, finished: 8, merged: 7, autonomy_rate: 0.5, problem_rate: 0.12, tickets_with_problems: 1, cost_median_usd: 1.7 },
        decision: { action: "promote", reason: "8/8 tried and 8/8 not tried finished; tried merged more without a person." } } },
      cost_usd: 2.25,
    },
  },
};

const noteItem: InboxItem = {
  type: "knowledge_note",
  id: "note-77",
  title: "Time zones in due dates",
  subtitle: "Suggested from 2 tickets",
  created_at: ago(86400),
  meta: {
    note: { id: "note-77", version: 1, title: "Time zones in due dates", body: "Compute loan due dates in the library's time zone, never the server's.", why: "Two tickets failed QA on this.", kind: "howto", scope: "project", proposal_action: "add" },
    evidence: [{ type: "drafted_from", excerpt: "failed_run: due date off by one day" }, { type: "pr", url: `https://github.com/${REPO}/pull/41` }],
  },
};

export function reviewInboxItems(): InboxItem[] {
  return [...inboxItems(), recommendedStuck, questionItem, toolApproval, improvementItem, noteItem];
}

export function reviewToolApproval(id: string) {
  return id === toolApproval.id
    ? { id, summary: "Apply migration 0042_add_loan_reminders to the staging database.", requester: "coding agent", command: "npm run db:migrate -- --env staging", workflow_id: "wf-demo-14", created_at: ago(900) }
    : undefined;
}

function liveItem(over: Partial<LiveItem>): LiveItem {
  const base = liveResponse().items[0];
  return { ...base, ...over };
}

export function reviewLiveResponse(): LiveResponse {
  const base = liveResponse();
  return {
    ...base,
    capacity: { running: 2, queued: 1, limit: 4 },
    items: [
      liveItem({ title: "Add a due-date reminder to loans", stage: 1, health: "ok", status_line: "Running tests · npm test", attempt: 2 }),
      liveItem({
        workflow_id: "wf-demo-21",
        jira_issue_key: "DEMO-21",
        title: "Show overdue loans on the dashboard",
        health: "you",
        stage: 2,
        waiting_on: "you",
        stuck_task_id: "task-review-9",
        status_line: "Code review and the tests disagree",
        in_step_seconds: 2 * 3600 + 600,
        coding_job: null,
        attempt: 3,
      }),
      liveItem({
        workflow_id: "wf-demo-17",
        jira_issue_key: "DEMO-17",
        title: "Search the catalogue by author",
        health: "loop",
        stage: 2,
        health_reason: "Code review raised the same point in attempts 3, 4 and 5",
        status_line: "Revising after code review",
        attempt: 5,
        coding_job: null,
      }),
      liveItem({
        workflow_id: "wf-demo-23",
        jira_issue_key: "DEMO-23",
        title: "Export reading lists as CSV",
        health: "queued",
        stage: -1,
        waiting_on: "queue",
        status_line: "Queued for a coding slot",
        coding_job: null,
        attempt: undefined,
        pr_url: "",
        in_step_seconds: 300,
      }),
    ],
    finished: [
      { workflow_id: "wf-demo-9", program_id: PROGRAM_ID, jira_issue_key: "DEMO-9", label: "DEMO-9", title: "Barcode scanning for returns", outcome: "merged", finished_at: ago(1800), pr_url: `https://github.com/${REPO}/pull/39` },
      { workflow_id: "wf-demo-10", program_id: PROGRAM_ID, jira_issue_key: "DEMO-10", label: "DEMO-10", title: "Fix the late-fee rounding", outcome: "stopped", finished_at: ago(5400), pr_url: "" },
    ],
  };
}

export function reviewBoard(programId: string): BoardResponse | undefined {
  if (programId !== RUNNING_PROGRAM_ID) return undefined;
  const live = reviewLiveResponse().items;
  return {
    generated_at: new Date().toISOString(),
    program_id: programId,
    columns: ["waiting_on_blockers", "ready", "coding", "in_review", "waiting_for_you", "done"],
    parallel_limit: 2,
    paused: null,
    items: [
      { key: "DEMO-14", title: "Add a due-date reminder to loans", column: "coding", blocked_by: [], item: { ...live[0], program_id: programId } as BoardResponse["items"][0]["item"] },
      { key: "DEMO-21", title: "Show overdue loans on the dashboard", column: "waiting_for_you", blocked_by: [], item: { ...live[1], program_id: programId } as BoardResponse["items"][0]["item"] },
      { key: "DEMO-23", title: "Export reading lists as CSV", column: "waiting_on_blockers", blocked_by: ["DEMO-14"], item: null },
      { key: "DEMO-25", title: "Email a weekly summary", column: "ready", blocked_by: [], item: null },
      { key: "DEMO-9", title: "Barcode scanning for returns", column: "done", blocked_by: [], item: { ...live[0], workflow_id: "wf-demo-9", elapsed_seconds: 5400, program_id: programId } as BoardResponse["items"][0]["item"] },
    ],
    totals: [
      { category: "coding", label: "Coding", seconds: 5400, share: 0.5 },
      { category: "review", label: "Code review", seconds: 2700, share: 0.25 },
      { category: "ci", label: "CI checks", seconds: 1620, share: 0.15 },
      { category: "decision", label: "Waiting for a decision", seconds: 1080, share: 0.1 },
    ],
  };
}
