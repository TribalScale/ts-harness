/**
 * Gateway responses for the Live page's Files, History and Metrics tabs (browser tests and
 * design-review screenshots), in the shapes src/api/types.ts describes. Neutral sample data:
 * tickets PROJ-*, repositories org/web and org/api.
 */
import type {
  FileEvent,
  FileEventDetail,
  FileEventList,
  HistoryItem,
  HistoryResponse,
  ImprovementsResponse,
  MetricsResponse,
  MetricsSummary,
  MetricsTicket,
  TimelineBar,
} from "../src/api/types";

const PROGRAM = "prog-sample-0001";

function ago(seconds: number): string {
  return new Date(Date.now() - seconds * 1000).toISOString();
}

// --- Files ----------------------------------------------------------------------------------------

function fileEvent(id: number, extra: Partial<FileEvent>): FileEvent {
  return {
    id,
    job_id: "job-12",
    at: ago(60),
    kind: "edited",
    path: "src/App.tsx",
    file_count: 1,
    additions: 4,
    deletions: 1,
    step: "Writing code",
    actor: "agent",
    truncated: false,
    binary: false,
    masked: false,
    work_order_id: "PROJ-12",
    program_id: PROGRAM,
    workflow_id: "wf-proj-12",
    job_status: "running",
    ticket_title: "Show a due date on each loan",
    ...extra,
  };
}

export function fileEvents(): FileEventList {
  const second = { job_id: "job-15", work_order_id: "PROJ-15", workflow_id: "wf-proj-15", ticket_title: "Let readers export their reading list", job_status: "succeeded" };
  const events = [
    fileEvent(108, { kind: "edited", path: "src/loans/LoanCard.tsx", additions: 18, deletions: 3, at: ago(40) }),
    fileEvent(107, { kind: "created", path: "src/loans/dueDate.ts", additions: 42, deletions: 0, at: ago(150) }),
    fileEvent(106, { kind: "created", path: "src/loans/dueDate.test.ts", additions: 61, deletions: 0, at: ago(200), step: "Testing" }),
    fileEvent(105, { ...second, kind: "edited", path: "src/export/csv.ts", additions: 9, deletions: 2, at: ago(720), step: "Fixing review comments" }),
    fileEvent(104, { ...second, kind: "deleted", path: "src/export/legacyExport.ts", additions: 0, deletions: 57, at: ago(900) }),
    fileEvent(103, { ...second, kind: "renamed", from_path: "src/export/list.ts", path: "src/export/readingList.ts", additions: 0, deletions: 0, at: ago(1100) }),
  ];
  return { events, next_after: 108 };
}

export function fileEventDetail(id: string): FileEventDetail {
  const event = fileEvents().events.find((e) => String(e.id) === id) || fileEvents().events[0];
  return {
    event: {
      ...event,
      excerpt:
        "--- a/src/loans/LoanCard.tsx\n+++ b/src/loans/LoanCard.tsx\n@@ -12,6 +12,9 @@\n   return (\n     <Card>\n-      <Title>{loan.book}</Title>\n+      <Title>{loan.book}</Title>\n+      <DueDate value={loan.dueAt} />\n     </Card>",
    },
    history: [event, { ...event, id: event.id - 10, at: ago(1500), additions: 2, deletions: 0 }],
    failed_checks: [],
    pr_url: "https://github.com/org/web/pull/31",
  };
}

// --- History --------------------------------------------------------------------------------------

function bar(label: string, category: TimelineBar["category"], startAgo: number, seconds: number): TimelineBar {
  return { task_id: `${label}-${startAgo}`, step_name: label, label, category, status: "succeeded", run: 1, start: ago(startAgo), end: ago(startAgo - seconds), seconds, open: false };
}

