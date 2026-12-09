import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { jsonResponse, mockFetch, renderPage } from "../test/render";
import { LivePage } from "./LivePage";
import { setPermissions } from "../auth/session";
import { stripAnsi } from "./liveFormat";

const bar = (step: string, category: string, seconds: number, open = false) => ({
  task_id: step, step_name: step, label: step, category, status: "succeeded", run: 1, start: "", end: "", seconds, open,
});

const item = (key: string, extra: Record<string, unknown> = {}) => ({
  workflow_id: `wf-${key}`, workflow_type: "implement_jira_ticket", label: key, state: "Code review running", kind: "running",
  current_step: "code_review", revisions: 0, pr_url: `https://github.com/o/r/pull/${key.slice(-2)}`, stuck_task_id: "",
  coding_job: null, jira_issue_key: key, waiting_on: "agent", in_step_since: "", in_step_seconds: 240, started_at: "",
  elapsed_seconds: 2880, stronger_model: false, program_id: "p1",
  program_label: "Build the scheduling app from the attached PRD and keep it in sync with Jira",
  timeline: [bar("deliver_work_order", "coding", 1500), bar("await_pr_checks", "ci", 300), bar("code_review", "review", 240, true)],
  paused: null, held: "", health: "ok", health_reason: "", stage: 2, stage_label: "Code review",
  status_line: "Code review in progress", attempt: 1,
  attempt_detail: { review_revisions: 0, check_revisions: 0, revision_ceiling: 8, person_runs: 0 },
  ...extra,
});

const now = new Date();
const minutesAgo = (m: number) => new Date(now.getTime() - m * 60000).toISOString();

const ITEMS = [
  item("PROJ-56", {
    title: "Move a run between days on the schedule", health: "you", waiting_on: "you", kind: "stuck", stuck_task_id: "t56",
    status_line: "Code review and QA ask for opposite changes; needs your decision", in_step_seconds: 7800, elapsed_seconds: 20400,
    attempt: 4,
  }),
  item("PROJ-52", {
    title: "Drag a lane card onto another lane", health: "loop", stage: 0, stage_label: "Building", current_step: "deliver_work_order",
    health_reason: "Code review raised the same point in attempts 3, 4 and 5",
    status_line: "Attempt 6 on the same code review point · writing code", revisions: 12, attempt: 13, stronger_model: true,
    attempt_detail: { review_revisions: 12, check_revisions: 1, revision_ceiling: 8, person_runs: 5 },
    coding_job: {
      id: "j52", status: "running", last_output: "\u001b[32m✓\u001b[0m lane.test.ts [0m", started_at: minutesAgo(3), created_at: minutesAgo(4),
      model: "claude-opus-5-5",
      progress: { phase: "coding", phase_seconds: 157, detail: "", done: { setup: 23 }, steps: {} },
    },
  }),
  item("PROJ-60", {
    title: "Preview a plan before publishing it", stage: 1, stage_label: "Testing", current_step: "deliver_work_order",
    status_line: "Running tests · re-checking 2 fixed tests", in_step_seconds: 660, elapsed_seconds: 3720,
  }),
  item("PROJ-45", {
    title: "Import the standards workbooks", health: "queued", waiting_on: "queue", stage: -1, stage_label: "", attempt: 1,
    status_line: "Waiting for a free builder; starts when one is free", in_step_seconds: 360, pr_url: "",
  }),
];

const STORY = {
  workflow_id: "wf", generated_at: "", started_at: "", cost_usd: 14.2, model_cost_usd: 14.2, compute_cost_usd: 0.86,
  total_cost_usd: 15.06, compute_runs: 6, compute_minutes: 120, current_run: null, totals: [],
  time_split: [
    { key: "setup", label: "Setting up", seconds: 60, share: 0.06 },
    { key: "code", label: "Writing code", seconds: 280, share: 0.28 },
    { key: "testing", label: "Testing", seconds: 580, share: 0.58 },
    { key: "review", label: "Review", seconds: 80, share: 0.08 },
  ],
  events: [
    { at: "2026-01-02T10:45:00Z", kind: "coding", title: "Revision 12", status: "ok", model: "Opus", seconds: 700, cost_usd: 1.1,
      worker: { cpus: 2, memory_mb: 4096, test_workers: 1 } },
  ],
};

