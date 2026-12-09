import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { jsonResponse, mockFetch, renderPage } from "../test/render";
import { LivePage } from "./LivePage";

const STORY = {
  workflow_id: "wf", generated_at: "", started_at: "", cost_usd: 2.19, current_run: null, totals: [],
  events: [{ at: "2026-01-02T10:45:00Z", kind: "coding", title: "Revision 4", subtitle: "", status: "ok", seconds: 767 }],
};

const ticket = (key: string, extra: Record<string, unknown> = {}) => ({
  workflow_id: `wf-${key}`, program_id: "p1", program_label: "Alpha", jira_issue_key: key, label: key,
  pr_url: "", project: "PROJ", repo: "org/web", outcome: "merged", finished_at: "2026-01-12T10:00:00Z",
  revisions: 0, revisions_by_trigger: {}, first_try: true, time_to_merge_seconds: 6600, you_seconds: 1800,
  agent_seconds: 4000, coding_runs: 1, reviewed_runs: 0, review_fixed: 0, gate_compared: 0, gate_disagreed: 0,
  cost_usd: 2, strong_cost_usd: 0, lost_jobs: 0, ...extra,
});

const guard = {
  window_days: 14, merged: 2, tickets_with_problems: 1, problem_rate: 0.5, fully_checked: 1, window_open: 1,
  signals: {
    reverts: { count: 1, checked: 2, unknown: 0 },
    jira_bugs: { count: null, checked: 0, unknown: 2 },
    smoke_failures: { count: 0, checked: 1, unknown: 1 },
    arbiter_overruled: { count: 1, checked: 2, unknown: 0 },
  },
};

const summary = (extra: Record<string, unknown> = {}) => ({
  tickets: 2, finished: 2, merged: 2, first_try: 1, first_try_rate: 0.5,
  revisions: { median: 1, mean: 1, max: 2, total: 2, by_trigger: { code_review: 1, ci: 1 } },
  time_to_merge_seconds: { median: 9240, mean: 9240, max: 11940 },
  you_seconds: 6300, agent_seconds: 9000, you_share: 0.41, coding_runs: 5, reviewed_runs: 0,
  review_catch_rate: null, review_fixed: 0, gate_compared: 0, gate_disagreed: 0, gate_disagreement_rate: null,
  cost_usd: { median: 4, total: 8 }, strong_cost_share: 0.625, lost_jobs: 1,
  autonomy: { autonomous: 1, rate: 0.5, merged_share: 0.5, intervened: 1, by_kind: { revise_grant: 1 } },
  guard,
  ...extra,
});

const metrics = (extra: Record<string, unknown> = {}) => ({
  generated_at: "", days: 14, include_running: false, summary: summary(),
  weekly: [{ week: "2026-01-05", tickets: 3, first_try_rate: 0.33, autonomy_rate: 0.33, revisions_mean: 1.67 },
           { week: "2026-01-12", tickets: 2, first_try_rate: 0.5, autonomy_rate: 0.5, revisions_mean: 1 }],
  tickets: [ticket("PROJ-2", { title: "Export the reading list", revisions: 2, revisions_by_trigger: { code_review: 1, ci: 1 }, first_try: false, cost_usd: 6, interventions: ["revise_grant"] }),
            ticket("PROJ-1", { interventions: [] })],
  facets: { projects: ["PROJ"], repos: ["org/web"], group_keys: ["models.coding", "variants.pre_push"] },
  improvement_budget: { month: "2026-01", cap_usd: 150, spent_usd: 150, remaining_usd: 0, paused: true, by_purpose: {}, available: true },
  ...extra,
});

const IMPROVEMENTS = {
  available: true,
  budget: { month: "2026-11", cap_usd: 150, spent_usd: 12.5, remaining_usd: 137.5, paused: false, by_purpose: {}, available: true },
  rules: {
    replay: { cases: 10, min_each: 3, catch_margin: 0.1 },
    canary: { share: 0.5, min_tickets: 8, autonomy_margin: 0.125, max_days: 45, enabled: true },
  },
  proposals: [
    {
      id: 4, type: "skill_edit", status: "canary", target: "pre_push_review", title: "Ask for retry tests",
      summary: "s", pattern_key: "review:tests", metric: "autonomy", expected_effect: "", risk: "",
      change: {}, evidence: { tickets: 3 }, evaluation: { status: "passed" }, cost_usd: 2.25,
      canary: {
        variant: "proposal-4", share: 0.5, started_at: "2026-11-01T00:00:00Z",
        latest: {
          checked_at: "2026-11-20T00:00:00Z",
          candidate: { tickets: 3, finished: 3, merged: 3, autonomy_rate: 1, problem_rate: 0, tickets_with_problems: 0 },
          control: { tickets: 4, finished: 4, merged: 4, autonomy_rate: 0.5, problem_rate: 0, tickets_with_problems: 0 },
          decision: { action: "wait", reason: "3/8 candidate and 4/8 control finished" },
        },
      },
    },
    { id: 5, type: "knowledge_note", status: "rejected", target: "", title: "Note on dates", summary: "", pattern_key: "x", metric: "",
      expected_effect: "", risk: "", change: {}, evidence: {}, evaluation: { status: "not_needed" }, cost_usd: 0 },
    { id: 6, type: "skill_edit", status: "rolled_back", target: "", title: "Shorter review", summary: "", pattern_key: "y", metric: "",
      expected_effect: "", risk: "", change: {}, evidence: {}, evaluation: { status: "failed" }, cost_usd: 1 },
  ],
};

