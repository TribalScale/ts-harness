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
  expect(screen.queryByText("Checking its own work")).not.toBeInTheDocument();
  expect(screen.getByText("Pushing the changes")).toBeInTheDocument();
});

it("keeps the pre-push review row when the run has a reviewer", async () => {
  renderCurrent({ pre_push_review: true });
  expect(await screen.findByText("Checking its own work")).toBeInTheDocument();
});

const compute = {
  cpus: 2,
  memory_mb: 4096,
  seconds: 1800,
  billed_seconds: 1800,
  size_source: "worker",
  pricing: "cloud",
  price_vcpu_hour: 0.04048,
  price_gb_hour: 0.004445,
  note: "Estimate at list prices.",
};

it("shows model, compute and total cost per run and per ticket, with the size and minutes on hover", async () => {
  mockFetch(() =>
    jsonResponse({
      workflow_id: "wf-1",
      generated_at: "2026-11-27T02:00:00Z",
      started_at: "2026-11-27T01:00:00Z",
      events: [
        { ...run, cost_usd: 1.25, model_cost_usd: 1.25, compute_cost_usd: 0.05, total_cost_usd: 1.3, compute },
        { ...run, title: "Revision", cost_usd: 0.5 },
      ],
      current_run: null,
      totals: [{ category: "coding", label: "Coding", seconds: 3000, share: 1 }],
      cost_usd: 1.75,
      model_cost_usd: 1.75,
      compute_cost_usd: 0.05,
      total_cost_usd: 1.8,
      compute_minutes: 30,
      compute_runs: 1,
    }),
  );
  renderPage(<TicketStory programId="prog-1" workflowId="wf-1" />);
  const cost = await screen.findByText("model $1.25 · compute $0.05 · total $1.30");
  expect(cost.getAttribute("title")).toMatch(
    /2 vCPU · 4 GB · 30 m 00 s of worker time at \$0.04048\/vCPU-hour \+ \$0.004445\/GB-hour \(cloud list price\)/,
  );
  expect(cost.getAttribute("title")).toMatch(/Size from: worker/);
  expect(screen.getByText("$0.50")).toBeInTheDocument();
  expect(screen.getByText(/cost: model \$1.75 · compute \$0.05 · total \$1.80/)).toBeInTheDocument();
  expect(screen.getByText(/30 min of coding worker time over 1 run/)).toBeInTheDocument();
});

it("keeps the plain coding cost for stories without compute", async () => {
  mockFetch(() =>
    jsonResponse({
      workflow_id: "wf-1",
      generated_at: "2026-11-27T02:00:00Z",
      started_at: "2026-11-27T01:00:00Z",
      events: [{ ...run, cost_usd: 2 }],
      current_run: null,
      totals: [{ category: "coding", label: "Coding", seconds: 1500, share: 1 }],
      cost_usd: 2,
    }),
  );
  renderPage(<TicketStory programId="prog-1" workflowId="wf-1" />);
  expect(await screen.findByText(/coding cost \$2.00/)).toBeInTheDocument();
  expect(screen.queryByText(/compute/)).not.toBeInTheDocument();
});

it("offers to take over locally while the ticket waits for a person", async () => {
  mockFetch(() =>
    jsonResponse({
      workflow_id: "wf-1",
      generated_at: "2026-11-27T02:00:00Z",
      started_at: "2026-11-27T01:00:00Z",
      events: [{ at: "2026-11-27T01:30:00Z", kind: "wait", title: "Waiting for you", status: "running", seconds: 60 }],
      current_run: null,
      totals: [],
      cost_usd: 0,
    }),
  );
  renderPage(<TicketStory programId="prog-1" workflowId="wf-1" />);
  expect(await screen.findByRole("button", { name: "Take over locally" })).toBeInTheDocument();
});