function live(extra: Record<string, unknown> = {}) {
  return {
    generated_at: "", capacity: { running: 2, queued: 1, limit: 3 }, paused: null, items: ITEMS,
    finished: [
      { workflow_id: "f1", program_id: "p1", jira_issue_key: "PROJ-51", label: "PROJ-51", title: "Schedule blocks show progress",
        outcome: "merged", finished_at: minutesAgo(1), pr_url: "" },
      { workflow_id: "f2", program_id: "p1", jira_issue_key: "PROJ-50", label: "PROJ-50", title: "Machine list loads",
        outcome: "done", finished_at: minutesAgo(2), pr_url: "" },
      { workflow_id: "f3", program_id: "p1", jira_issue_key: "PROJ-40", label: "PROJ-40", title: "Yesterday's ticket",
        outcome: "merged", finished_at: new Date(now.getTime() - 30 * 3600000).toISOString(), pr_url: "" },
    ],
    up_next: [],
    ...extra,
  };
}

function serve(body: unknown) {
  mockFetch((url) => {
    if (url === "/admin/live") return jsonResponse(body);
    if (url.startsWith("/admin/programs/p1/tickets/")) return jsonResponse(STORY);
    if (url.startsWith("/admin/coding-jobs/j52/files"))
      return jsonResponse({ events: [{ id: 7, kind: "edited", path: "src/Lane.tsx", at: minutesAgo(1), additions: 41, deletions: 6 }], next_after: 7 });
    if (url.includes("/amendments")) return jsonResponse({ amendments: [] });
    if (url.includes("/admin/auth/config"))
      return jsonResponse({ mode: "static", authenticated: true, roles: ["admin"], permissions: ["view", "approve_gate"] });
    return jsonResponse({});
  });
}

function setPhone(matches: boolean) {
  Object.defineProperty(window, "matchMedia", {
    configurable: true,
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches, media: query, onchange: null, addEventListener: vi.fn(), removeEventListener: vi.fn(),
      addListener: vi.fn(), removeListener: vi.fn(), dispatchEvent: vi.fn(),
    })),
  });
}

afterEach(() => {
  vi.restoreAllMocks();
  setPhone(false);
});

const row = (key: string) => screen.getByText(new RegExp(`^${key}$`)).closest("li") as HTMLElement;