function finished(key: string, title: string, extra: Partial<HistoryItem>): HistoryItem {
  return {
    workflow_id: `wf-${key.toLowerCase()}`,
    workflow_type: "implement_jira_ticket",
    label: "Build the reading list and loans app",
    state: "Done",
    kind: "done",
    current_step: "",
    revisions: 0,
    attempt: 1,
    pr_url: `https://github.com/org/web/pull/${key.replace(/\D/g, "")}`,
    stuck_task_id: "",
    coding_job: null,
    jira_issue_key: key,
    title,
    waiting_on: "done",
    in_step_since: "",
    in_step_seconds: 0,
    started_at: ago(30000),
    elapsed_seconds: 5400,
    stronger_model: false,
    timeline: [bar("Coding", "coding", 9000, 2400), bar("CI checks", "ci", 6600, 600), bar("Code review", "review", 6000, 900), bar("Waiting for merge", "merge", 5100, 1500)],
    program_id: PROGRAM,
    program_label: "Build the reading list and loans app",
    project: "PROJ",
    repo: "org/web",
    outcome: "merged",
    decided_by: "sam",
    finished_at: ago(3600),
    cost_usd: 3.4,
    ...extra,
  };
}

export function history(): HistoryResponse {
  const items = [
    finished("PROJ-11", "Add a search box to the catalogue", { finished_at: ago(1800), elapsed_seconds: 7800, revisions: 1, attempt: 2, cost_usd: 5.12 }),
    finished("PROJ-9", "Send a reminder two days before a loan is due", { repo: "org/api", finished_at: ago(3 * 3600), elapsed_seconds: 4100, cost_usd: 2.85 }),
    finished("PROJ-8", "Show the reader's borrowing history", { outcome: "accepted", finished_at: ago(5 * 3600), elapsed_seconds: 15600, revisions: 3, attempt: 4, cost_usd: 9.4 }),
    finished("PROJ-7", "Mark a book as lost", { outcome: "stopped", repo: "org/api", finished_at: ago(26 * 3600), elapsed_seconds: 21000, revisions: 5, attempt: 6, cost_usd: 14.75 }),
    finished("PROJ-6", "Rename shelves to collections", { outcome: "cancelled", finished_at: ago(2 * 86400), elapsed_seconds: 900, cost_usd: 0.42 }),
    finished("PROJ-5", "Import books from a spreadsheet", { outcome: "failed", repo: "org/api", finished_at: ago(3 * 86400), elapsed_seconds: 3000, revisions: 1, attempt: 2, cost_usd: null }),
  ];
  return {
    generated_at: new Date().toISOString(),
    days: 14,
    items,
    total: items.length,
    facets: { projects: ["PROJ"], repos: ["org/api", "org/web"], outcomes: ["merged", "accepted", "stopped", "cancelled", "failed"] },
  };
}

// --- Metrics --------------------------------------------------------------------------------------

function summary(): MetricsSummary {
  return {
    tickets: 12, finished: 11, merged: 9, first_try: 5, first_try_rate: 0.455,
    revisions: { median: 1, mean: 1.4, max: 5, total: 15, by_trigger: { code_review: 8, ci: 4, qa: 2, guided: 1 } },
    time_to_merge_seconds: { median: 9900, mean: 12400, max: 30000 },
    you_seconds: 40000, agent_seconds: 90000, you_share: 0.31, coding_runs: 26, reviewed_runs: 0,
    review_catch_rate: null, review_fixed: 0, gate_compared: 0, gate_disagreed: 0, gate_disagreement_rate: null,
    cost_usd: { median: 3.9, total: 52.3 }, strong_cost_share: 0.22, lost_jobs: 1,
    autonomy: { autonomous: 7, rate: 0.636, merged_share: 0.778, intervened: 4, by_kind: { decision_retry: 2, revise_grant: 1, pr_changes_requested: 1 } },
    guard: {
      window_days: 14, merged: 9, tickets_with_problems: 1, problem_rate: 0.111, fully_checked: 7, window_open: 2,
      signals: {
        reverts: { count: 0, checked: 9, unknown: 0 },
        jira_bugs: { count: 1, checked: 9, unknown: 0 },
        smoke_failures: { count: 0, checked: 7, unknown: 2 },
        arbiter_overruled: { count: 1, checked: 9, unknown: 0 },
      },
    },
  };
}

