import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { jsonResponse, mockFetch, renderPage } from "../test/render";
import { LivePage } from "./LivePage";

const NOW = new Date("2026-01-02T12:00:00Z");

const run = (key: string, extra: Record<string, unknown> = {}) => ({
  workflow_id: `wf-${key}`, workflow_type: "implement_jira_ticket", label: "Build the reading list app", state: "Merged",
  kind: "done", current_step: "", revisions: 1, attempt: 2, pr_url: `https://github.com/org/web/pull/${key.slice(-1)}`,
  stuck_task_id: "", coding_job: null, jira_issue_key: key, title: `Title of ${key}`, waiting_on: "done",
  in_step_since: "", in_step_seconds: 0, started_at: "", elapsed_seconds: 7800, stronger_model: true,
  program_id: "p1", program_label: "Build the reading list app", project: "PROJ", repo: "org/web",
  outcome: "merged", decided_by: "dana", finished_at: "2026-01-02T09:00:00Z", cost_usd: 4.2,
  timeline: [{ task_id: "t1", step_name: "deliver_work_order", label: "Coding", category: "coding", status: "succeeded", run: 1,
               start: "2026-01-02T07:00:00Z", end: "2026-01-02T08:00:00Z", seconds: 3600, open: false }],
  ...extra,
});

function history(items: unknown[], urls: string[] = []) {
  mockFetch((url) => {
    urls.push(url);
    if (url.startsWith("/admin/history")) {
      return jsonResponse({
        generated_at: NOW.toISOString(), days: 14, total: items.length,
        facets: { projects: ["PROJ"], repos: ["org/api", "org/web"], outcomes: ["merged", "cancelled"] }, items,
      });
    }
    return jsonResponse({ generated_at: "", items: [], capacity: { running: 0, queued: 0, limit: null } });
  });
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("History tab", () => {
  it("shows each run's ticket key and own title, a plain outcome, relative finish, duration, attempts and cost", async () => {
    vi.spyOn(Date, "now").mockReturnValue(NOW.getTime());
    history([run("PROJ-3"), run("PROJ-4", { outcome: "cancelled", attempt: 1, revisions: 0, cost_usd: null, finished_at: "2026-01-01T10:00:00Z" })]);
    renderPage(<LivePage tab="history" onTab={vi.fn()} />);
    const table = await screen.findByRole("table", { name: "Finished runs" });
    const rows = within(table).getAllByRole("row");
    expect(rows[1]).toHaveTextContent("PROJ-3");
    expect(rows[1]).toHaveTextContent("Title of PROJ-3");
    expect(rows[1]).toHaveTextContent("Merged");
    expect(rows[1]).toHaveTextContent("3 h ago");
    expect(rows[1]).toHaveTextContent("2 h 10 m");
    expect(rows[1]).toHaveTextContent("$4.20");
    expect(rows[2]).toHaveTextContent("Cancelled");
    expect(rows[2]).toHaveTextContent("yesterday");
    expect(rows[2]).toHaveTextContent("–");
    // No internal clutter on the rows: who decided, the stronger model, the repository, ISO times.
    expect(table).not.toHaveTextContent("by dana");
    expect(table).not.toHaveTextContent("stronger model");
    expect(table).not.toHaveTextContent("org/web");
    expect(table).not.toHaveTextContent("Build the reading list app");
    expect(table).not.toHaveTextContent("2026-01-02");
  });

  it("opens a run's timeline and details from a button", async () => {
    const user = userEvent.setup();
    history([run("PROJ-3")]);
    renderPage(<LivePage tab="history" onTab={vi.fn()} />);
    const button = await screen.findByRole("button", { name: "Timeline for PROJ-3" });
    expect(button).toHaveAttribute("aria-expanded", "false");
    await user.click(button);
    expect(screen.getByRole("button", { name: "Hide timeline for PROJ-3" })).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByLabelText("PROJ-3 timeline")).toBeInTheDocument();
    const table = screen.getByRole("table", { name: "Finished runs" });
    expect(table).toHaveTextContent("Repositoryorg/web");
    expect(table).toHaveTextContent("Decided bydana");
    expect(within(table).getByRole("link", { name: /Pull request/ })).toHaveAttribute("href", "https://github.com/org/web/pull/3");
    expect(within(table).getByRole("link", { name: "Program" })).toHaveAttribute("href", "#/programs/p1");
  });

  it("filters by period, project, repository and outcome, and searches", async () => {
    const user = userEvent.setup();
    const urls: string[] = [];
    history([run("PROJ-3")], urls);
    renderPage(<LivePage tab="history" onTab={vi.fn()} />);
    await screen.findByRole("table", { name: "Finished runs" });
    expect(urls.some((u) => u.includes("days=14"))).toBe(true);

    await user.click(screen.getByRole("combobox", { name: "Outcome" }));
    await user.click(await screen.findByRole("option", { name: "Cancelled" }));
    await user.click(screen.getByRole("combobox", { name: "Repository" }));
    await user.click(await screen.findByRole("option", { name: "org/api" }));
    await user.click(screen.getByRole("combobox", { name: "Finished in" }));
    await user.click(await screen.findByRole("option", { name: "Last 30 days" }));
    await user.type(screen.getByLabelText("Search history"), "proj-4");
    await vi.waitFor(() =>
      expect(urls.some((u) => u.includes("outcome=cancelled") && u.includes("repo=org%2Fapi") && u.includes("days=30") && u.includes("q=proj-4"))).toBe(true),
    );
  });

  it("shows its loading and empty states", async () => {
    let answer: (value: Response) => void = () => undefined;
    mockFetch((url) => {
      if (url.startsWith("/admin/history")) return new Promise<Response>((resolve) => (answer = resolve));
      return jsonResponse({});
    });
    renderPage(<LivePage tab="history" onTab={vi.fn()} />);
    expect(await screen.findByText("Loading history")).toBeInTheDocument();
    answer(jsonResponse({ generated_at: "", days: 14, total: 0, items: [], facets: { projects: [], repos: [], outcomes: [] } }));
    expect(await screen.findByText("No finished runs")).toBeInTheDocument();
    expect(screen.queryByText("Loading history")).not.toBeInTheDocument();
  });

  it("shows runs as stacked cards on a phone", async () => {
    vi.stubGlobal("matchMedia", (query: string) => ({ matches: true, media: query, addEventListener() {}, removeEventListener() {} }));
    history([run("PROJ-3"), run("PROJ-4")]);
    renderPage(<LivePage tab="history" onTab={vi.fn()} />);
    const list = await screen.findByRole("list", { name: "Finished runs" });
    const cards = within(list).getAllByRole("listitem");
    expect(cards).toHaveLength(2);
    expect(cards[0]).toHaveTextContent("PROJ-3");
    expect(cards[0]).toHaveTextContent("Title of PROJ-3");
    expect(cards[0]).toHaveTextContent("took 2 h 10 m · 2 attempts · $4.20");
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });
});