describe("Live Now tab", () => {
  it("shows the summary, each ticket's own title, health, progress step and times", async () => {
    serve(live());
    renderPage(<LivePage />);
    expect(await screen.findByText("Preview a plan before publishing it")).toBeInTheDocument();
    // The ticket's title, not the program's request.
    expect(screen.queryByText(/Build the scheduling app/)).not.toBeInTheDocument();
    const summary = screen.getByLabelText("Summary");
    expect(summary).toHaveTextContent("2being built");
    expect(summary).toHaveTextContent("1waiting for you");
    expect(summary).toHaveTextContent("1going in circles");
    expect(summary).toHaveTextContent("1merged today");
    expect(screen.getByLabelText("Coding capacity")).toHaveTextContent("2 of 3 coding jobs running");
    expect(within(row("PROJ-56")).getByText("Waiting for you")).toBeInTheDocument();
    expect(within(row("PROJ-52")).getByText("Going in circles")).toBeInTheDocument();
    expect(within(row("PROJ-60")).getByText("On track")).toBeInTheDocument();
    expect(within(row("PROJ-45")).getByText("Queued", { selector: '[data-testid="now-health"] *' })).toBeInTheDocument();
    // The five-step bar names the current step as its text equivalent.
    const progress = within(row("PROJ-60")).getByRole("list", { name: "Progress: step 2 of 5, Testing" });
    expect(within(progress).getByText("Testing").closest("li")).toHaveAttribute("aria-current", "step");
    expect(within(row("PROJ-45")).getByRole("list", { name: "Progress: not started yet" })).toBeInTheDocument();
    expect(within(row("PROJ-60")).getByText("Running tests · re-checking 2 fixed tests")).toBeInTheDocument();
    expect(within(row("PROJ-60")).getByText("11 m 00 s in this step")).toBeInTheDocument();
    expect(within(row("PROJ-60")).getByText("1 h 02 m in total")).toBeInTheDocument();
    // A long wait for a person looks urgent.
    expect(within(row("PROJ-56")).getByText("2 h 10 m waiting")).toHaveAttribute("data-urgent", "true");
    expect(within(row("PROJ-56")).getByRole("link", { name: "Decide" })).toHaveAttribute("href", "#/inbox/stuck_step/t56");
    expect(within(row("PROJ-45")).getByText("Queued", { selector: '[data-testid="now-in-step"]' })).toBeInTheDocument();
    // No raw terminal output on the collapsed row.
    expect(screen.queryByText(/lane\.test\.ts/)).not.toBeInTheDocument();
    expect(document.body.textContent).not.toContain("OpenCode");
  });

  it("filters by health with counts", async () => {
    const user = userEvent.setup();
    serve(live());
    renderPage(<LivePage />);
    await screen.findByText("Preview a plan before publishing it");
    const filters = screen.getByRole("group", { name: "Filter tickets" });
    expect(within(filters).getByRole("button", { name: "All 4" })).toHaveAttribute("aria-pressed", "true");
    await user.click(within(filters).getByRole("button", { name: "Needs attention 2" }));
    const rows = within(screen.getByRole("list", { name: "Tickets" })).getAllByRole("article");
    expect(rows.map((r) => r.querySelector('[data-testid="now-key"]')?.textContent)).toEqual(["PROJ-56", "PROJ-52"]);
    await user.click(within(filters).getByRole("button", { name: "On track 1" }));
    expect(within(screen.getByRole("list", { name: "Tickets" })).getAllByRole("article")).toHaveLength(1);
    await user.click(within(filters).getByRole("button", { name: "Queued 1" }));
    expect(screen.getByText("Import the standards workbooks")).toBeInTheDocument();
    expect(screen.queryByText("Preview a plan before publishing it")).not.toBeInTheDocument();
  });

  it("expands a looping ticket: why, its steps, the numbers, where the time went, cost, files and every action", async () => {
    const user = userEvent.setup();
    setPermissions(["view", "approve_gate"]);
    serve(live());
    renderPage(<LivePage />);
    await screen.findByText("Drag a lane card onto another lane");
    const card = row("PROJ-52");
    const toggle = within(card).getByRole("button", { name: "Show steps for PROJ-52" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    await user.click(within(card).getByRole("button", { name: "See why" }));
    expect(within(card).getByRole("button", { name: "Hide steps for PROJ-52" })).toHaveAttribute("aria-expanded", "true");
    expect(within(card).getByText("Code review raised the same point in attempts 3, 4 and 5.")).toBeInTheDocument();
    const run = within(card).getByLabelText("Current coding run");
    expect(run).toHaveTextContent("Attempt 13 on Opus");
    expect(run).toHaveTextContent("Setting up23 s");
    expect(run).toHaveTextContent("Writing code2 m 37 s");
    // The numbers behind the attempt stay available, without "13 of 8".
    expect(card).toHaveTextContent(
      "Attempt 13 · revisions for review and QA findings: 12 (automatic ones stop at 8) · revisions for failed checks: 1 · runs a person approved: 5 · stronger model",
    );
    expect(card).not.toHaveTextContent("of 8");
    expect(card).toHaveTextContent("Program: Build the scheduling app");
    const split = await within(card).findByLabelText("Where the time went, by kind of work");
    expect(split).toHaveTextContent("Setting up 6%");
    expect(split).toHaveTextContent("Writing code 28%");
    expect(split).toHaveTextContent("Testing 58%");
    expect(split).toHaveTextContent("Review 8%");
    expect(within(card).getByText("Built with Opus · model $14.20 · compute $0.86 · 2 vCPU, 4 GB")).toBeInTheDocument();
    expect(await within(card).findByText("src/Lane.tsx")).toBeInTheDocument();
    // The raw output, without terminal codes, only on the expanded row.
    expect(within(card).getByText("✓ lane.test.ts", { exact: false }).textContent).toBe("✓ lane.test.ts ");
    const actions = within(card).getByRole("group", { name: "Actions for PROJ-52" });
    expect(within(actions).getByRole("link", { name: "Pull request" })).toHaveAttribute("href", "https://github.com/o/r/pull/52");
    expect(within(actions).getByRole("link", { name: "Program" })).toHaveAttribute("href", "#/programs/p1");
    expect(within(actions).getByRole("button", { name: "Details" })).toBeInTheDocument();
    expect(within(actions).getByRole("button", { name: "Amend work order" })).toBeInTheDocument();
    expect(within(actions).getByRole("button", { name: "Pause PROJ-52" })).toBeInTheDocument();
    await user.click(within(actions).getByRole("button", { name: "Details" }));
    expect(await within(card).findByLabelText("What happened")).toHaveTextContent("Revision 12");
  });

  it("keeps Retry and Decide in Inbox on a ticket waiting for a decision", async () => {
    const user = userEvent.setup();
    serve(live());
    renderPage(<LivePage />);
    await screen.findByText("Move a run between days on the schedule");
    const card = row("PROJ-56");
    await user.click(within(card).getByRole("button", { name: "Show steps for PROJ-56" }));
    const actions = within(card).getByRole("group", { name: "Actions for PROJ-56" });
    expect(within(actions).getByRole("button", { name: "Retry" })).toBeInTheDocument();
    expect(within(actions).getByRole("link", { name: "Decide in Inbox" })).toHaveAttribute("href", "#/inbox/stuck_step/t56");
    // Not coding: the attempt's steps from the timeline, in plain words.
    const steps = within(card).getByLabelText("Current attempt");
    expect(steps).toHaveTextContent("Attempt 4 · waiting for you");
    expect(steps).toHaveTextContent("Building and testing25 m 00 s");
    expect(steps).toHaveTextContent("Pull request checks5 m 00 s");
    expect(steps).toHaveTextContent("Code review4 m 00 s");
  });

  it("lists what finished today, not yesterday", async () => {
    serve(live());
    renderPage(<LivePage />);
    const done = await screen.findByLabelText("Finished today");
    expect(done).toHaveTextContent("PROJ-51 · Schedule blocks show progress");
    expect(done).toHaveTextContent(/Merged \d{1,2}:\d{2}/);
    expect(done).toHaveTextContent("PROJ-50 · Machine list loads");
    expect(done).toHaveTextContent(/Closed \d{1,2}:\d{2}/);
    expect(done).not.toHaveTextContent("PROJ-40");
  });

  it("says nothing is being built, with what is next and what finished recently", async () => {
    serve(live({
      items: [], capacity: { running: 0, queued: 0, limit: 3 },
      finished: [{ workflow_id: "f3", program_id: "p1", jira_issue_key: "PROJ-40", label: "PROJ-40", title: "Yesterday's ticket",
                   outcome: "merged", finished_at: new Date(now.getTime() - 30 * 3600000).toISOString(), pr_url: "" }],
      up_next: [{ jira_issue_key: "PROJ-70", program_id: "p1", program_label: "Alpha" }],
    }));
    renderPage(<LivePage />);
    expect(await screen.findByText("Nothing is being built right now.")).toBeInTheDocument();
    expect(screen.getByLabelText("Next in line")).toHaveTextContent("PROJ-70 · Alpha");
    expect(screen.getByLabelText("Recently finished")).toHaveTextContent("PROJ-40 · Yesterday's ticket");
    expect(screen.queryByRole("group", { name: "Filter tickets" })).not.toBeInTheDocument();
  });

  it("uses compact cards on a phone that expand on tap, with secondary actions behind More actions", async () => {
    const user = userEvent.setup();
    setPhone(true);
    serve(live());
    renderPage(<LivePage />);
    const head = await screen.findByRole("button", { name: /PROJ-60.*Preview a plan before publishing it/ });
    expect(head).toHaveAttribute("aria-expanded", "false");
    expect(within(head).getByRole("img", { name: "Progress: step 2 of 5, Testing" })).toBeInTheDocument();
    expect(head).toHaveTextContent("Testing");
    expect(head).toHaveTextContent("11 m 00 s");
    expect(screen.queryByText("Running tests · re-checking 2 fixed tests")).not.toBeInTheDocument();
    await user.click(head);
    expect(head).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("Running tests · re-checking 2 fixed tests")).toBeInTheDocument();
    const actions = screen.getByRole("group", { name: "Actions for PROJ-60" });
    expect(within(actions).getByRole("link", { name: "Pull request" })).toBeInTheDocument();
    expect(within(actions).queryByRole("button", { name: "Pause PROJ-60" })).not.toBeInTheDocument();
    await user.click(within(actions).getByRole("button", { name: "More actions" }));
    expect(within(actions).getByRole("button", { name: "Pause PROJ-60" })).toBeInTheDocument();
    expect(within(actions).getByRole("button", { name: "Details" })).toBeInTheDocument();
    // The waiting ticket's decision is a full-width primary action once opened.
    await user.click(screen.getByRole("button", { name: /PROJ-56/ }));
    expect(screen.getByRole("link", { name: "Decide" })).toHaveAttribute("data-wide", "true");
  });

  it("strips terminal codes", () => {
    expect(stripAnsi("\u001b[32mok\u001b[0m 12 passed [0m")).toBe("ok 12 passed ");
  });
});
