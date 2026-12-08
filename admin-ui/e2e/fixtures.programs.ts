/**
 * Gateway responses for the Programs and Workflows pages in the browser tests and review
 * screenshots: a neutral sample org with repos org/web and org/api and Jira project PROJ.
 * Kept apart from fixtures.ts so other pages' fixtures can change without touching these.
 */
import type { PhaseActivity, ProgramBudget, ProgramStatus, ProgramSummary, WorkflowStep } from "../src/api/types";

export const RUNNING_PROGRAM_ID = "prog-web-0012";
export const FINISHED_PROGRAM_ID = "prog-api-0007";

function ago(seconds: number): string {
  return new Date(Date.now() - seconds * 1000).toISOString();
}

export function programList(): { programs: ProgramSummary[] } {
  return {
    programs: [
      {
        id: RUNNING_PROGRAM_ID,
        display_name: "Implement PROJ-12: saved searches on the web app",
        status: "running",
        current_phase: "implement",
        owner: "orchestrator",
        project_id: "PROJ",
        updated_at: ago(240),
        visibility: "private",
        artifacts: { jira_issue_key: "PROJ-12" },
      },
      {
        id: "prog-web-0015",
        display_name: "Implement the tickets in epic PROJ-30, one by one, starting with the search filters",
        status: "waiting",
        current_phase: "implement",
        owner: "jane.doe@example.com",
        project_id: "PROJ",
        updated_at: ago(3 * 3600),
        waiting_on_kind: "approval",
        wait_age_seconds: 2 * 3600,
        visibility: "public",
      },
      {
        id: FINISHED_PROGRAM_ID,
        display_name: "Implement PROJ-7: rate limits on the public API",
        status: "succeeded",
        current_phase: "implement",
        owner: "orchestrator",
        project_id: "PROJ",
        updated_at: ago(26 * 3600),
        visibility: "private",
        artifacts: { jira_issue_key: "PROJ-7" },
      },
      {
        id: "prog-api-0004",
        display_name: "PRD for account export",
        status: "succeeded",
        current_phase: "prd",
        owner: "sam.lee@example.com",
        updated_at: ago(3 * 86400),
        artifacts: { ended_at_phase: "prd" },
      },
      {
        id: "prog-web-0003",
        display_name: "Implement PROJ-3 and PROJ-4: onboarding checklist",
        status: "cancelled",
        current_phase: "implement",
        owner: "orchestrator",
        project_id: "PROJ",
        updated_at: ago(9 * 86400),
      },
    ],
  };
}

const TOPOLOGY = {
  program_type: "jira_to_pr",
  definition_version: "1.3.0",
  nodes: [
    { id: "pick", default_workflow_type: "pick_assigned_jira" },
    { id: "implement", default_workflow_type: "implement_jira_ticket", terminal: true },
  ],
  edges: [{ source: "pick", target: "implement", mode: "automatic" }],
};

function step(step_name: string, label: string, status: string, extra: Partial<WorkflowStep> = {}): WorkflowStep {
  return {
    task_id: `task-${step_name}`,
    step_name,
    label,
    agent_id: "dev-agent",
    status,
    approval_pending: false,
    error: "",
    updated_at: ago(600),
    ...extra,
  };
}

export function programStatus(id: string): ProgramStatus {
  const finished = id === FINISHED_PROGRAM_ID;
  const key = finished ? "PROJ-7" : "PROJ-12";
  return {
    program_id: id,
    summary: finished ? "Implement PROJ-7: rate limits on the public API" : "Implement PROJ-12: saved searches on the web app",
    status: finished ? "succeeded" : "running",
    current_phase: "implement",
    program_type: "jira_to_pr",
    program_definition_version: "1.3.0",
    program_definition_revision: "091b91e2d529a4f74bc3497c0133874e0686ff36058068b18707da52789fcd4c",
    phase_order: ["pick", "implement"],
    topology: TOPOLOGY,
    resolved_workflow_versions: {
      pick: { workflow_type: "pick_assigned_jira", definition_version: "2.0.0" },
      implement: { workflow_type: "implement_jira_ticket", definition_version: "2.2.0" },
    },
    phases: {
      pick: { state: "not_started" },
      implement: finished
        ? { state: "succeeded", workflow_type: "implement_jira_ticket" }
        : { state: "running", workflow_type: "implement_jira_ticket", active_step: "code_review" },
    },
    artifacts: {
      jira_issue_key: key,
      pull_request_url: `https://github.com/org/${finished ? "api" : "web"}/pull/${finished ? 41 : 58}`,
    },
    waiting_on: null,
    project_id: "PROJ",
    project_id_source: "user",
    excluded_from_autoshare: false,
    outbound_link_count: 0,
    inbound_link_count: 0,
    access_level: "admin",
    visibility: "private",
    links: { outbound: [], inbound: [] },
  };
}

