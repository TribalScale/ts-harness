import { screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { parseHash } from "../App";
import { jsonResponse, mockFetch, renderPage } from "../test/render";
import { FileEventPage } from "./FileEventPage";
import { FileFeed } from "./FileFeed";
import { LivePage } from "./LivePage";

const NOW = new Date("2026-11-27T01:08:00Z");

const edited = {
  id: 7,
  job_id: "job-1",
  at: "2026-11-27T01:05:00Z",
  kind: "edited",
  path: "src/components/Sidebar.tsx",
  file_count: 1,
  additions: 34,
  deletions: 8,
  step: "coding",
  actor: "agent",
  truncated: false,
  binary: false,
  masked: false,
  work_order_id: "PROJ-48",
  program_id: "prog-1",
  workflow_id: "wf-48",
  job_status: "running",
};

const bulk = {
  ...edited,
  id: 8,
  kind: "bulk",
  bulk_kind: "edited",
  path: "docs",
  paths: ["docs/a.md", "docs/b.md"],
  file_count: 68,
  additions: 120,
  deletions: 90,
  step: "verification · fixing test failures (pass 1)",
  actor: "harness",
};

afterEach(() => vi.restoreAllMocks());

it("lists a run's file changes newest first, each linking to its detail", async () => {
  mockFetch((url) => {
    if (url.startsWith("/admin/coding-jobs/job-1/files")) return jsonResponse({ events: [edited, bulk], next_after: 8 });
    throw new Error(`Unexpected URL ${url}`);
  });

  renderPage(<FileFeed jobId="job-1" title="File changes" />);

  const feed = await screen.findByRole("region", { name: "File changes" });
  const links = await within(feed).findAllByRole("link");
  expect(links[0]).toHaveAttribute("href", "#/live/files/8");
  expect(links[0]).toHaveTextContent("edited 68 files in docs");
  expect(links[0].closest("li")).toHaveTextContent("by the harness");
  expect(links[1]).toHaveAttribute("href", "#/live/files/7");
  expect(links[1]).toHaveTextContent("src/components/Sidebar.tsx");
  expect(links[1].closest("li")).toHaveTextContent("+34 −8");
});

it("the Files tab groups changes by ticket, with the ticket's title, change badges, a live indicator and relative times", async () => {
  vi.spyOn(Date, "now").mockReturnValue(NOW.getTime());
  const added = { ...edited, id: 9, kind: "created", path: "src/api/loans.ts", work_order_id: "PROJ-12", workflow_id: "wf-12", program_id: "prog-2", job_status: "succeeded", at: "2026-11-27T00:30:00Z", ticket_title: "Add loan reminders" };
  const removed = { ...added, id: 6, kind: "deleted", path: "src/api/old.ts" };
  const sidebar = { ...edited, ticket_title: "Collapse the sidebar on phones" };
  mockFetch((url) => {
    if (url.startsWith("/admin/live/files")) return jsonResponse({ events: [added, sidebar, removed], next_after: 9 });
    return jsonResponse({});
  });

  renderPage(<LivePage tab="files" onTab={vi.fn()} />);

  const groups = await screen.findAllByTestId("file-ticket-group");
  expect(groups).toHaveLength(2);
  // Newest change first: PROJ-12's group leads; each group shows key and title.
  expect(groups[0]).toHaveTextContent("PROJ-12");
  expect(within(groups[0]).getByText("Add loan reminders")).toBeInTheDocument();
  expect(groups[0]).toHaveTextContent("Run finished");
  expect(groups[0]).toHaveTextContent("2 changes");
  expect(within(groups[0]).getByText("Added")).toBeInTheDocument();
  expect(within(groups[0]).getByText("Deleted")).toBeInTheDocument();
  expect(groups[0]).toHaveTextContent("38 min ago");
  expect(within(groups[0]).queryByLabelText("Run still going")).not.toBeInTheDocument();

  expect(groups[1]).toHaveTextContent("PROJ-48");
  expect(within(groups[1]).getByText("Collapse the sidebar on phones")).toBeInTheDocument();
  expect(groups[1]).toHaveTextContent("Still running");
  expect(within(groups[1]).getByText("Edited")).toBeInTheDocument();
  expect(within(groups[1]).getByLabelText("Run still going")).toBeInTheDocument();
  expect(groups[1]).toHaveTextContent("3 min ago");
  expect(within(groups[1]).getByRole("link", { name: "src/components/Sidebar.tsx" })).toHaveAttribute("href", "#/live/files/7");
  expect(screen.getByText(/3 changes across 2 tickets/)).toBeInTheDocument();
});

it("the Files tab shows its loading state, then an empty state that says what will appear", async () => {
  let answer: (value: Response) => void = () => undefined;
  mockFetch((url) => {
    if (url.startsWith("/admin/live/files")) return new Promise<Response>((resolve) => (answer = resolve));
    return jsonResponse({});
  });
  renderPage(<LivePage tab="files" onTab={vi.fn()} />);
  expect(await screen.findByText("Loading file changes")).toBeInTheDocument();
  answer(jsonResponse({ events: [], next_after: 0 }));
  expect(await screen.findByText("No file changes right now")).toBeInTheDocument();
  expect(screen.getByText(/every file it adds, edits or deletes shows up here/)).toBeInTheDocument();
});

it("a change's page shows the diff, its history in the run and checks that failed on it", async () => {
  mockFetch((url) => {
    if (url === "/admin/live/files/7")
      return jsonResponse({
        event: { ...edited, excerpt: "--- a/src/x\n+++ b/src/x\n@@ -1 +1 @@\n-old\n+new\n", masked: true },
        history: [edited, { ...edited, id: 9, additions: 2, deletions: 2, step: "verification" }],
        failed_checks: [{ check: "format", command: "npm run format:check", output_tail: "[warn] src/components/Sidebar.tsx" }],
        pr_url: "https://github.com/org/web/pull/3",
      });
    throw new Error(`Unexpected URL ${url}`);
  });

  renderPage(<FileEventPage eventId="7" />);

  const change = await screen.findByRole("region", { name: "Change" });
  expect(change).toHaveTextContent("+new");
  expect(change).toHaveTextContent("-old");
  expect(screen.getByText(/shown as \*\*\*/)).toBeInTheDocument();
  expect(screen.getByText("format")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "PROJ-48" })).toHaveAttribute("href", "#/programs/prog-1");
  expect(screen.getByRole("link", { name: /pull\/3/ })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: /All file changes/ })).toHaveAttribute("href", "#/live/files");
  const history = screen.getByRole("region", { name: "This file in the run" });
  expect(within(history).getAllByRole("link")).toHaveLength(2);
});

it("routes the Files tab and a change's page", () => {
  expect(parseHash("#/live/files")).toMatchObject({ nav: "live", liveTab: "files", fileEventId: undefined });
  expect(parseHash("#/live/files/42")).toMatchObject({ nav: "live", liveTab: "files", fileEventId: "42" });
  expect(parseHash("#/live/history")).toMatchObject({ nav: "live", liveTab: "history" });
});