function metricsTicket(key: string, extra: Partial<MetricsTicket>): MetricsTicket {
  return {
    workflow_id: `wf-${key.toLowerCase()}`, program_id: PROGRAM, program_label: "Build the reading list and loans app",
    jira_issue_key: key, label: key, pr_url: "", project: "PROJ", repo: "org/web", outcome: "merged", finished_at: ago(7200),
    revisions: 0, revisions_by_trigger: {}, first_try: true, time_to_merge_seconds: 8000, you_seconds: 1200, agent_seconds: 5000,
    coding_runs: 1, reviewed_runs: 0, review_fixed: 0, gate_compared: 0, gate_disagreed: 0, cost_usd: 2.1, strong_cost_usd: 0,
    lost_jobs: 0, interventions: [], autonomous: true, ...extra,
  };
}

export function metrics(): MetricsResponse {
  return {
    generated_at: new Date().toISOString(),
    days: 14,
    include_running: false,
    summary: summary(),
    weekly: [
      { week: "2026-11-23", tickets: 5, first_try_rate: 0.4, autonomy_rate: 0.5, revisions_mean: 1.8 },
      { week: "2026-11-30", tickets: 6, first_try_rate: 0.5, autonomy_rate: 0.67, revisions_mean: 1.2 },
    ],
    tickets: [
      metricsTicket("PROJ-7", { title: "Mark a book as lost", outcome: "stopped", revisions: 5, revisions_by_trigger: { code_review: 3, ci: 2 }, first_try: false, time_to_merge_seconds: null, you_seconds: 9000, cost_usd: 14.75, interventions: ["decision_stop"], autonomous: false, repo: "org/api" }),
      metricsTicket("PROJ-8", { title: "Show the reader's borrowing history", outcome: "accepted", revisions: 3, revisions_by_trigger: { code_review: 2, qa: 1 }, first_try: false, time_to_merge_seconds: null, cost_usd: 9.4, interventions: ["accepted_by_person"], autonomous: false }),
      metricsTicket("PROJ-11", { title: "Add a search box to the catalogue", revisions: 1, revisions_by_trigger: { code_review: 1 }, first_try: false, time_to_merge_seconds: 7800, cost_usd: 5.12 }),
      metricsTicket("PROJ-9", { title: "Send a reminder two days before a loan is due", cost_usd: 2.85, time_to_merge_seconds: 4100, repo: "org/api" }),
    ],
    facets: { projects: ["PROJ"], repos: ["org/api", "org/web"], group_keys: ["models.coding", "variants.pre_push"] },
    improvement_budget: { month: "2026-12", cap_usd: 150, spent_usd: 18.4, remaining_usd: 131.6, paused: false, by_purpose: {}, available: true },
    harness_loop: { settings: { repo: "", branch: "dev", file_issues: false, self_fix: false, problems: [] }, available: true, problems: [], issues: [] },
  };
}

export function improvements(): ImprovementsResponse {
  const base = { target: "", summary: "", pattern_key: "p", metric: "autonomy", expected_effect: "", risk: "", change: {}, evidence: { tickets: 3 } };
  return {
    available: true,
    budget: { month: "2026-12", cap_usd: 150, spent_usd: 18.4, remaining_usd: 131.6, paused: false, by_purpose: {}, available: true },
    rules: {
      replay: { cases: 10, min_each: 3, catch_margin: 0.1 },
      canary: { share: 0.5, min_tickets: 8, autonomy_margin: 0.125, max_days: 45, enabled: true },
    },
    proposals: [
      { ...base, id: 14, type: "skill_edit", status: "canary", title: "Ask for a test when fixing a date bug", evaluation: { status: "passed" }, cost_usd: 2.25,
        canary: { variant: "proposal-14", share: 0.5, started_at: ago(6 * 86400), latest: { checked_at: ago(3600),
          candidate: { tickets: 4, finished: 4, merged: 4, autonomy_rate: 0.75, problem_rate: 0, tickets_with_problems: 0 },
          control: { tickets: 5, finished: 5, merged: 4, autonomy_rate: 0.6, problem_rate: 0, tickets_with_problems: 0 },
          decision: { action: "wait", reason: "4/8 tried and 5/8 not tried finished" } } } },
      { ...base, id: 12, type: "knowledge_note", status: "promoted", title: "Note: the catalogue API pages at 50", evaluation: { status: "not_needed" }, cost_usd: 0.3 },
      { ...base, id: 11, type: "setting_change", status: "rejected", title: "Run the full test suite on every revision", evaluation: { status: "failed" }, cost_usd: 1.1 },
    ],
  };
}