export function phaseActivity(id: string, phase: string): PhaseActivity {
  const finished = id === FINISHED_PROGRAM_ID;
  if (phase !== "implement") return { phase, state: "not_started", workflow_id: "", workflow: null, children: [] };
  const done = (name: string, label: string) => step(name, label, "succeeded");
  const steps = finished
    ? [
        done("prepare_ticket_delivery", "prepare ticket delivery"),
        done("deliver_work_order", "OpenCode"),
        done("await_pr_checks", "PR checks"),
        done("review_precheck", "review precheck"),
        done("code_review", "code review"),
        done("qa_gate", "QA"),
        done("await_human_merge", "merge"),
        done("close_ticket", "close ticket"),
      ]
    : [
        done("prepare_ticket_delivery", "prepare ticket delivery"),
        done("deliver_work_order", "OpenCode"),
        done("await_pr_checks", "PR checks"),
        done("review_precheck", "review precheck"),
        step("code_review", "code review", "running"),
        step("qa_gate", "QA", "pending"),
        step("await_human_merge", "merge", "pending"),
        step("close_ticket", "close ticket", "pending"),
      ];
  return {
    phase,
    state: finished ? "succeeded" : "running",
    workflow_id: `wf-${id}`,
    workflow: {
      workflow_id: `wf-${id}`,
      workflow_type: "implement_jira_ticket",
      label: finished ? "PROJ-7" : "PROJ-12",
      workflow_status: finished ? "succeeded" : "running",
      pr_url: `https://github.com/org/${finished ? "api" : "web"}/pull/${finished ? 41 : 58}`,
      current_step: finished ? "close_ticket" : "code_review",
      state: finished ? "Merged" : "Code review running",
      kind: finished ? "done" : "running",
      revisions: finished ? 1 : 0,
      stuck_task_id: "",
      updated_at: ago(300),
      steps,
    },
    children: [],
  };
}

export function programBudget(id: string): ProgramBudget {
  const finished = id === FINISHED_PROGRAM_ID;
  return {
    team: null,
    program: {
      budget_usd: 100,
      source: "default",
      spent_usd: finished ? 29.29 : 12.4,
      spent_month_usd: finished ? 4.1 : 12.4,
      percent: finished ? 29 : 12,
      status: "ok",
      action: "downgrade",
      currency: "USD",
      warn_at_percent: 80,
      held_jobs: 0,
      set_by: null,
      set_at: null,
      can_set: true,
      set_limit: null,
      model_spent_usd: finished ? 27.9 : 11.8,
      compute_spent_usd: finished ? 1.39 : 0.6,
      compute_in_budgets: true,
    },
  };
}

export function programDefinitions() {
  return {
    definitions: [
      { program_type: "jira_to_pr", display_name: "Jira to PR", definition_version: "1.3.0", status: "built_in", read_only: true },
      { program_type: "software_delivery", display_name: "Software delivery", definition_version: "1.6.0", status: "built_in", read_only: true },
      { program_type: "bug_to_jira_work_orders", display_name: "Bug to Jira work order", definition_version: "1.2.0", status: "built_in", read_only: true },
      { program_type: "web_release", display_name: "Web release", definition_version: "0.2.0", status: "active", read_only: true },
      { id: "draft-1", program_type: "api_release_custom", display_name: "API release (draft)", definition_version: "0.1.0", status: "draft" },
    ],
  };
}

export function programDefinition(programType: string) {
  return {
    status: "built_in",
    read_only: true,
    definition: {
      program_type: programType,
      definition_version: "1.3.0",
      display_name: programType === "jira_to_pr" ? "Jira to PR" : "Software delivery",
      startable_nodes: ["pick", "implement"],
      nodes: [
        {
          id: "pick",
          default_workflow_type: "pick_assigned_jira",
          workflow_variants: [],
          required_artifacts: [],
          produces_artifacts: ["jira_issue_keys"],
          input_bindings: [],
          completion_adapter: "extract_picked_tickets",
          terminal: false,
        },
        {
          id: "implement",
          default_workflow_type: "implement_jira_ticket",
          workflow_variants: [],
          required_artifacts: ["jira_issue_keys"],
          produces_artifacts: ["pull_request_url"],
          input_bindings: [],
          completion_adapter: "extract_delivery_results",
          terminal: true,
        },
      ],
      edges: [{ source: "pick", target: "implement", mode: "automatic", signals: [], artifact_patch: {} }],
      config: { repo_picker: { mode: "custom", repos: [{ id: "org/web", default_branch: "main" }, { id: "org/api" }] } },
    },
  };
}

