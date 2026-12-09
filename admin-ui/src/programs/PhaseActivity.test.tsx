import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it } from "vitest";
import type {
  PhaseActivity,
  WorkflowProgress,
  WorkflowStep,
} from "../api/types";
import { setPermissions } from "../auth/session";
import { jsonResponse, mockFetch } from "../test/render";
import { codingJobLabel, PhaseActivityPanel } from "./PhaseActivity";

function step(
  step_name: string,
  label: string,
  status: string,
  extra: Partial<WorkflowStep> = {},
): WorkflowStep {
  return {
    task_id: step_name,
    step_name,
    label,
    agent_id: "orchestrator",
    status,
    approval_pending: false,
    error: "",
    updated_at: "",
    ...extra,
  };
}

function delivery(
  label: string,
  extra: Partial<WorkflowProgress>,
): WorkflowProgress {
  return {
    workflow_id: `wf-${label}`,
    workflow_type: "deliver_work_order",
    label,
    workflow_status: "running",
    pr_url: "",
    current_step: "",
    state: "",
    kind: "running",
    revisions: 0,
    stuck_task_id: "",
    updated_at: "2026-10-22T18:28:34Z",
    steps: [],
    ...extra,
  };
}

const implement: PhaseActivity = {
  phase: "implement",
  state: "running",
  workflow_id: "wf-impl",
  workflow: {
    ...delivery("implement delivery", {}),
    workflow_id: "wf-impl",
    state: "Waiting for the workflows it started",
    kind: "waiting",
    steps: [
      step("fork_wave", "fork wave", "succeeded"),
      step("join_wave", "join wave", "blocked"),
    ],
  },
  children: [
    delivery("WO-001", {
      state: "Merged",
      kind: "done",
      pr_url: "https://github.com/o/r/pull/17",
    }),
    delivery("WO-002", {
      state: "Stuck at code review: waiting for your decision",
      kind: "stuck",
      stuck_task_id: "finalize-4",
      revisions: 3,
    }),
    delivery("WO-003", {
      state: "QA running",
      revisions: 1,
      pr_url: "https://github.com/o/r/pull/19",
      steps: [
        step("deliver_work_order", "OpenCode", "succeeded"),
        step("qa_gate", "QA", "running"),
      ],
    }),
  ],
};

beforeEach(() => {
  localStorage.clear();
  setPermissions(["view", "approve_gate"]);
});

it("shows the stage's own steps and the work orders it started", async () => {
  render(<PhaseActivityPanel phase="implement" activity={implement} />);

  const panel = screen.getByRole("region", { name: "implement activity" });
  expect(
    within(panel).getByText("Waiting for the workflows it started"),
  ).toBeInTheDocument();
  expect(
    within(screen.getByRole("list", { name: "implement steps" })).getAllByRole(
      "listitem",
    ),
  ).toHaveLength(2);
  expect(
    within(panel).getByRole("heading", { name: "Work orders (3)" }),
  ).toBeInTheDocument();

  const wo3 = screen
    .getAllByRole("listitem")
    .find(
      (row) =>
        row.classList.contains("workflow-row") &&
        within(row).queryByText("WO-003"),
    )!;
  expect(within(wo3).getByText("QA running")).toBeInTheDocument();
  expect(within(wo3).getByText("1 revision")).toBeInTheDocument();
  expect(within(wo3).getByRole("link", { name: "PR #19" })).toHaveAttribute(
    "href",
    "https://github.com/o/r/pull/19",
  );
  expect(screen.getByRole("link", { name: "Decide in Inbox" })).toHaveAttribute(
    "href",
    "#/inbox/stuck_step/finalize-4",
  );

  const toggle = within(wo3).getByRole("button", { name: /WO-003/ });
  await userEvent.click(toggle);
  expect(toggle).toHaveAttribute("aria-expanded", "true");
  expect(
    within(screen.getByRole("list", { name: "WO-003 steps" })).getByText("Test it (QA)"),
  ).toBeInTheDocument();
});

