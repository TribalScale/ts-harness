import { screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { jsonResponse, mockFetch, renderPage } from "../test/render";
import { TicketStory } from "./TicketStory";

const run = {
  at: "2026-11-27T01:00:00Z",
  kind: "coding",
  title: "First coding run",
  status: "ok",
  seconds: 1500,
  model: "sonnet",
  phases: { coding: 600, verification: 700 },
  steps: {
    verification: [
      { label: "running checks", seconds: 420 },
      { label: "re-checking failed tests after fix pass 1", seconds: 90 },
    ],
  },
};

it("shows the worker's size and test workers on the run card", async () => {
  mockFetch(() =>
    jsonResponse({
      workflow_id: "wf-1",
      generated_at: "2026-11-27T02:00:00Z",
      started_at: "2026-11-27T01:00:00Z",
      events: [
        { ...run, worker: { cpus: 4, memory_mb: 8192, test_workers: 3 } },
        { ...run, title: "Revision", worker: { cpus: 2, memory_mb: 4096, test_workers: 1 } },
      ],
      current_run: null,
      totals: [],
      cost_usd: 0,
    }),
  );
  renderPage(<TicketStory programId="prog-1" workflowId="wf-1" />);
  expect(await screen.findByText(/4 vCPU · 8 GB · 3 test workers/)).toBeInTheDocument();
  expect(screen.getByText(/2 vCPU · 4 GB · 1 test worker\b/)).toBeInTheDocument();
  expect(screen.getAllByText(/re-checking failed tests after fix pass 1/).length).toBeGreaterThan(0);
});

const current = {
  title: "Revision 3",
  job_id: "job-1",
  model: "Opus",
  started_at: "2026-11-27T01:00:00Z",
  seconds: 600,
  queued: false,
  phase: "verification",
  phase_seconds: 300,
  detail: "running checks",
  done: { setup: 15, coding: 280 },
  steps: {},
};

function renderCurrent(extra: Record<string, unknown>) {
  mockFetch((url: string) =>
    url.includes("/events")
      ? jsonResponse({ events: [] })
      : jsonResponse({
          workflow_id: "wf-1",
          generated_at: "2026-11-27T02:00:00Z",
          started_at: "2026-11-27T01:00:00Z",
          events: [],
          current_run: { ...current, ...extra },
          totals: [],
          cost_usd: 0,
        }),
  );
  renderPage(<TicketStory programId="prog-1" workflowId="wf-1" />);
}

it("leaves out the pre-push review row when the run has no reviewer", async () => {
  renderCurrent({ pre_push_review: false });
  expect(await screen.findByText("Running tests")).toBeInTheDocument();
  expect(screen.queryByText("Pre-push review")).not.toBeInTheDocument();
  expect(screen.getByText("Push")).toBeInTheDocument();
});

it("keeps the pre-push review row when the run has a reviewer", async () => {
  renderCurrent({ pre_push_review: true });
  expect(await screen.findByText("Pre-push review")).toBeInTheDocument();
});