export const programDefinitionCatalog = {
  workflows: [{ workflow_type: "pick_assigned_jira" }, { workflow_type: "implement_jira_ticket" }],
  adapters: [{ id: "extract_picked_tickets", label: "extract_picked_tickets" }],
  transition_modes: ["manual", "automatic"],
  templates: [],
};

export function workflowDefinitions() {
  return {
    definitions: [
      { workflow_type: "implement_jira_ticket", display_name: "Implement a Jira ticket", definition_version: "2.2.0", status: "built_in", read_only: true },
      { workflow_type: "pick_assigned_jira", display_name: "Pick assigned Jira tickets", definition_version: "2.0.0", status: "built_in", read_only: true },
      { workflow_type: "prd_request", display_name: "PRD request", definition_version: "1.4.0", status: "built_in", read_only: true },
      { workflow_type: "release_notes", display_name: "Release notes", definition_version: "0.3.0", status: "active", read_only: false },
    ],
  };
}

export function workflowDefinition(workflowType: string) {
  const stages = [
    { name: "prepare_ticket_delivery", kind: "task", agent_id: "orchestrator" },
    { name: "deliver_work_order", kind: "task", agent_id: "dev-agent", depends_on: ["prepare_ticket_delivery"] },
    { name: "await_pr_checks", kind: "task", agent_id: "orchestrator", depends_on: ["deliver_work_order"], wait_external: { hook: "wait_external", event_type: "ci.completed" } },
    { name: "code_review", kind: "task", agent_id: "review-agent", depends_on: ["await_pr_checks"] },
    { name: "qa_gate", kind: "task", agent_id: "qa-agent", depends_on: ["code_review"] },
    { name: "await_human_merge", kind: "task", agent_id: "orchestrator", depends_on: ["qa_gate"], approval_required: true },
    { name: "close_ticket", kind: "task", agent_id: "orchestrator", depends_on: ["await_human_merge"] },
  ];
  return {
    status: "built_in",
    read_only: true,
    definition: {
      workflow_type: workflowType,
      definition_version: "2.2.0",
      display_name: "Implement a Jira ticket",
      stages,
    },
  };
}

export const workflowDefinitionCatalog = {
  hooks: [],
  agents: [
    { id: "orchestrator", label: "orchestrator" },
    { id: "dev-agent", label: "dev-agent" },
  ],
  skills: [],
  stage_kinds: ["task", "expand", "compensate"],
  templates: [],
};

export function fragments() {
  return {
    fragments: [
      { fragment_id: "verified_merge", display_name: "Verified merge", definition_version: "1.1.0", status: "built_in", stage_names: ["checks", "review", "merge"] },
    ],
  };
}

/** The answer for a Programs or Workflows call, or undefined when the path is not one of these. */
export function programsAndWorkflowsRoute(path: string, method: string): unknown | undefined {
  if (method !== "GET") return undefined;
  if (path === "/admin/programs") return programList();
  let match = path.match(/^\/admin\/programs\/([^/]+)\/status$/);
  if (match) return programStatus(decodeURIComponent(match[1]));
  match = path.match(/^\/admin\/programs\/([^/]+)\/phases\/([^/]+)\/activity$/);
  if (match) return phaseActivity(decodeURIComponent(match[1]), decodeURIComponent(match[2]));
  match = path.match(/^\/admin\/programs\/([^/]+)\/board$/);
  if (match) {
    return { generated_at: new Date().toISOString(), program_id: decodeURIComponent(match[1]), columns: [], items: [], totals: [], parallel_limit: null, paused: null };
  }
  match = path.match(/^\/admin\/budgets\/programs\/([^/]+)$/);
  if (match) return programBudget(decodeURIComponent(match[1]));
  if (path === "/admin/program-definitions") return programDefinitions();
  if (path === "/admin/program-definitions/catalog") return programDefinitionCatalog;
  match = path.match(/^\/admin\/program-definitions\/([^/]+)$/);
  if (match && match[1] !== "drafts") return programDefinition(decodeURIComponent(match[1]));
  if (path === "/admin/workflow-definitions") return workflowDefinitions();
  if (path === "/admin/workflow-definitions/catalog") return workflowDefinitionCatalog;
  match = path.match(/^\/admin\/workflow-definitions\/([^/]+)$/);
  if (match && match[1] !== "drafts") return workflowDefinition(decodeURIComponent(match[1]));
  if (path === "/admin/workflow-fragments") return fragments();
  return undefined;
}