function serve(body: unknown, urls: string[] = [], improvements: unknown = IMPROVEMENTS) {
  mockFetch((url) => {
    urls.push(url);
    if (url.startsWith("/admin/programs/p1/tickets/")) return jsonResponse(STORY);
    if (url.startsWith("/admin/improvements")) return jsonResponse(improvements);
    if (url.startsWith("/admin/metrics")) return jsonResponse(typeof body === "function" ? body(url) : body);
    return jsonResponse({ generated_at: "", items: [], capacity: { running: 0, queued: 0, limit: null } });
  });
}

async function openInternals(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole("button", { name: /How the harness is doing/ }));
  return screen.getByLabelText("How the harness is doing");
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("Metrics tab", () => {
  it("leads with headline numbers, each with one plain line and its weekly trend", async () => {
    serve(metrics());
    renderPage(<LivePage tab="metrics" onTab={vi.fn()} />);
    const tiles = await screen.findByRole("list", { name: "Headline numbers" });
    const help = within(tiles).getByRole("listitem", { name: "Merged without help" });
    expect(help).toHaveTextContent("50%1 of 2 finished tickets merged without anyone stepping in.");
    expect(help).toHaveTextContent("Up 17 points on the week before");
    expect(within(tiles).getByRole("listitem", { name: "Passed first time" })).toHaveTextContent("50%1 of 2 finished tickets merged with no rework.");
    expect(within(tiles).getByRole("listitem", { name: "Time to merge" })).toHaveTextContent("2 h 34 m");
    expect(within(tiles).getByRole("listitem", { name: "Cost per ticket" })).toHaveTextContent("$4.00Typical coding cost per ticket; $8.00 in total.");
    expect(within(tiles).getByRole("listitem", { name: "Problems after merge" })).toHaveTextContent("1 of 2 merged tickets had a problem within 14 days.");
    expect(within(tiles).getByRole("listitem", { name: "Rework per ticket" })).toHaveTextContent("Down 0.7 on the week before");
    // Internal terms stay out of the headline numbers.
    expect(tiles).not.toHaveTextContent(/arbiter|Gate disagreement|guided|triage|pre-push/i);
    expect(screen.getByLabelText("Weekly trend")).toHaveTextContent(/Week of Jan 5(, 2026)?333%1.6733%/);
    expect(screen.getByLabelText("Weekly trend")).not.toHaveTextContent("2026-01-05");
  });

  it("lists the tickets by cost and opens a ticket's story", async () => {
    const user = userEvent.setup();
    const urls: string[] = [];
    serve(metrics(), urls);
    renderPage(<LivePage tab="metrics" onTab={vi.fn()} />);
    const table = await screen.findByRole("table", { name: "Tickets by cost" });
    const rows = within(table).getAllByRole("row");
    expect(rows[1]).toHaveTextContent("PROJ-2");
    expect(rows[1]).toHaveTextContent("$6.00");
    expect(rows[1]).toHaveTextContent("1 code review, 1 CI");
    expect(rows[1]).toHaveTextContent("Export the reading list");
    expect(rows[1]).not.toHaveTextContent("Alpha");
    expect(rows[1]).toHaveTextContent("Allowed another revision");
    expect(rows[1]).not.toHaveTextContent("revise_grant");
    expect(rows[2]).toHaveTextContent("No");
    await user.click(within(rows[1]).getByRole("button", { name: "Details for PROJ-2" }));
    const details = await screen.findByLabelText("Details for PROJ-2");
    expect(details).toHaveTextContent("Time to merge");
    expect(details).toHaveTextContent("Waiting for you");
    expect(details).toHaveTextContent("2 rounds (1 code review, 1 CI)");
    expect(await screen.findByLabelText("What happened")).toHaveTextContent("Revision 4");
    await user.click(screen.getByLabelText("Include running tickets"));
    await vi.waitFor(() => expect(urls.some((u) => u.includes("running=1") && u.includes("days=14"))).toBe(true));
  });

  it("tucks the harness internals into a collapsed section, with the details kept", async () => {
    const user = userEvent.setup();
    serve(metrics());
    renderPage(<LivePage tab="metrics" onTab={vi.fn()} />);
    await screen.findByRole("list", { name: "Headline numbers" });
    const internals = await openInternals(user);
    const numbers = within(internals).getByRole("list", { name: "Harness numbers" });
    expect(numbers).toHaveTextContent("1 of 2 finished · 1 needed a person: Allowed another revision (1)");
    expect(numbers).toHaveTextContent("reverts 1 · Jira bugs unknown · smoke failures 0 (1 unknown) · arbiter overruled 1");
    expect(numbers).toHaveTextContent("median · mean 1 · max 2 · 1 code review, 1 CI");
    expect(numbers).toHaveTextContent("Spent on the stronger model63%of $8.00 in coding cost");
    expect(numbers).toHaveTextContent("Lost coding jobs1of 5 coding runs");
    expect(numbers).toHaveTextContent("Improvement budget$150.00 of $150.00");
    expect(numbers).toHaveTextContent("cap reached: improvement work paused until next month");
  });

  it("shows the pre-push review numbers only when that review ran", async () => {
    const user = userEvent.setup();
    serve(metrics());
    const { unmount } = renderPage(<LivePage tab="metrics" onTab={vi.fn()} />);
    await screen.findByRole("list", { name: "Headline numbers" });
    let internals = await openInternals(user);
    expect(internals).not.toHaveTextContent("Pre-push review catch rate");
    expect(internals).not.toHaveTextContent("Gate disagreement");
    unmount();

    serve(metrics({ summary: summary({ reviewed_runs: 3, review_catch_rate: 0.333, review_fixed: 1, gate_compared: 2, gate_disagreed: 1, gate_disagreement_rate: 0.5 }) }));
    renderPage(<LivePage tab="metrics" onTab={vi.fn()} />);
    await screen.findByRole("list", { name: "Headline numbers" });
    internals = await openInternals(user);
    expect(internals).toHaveTextContent("Pre-push review catch rate33%1 blocking issues fixed over 3 reviewed runs");
    expect(internals).toHaveTextContent("code review blocked 1 of 2 runs the pre-push review passed");
  });

  it("groups by a versions key from inside the internals", async () => {
    const user = userEvent.setup();
    const urls: string[] = [];
    serve(
      (url: string) =>
        metrics(
          url.includes("group_by=variants.pre_push")
            ? { group_by: "variants.pre_push", groups: [{ value: "gate_inputs", tickets: 1, summary: summary() }, { value: "(none)", tickets: 1, summary: summary({ guard: { ...guard, signals: { ...guard.signals, reverts: { count: null, checked: 0, unknown: 1 }, smoke_failures: { count: null, checked: 0, unknown: 1 } } } }) }] }
            : {},
        ),
      urls,
    );
    renderPage(<LivePage tab="metrics" onTab={vi.fn()} />);
    await screen.findByRole("list", { name: "Headline numbers" });
    await openInternals(user);
    await user.click(screen.getByRole("combobox", { name: "Group by" }));
    await user.click(await screen.findByRole("option", { name: "variants.pre_push" }));
    await vi.waitFor(() => expect(urls.some((u) => u.includes("group_by=variants.pre_push"))).toBe(true));
    const groups = await screen.findByLabelText("By version");
    expect(groups).toHaveTextContent("By variants.pre_push");
    const groupRows = within(groups).getAllByRole("row");
    expect(groupRows[1]).toHaveTextContent("gate_inputs150%50%50%$4.00");
    expect(groupRows[2]).toHaveTextContent("(none)150%50%unknown");
  });

  it("says unknown when the improvement budget cannot be read", async () => {
    const user = userEvent.setup();
    serve(metrics({ improvement_budget: { month: "2026-01", cap_usd: 150, spent_usd: null, remaining_usd: null, paused: true, by_purpose: {}, available: false } }));
    renderPage(<LivePage tab="metrics" onTab={vi.fn()} />);
    await screen.findByRole("list", { name: "Headline numbers" });
    const internals = await openInternals(user);
    expect(internals).toHaveTextContent("Improvement budgetunknowncap $150.00 for 2026-01");
  });

  it("lists the harness issues and self-fix PRs in plain words", async () => {
    const user = userEvent.setup();
    serve(metrics({
      harness_loop: {
        settings: { repo: "org/ts-harness", branch: "dev", file_issues: true, self_fix: true, problems: [] },
        available: true,
        problems: ["Self-fixes are waiting: no GitHub credentials for org/ts-harness."],
        limits: { open_fixes: 1, max_open: 2, fixes_last_7_days: 1, max_per_week: 3 },
        issues: [
          {
            id: "i1", fingerprint: "abcdef0123456789", source: "arbiter", kind: "code",
            component: "runtime/ts_harness/workflows/engine.py", title: "KeyError: 'pr_url'", occurrences: 3,
            first_seen: "", last_seen: "", issue_number: 12, issue_url: "https://github.com/org/ts-harness/issues/12",
            issue_state: "open", fix_status: "pr_open", fix_reason: "", fix_pr_url: "https://github.com/org/ts-harness/pull/13",
            fix_started_at: "", fix_charged_usd: 1.5, last_error: "",
          },
        ],
      },
    }));
    renderPage(<LivePage tab="metrics" onTab={vi.fn()} />);
    await screen.findByRole("list", { name: "Headline numbers" });
    await openInternals(user);
    const section = screen.getByLabelText("Harness issues");
    expect(section).toHaveTextContent("org/ts-harness · filing on · self-fix on into dev · 1 of 2 self-fix PRs open · 1 of 3 this week");
    expect(section).toHaveTextContent("no GitHub credentials");
    expect(within(section).getByRole("link", { name: /#12/ })).toHaveAttribute("href", "https://github.com/org/ts-harness/issues/12");
    expect(within(section).getByRole("link", { name: /^PR/ })).toHaveAttribute("href", "https://github.com/org/ts-harness/pull/13");
    expect(section).toHaveTextContent("Harness issue");
    expect(section).toHaveTextContent("Draft fix ready");
  });

  it("says the harness issue loop is not set up, without setup instructions", async () => {
    const user = userEvent.setup();
    serve(metrics({
      harness_loop: { settings: { repo: "", branch: "dev", file_issues: false, self_fix: false, problems: [] }, available: true, problems: [], issues: [] },
    }));
    renderPage(<LivePage tab="metrics" onTab={vi.fn()} />);
    await screen.findByRole("list", { name: "Headline numbers" });
    await openInternals(user);
    const section = screen.getByLabelText("Harness issues");
    expect(section).toHaveTextContent("Not set up.");
    expect(section).not.toHaveTextContent("TS_HARNESS_SELF_REPO");
  });

  it("lists improvement proposals with plain status badges, their canary numbers and the month's spend", async () => {
    const user = userEvent.setup();
    serve(metrics());
    renderPage(<LivePage tab="metrics" onTab={vi.fn()} />);
    await screen.findByRole("list", { name: "Headline numbers" });
    await openInternals(user);
    const section = await screen.findByLabelText("Improvements");
    expect(section).toHaveTextContent("This month $12.50 of $150.00 improvement budget · 1 being tried");
    const table = within(section).getByRole("table", { name: "Improvement proposals" });
    const rows = within(table).getAllByRole("row");
    expect(rows[1]).toHaveTextContent("#4 Ask for retry testsskill editBeing triedPassed100% vs 50% (3/4)$2.25");
    expect(rows[2]).toHaveTextContent("Not adopted");
    expect(rows[2]).toHaveTextContent("Not needed");
    expect(rows[3]).toHaveTextContent("Rolled back");
    expect(rows[3]).toHaveTextContent("Did not pass");
    expect(table).not.toHaveTextContent(/not_needed|rolled_back|rejected/);
    await user.click(within(rows[1]).getByRole("button", { name: "Details" }));
    expect(await within(section).findByText("3/8 candidate and 4/8 control finished")).toBeInTheDocument();
  });

  it("shows its loading and empty states", async () => {
    let answer: (value: Response) => void = () => undefined;
    mockFetch((url) => {
      if (url.startsWith("/admin/metrics")) return new Promise<Response>((resolve) => (answer = resolve));
      return jsonResponse({});
    });
    renderPage(<LivePage tab="metrics" onTab={vi.fn()} />);
    expect((await screen.findByText("Loading metrics")).closest('[role="status"]')).not.toBeNull();
    answer(jsonResponse(metrics({ tickets: [], weekly: [], summary: summary({ finished: 0, merged: 0, first_try: 0, first_try_rate: null, autonomy: undefined, guard: undefined }) })));
    expect(await screen.findByText("No tickets finished in this period.")).toBeInTheDocument();
  });
});