it("approves a pending gate from the stage panel", async () => {
  const posts: string[] = [];
  mockFetch((url, init) => {
    if (init?.method === "POST") posts.push(`${url} ${init?.body}`);
    if (String(url).startsWith("/admin/workflows/gate-review")) {
      return jsonResponse({
        task_id: "approve_prd",
        kind: "documents",
        from_step: "draft_prd",
        summary: "Drafted PRD: Discussion Categories",
        warnings: ["Chose the Lite profile."],
        documents: [
          {
            key: "prd_markdown",
            title: "PRD",
            markdown: "# PRD: Discussion Categories",
          },
        ],
      });
    }
    return jsonResponse({ ok: true });
  });
  let changed = 0;
  const prd: PhaseActivity = {
    phase: "prd",
    state: "running",
    workflow_id: "wf-prd",
    workflow: {
      ...delivery("prd request", {}),
      state: "Waiting for approval: approve prd",
      kind: "waiting",
      steps: [
        step("draft_prd", "draft prd", "succeeded"),
        step("approve_prd", "approve prd", "blocked", {
          approval_pending: true,
        }),
      ],
    },
    children: [],
  };

  render(
    <PhaseActivityPanel
      phase="prd"
      activity={prd}
      onChanged={() => (changed += 1)}
    />,
  );

  expect(screen.getByText("Waiting for approval")).toBeInTheDocument();
  expect(
    screen.queryByRole("heading", { name: /Work orders/ }),
  ).not.toBeInTheDocument();
  // The PRD under approval is shown next to the buttons.
  expect(
    await screen.findByText("# PRD: Discussion Categories"),
  ).toBeInTheDocument();
  expect(screen.getByText("Chose the Lite profile.")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Hide review" }));
  expect(
    screen.queryByText("# PRD: Discussion Categories"),
  ).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Approve" }));
  await waitFor(() =>
    expect(posts).toEqual(['/admin/workflows/approve {"id":"approve_prd"}']),
  );
  // A decided gate loses its buttons at once, so a second click cannot approve it again.
  expect(await screen.findByText("Decided; the next step is starting…")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
  expect(changed).toBe(1);
});

it("approves a release gate inside a started workflow (the release track)", async () => {
  // Found in the end-to-end rehearsal: the promote gates live in the release track the stage
  // started, and only the stage's own steps had buttons, so a release could not be approved.
  const posts: string[] = [];
  mockFetch((url, init) => {
    if (init?.method === "POST") posts.push(`${url} ${init?.body}`);
    if (String(url).startsWith("/admin/workflows/gate-review")) {
      return jsonResponse({
        task_id: "gate-staging",
        kind: "release",
        release: {
          environment: "staging",
          repo: "acme/web",
          sha: "a4d80707e51395b5",
          base_branch: "fe-dev",
          pr_urls: ["https://github.com/acme/web/pull/67"],
          ci: { state: "success", checks: { e2e: "success" }, failed: [] },
          rollback_sha: "22ebbfb1560c",
          compare_url:
            "https://github.com/acme/web/compare/22ebbfb1560c...a4d80707e51395b5",
        },
      });
    }
    return jsonResponse({ ok: true });
  });
  const release: PhaseActivity = {
    phase: "release",
    state: "blocked",
    workflow_id: "wf-rel",
    workflow: {
      ...delivery("deploy release", {}),
      state: "Waiting for the workflows it started",
      kind: "waiting",
      steps: [
        step("plan_release_tracks", "plan release tracks", "succeeded"),
        step("join_tracks", "join tracks", "blocked"),
      ],
    },
    children: [
      delivery("acme/web", {
        workflow_type: "release_track",
        state: "Waiting for approval: approve promote staging",
        kind: "waiting",
        steps: [
          step("await_ci_on_sha", "await ci on sha", "succeeded"),
          step(
            "approve_promote_staging",
            "approve promote staging",
            "pending",
            { approval_pending: true, task_id: "gate-staging" },
          ),
          step("trigger_deploy_staging", "trigger deploy staging", "pending"),
        ],
      }),
    ],
  };

  render(<PhaseActivityPanel phase="release" activity={release} />);

  // The track opens by itself because it has a gate waiting.
  expect(
    screen.getByRole("list", { name: "acme/web steps" }),
  ).toBeInTheDocument();
  // The release under approval: commit, PRs, CI and the comparison with what staging runs.
  expect(
    await screen.findByRole("link", { name: "PR #67" }),
  ).toBeInTheDocument();
  expect(
    screen.getByRole("link", { name: "Compare with what staging runs now" }),
  ).toBeInTheDocument();
  expect(screen.getByText("a4d80707e513")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Approve" }));
  await waitFor(() =>
    expect(posts).toEqual(['/admin/workflows/approve {"id":"gate-staging"}']),
  );
});

it("hides gate actions without the approve permission or once the program is closed", () => {
  const prd: PhaseActivity = {
    ...implement,
    children: [],
    workflow: {
      ...implement.workflow!,
      steps: [
        step("approve_prd", "approve prd", "blocked", {
          approval_pending: true,
        }),
      ],
    },
  };
  const { rerender } = render(
    <PhaseActivityPanel phase="prd" activity={prd} programClosed />,
  );
  expect(
    screen.queryByRole("button", { name: "Approve" }),
  ).not.toBeInTheDocument();
  setPermissions(["view"]);
  rerender(<PhaseActivityPanel phase="prd" activity={prd} />);
  expect(
    screen.queryByRole("button", { name: "Approve" }),
  ).not.toBeInTheDocument();
});

it("says when a stage has not started", () => {
  render(
    <PhaseActivityPanel
      phase="release"
      activity={{
        phase: "release",
        state: "not_started",
        workflow_id: "",
        workflow: null,
        children: [],
      }}
    />,
  );
  expect(screen.getByText("This stage has not started.")).toBeInTheDocument();
});

it("shows a running coding job's time and latest output", () => {
  const activity: PhaseActivity = {
    ...implement,
    children: [
      delivery("WO-004", {
        state: "OpenCode implementing",
        coding_job: {
          id: "job-1",
          status: "running",
          last_output: "npm test",
          started_at: new Date(Date.now() - 5 * 60000).toISOString(),
          created_at: "",
        },
      }),
    ],
  };
  render(<PhaseActivityPanel phase="implement" activity={activity} />);
  expect(screen.getByText("Coding in progress · 5 min")).toBeInTheDocument();
  expect(screen.getByText("npm test")).toBeInTheDocument();
});

it("labels a queued coding job", () => {
  expect(
    codingJobLabel({
      id: "j",
      status: "queued",
      last_output: "",
      started_at: "",
      created_at: "",
    }),
  ).toBe("Queued: waiting for a free coding worker");
  expect(
    codingJobLabel({
      id: "j",
      status: "starting",
      last_output: "",
      started_at: "",
      created_at: "",
    }),
  ).toBe("Coding worker starting");
});
