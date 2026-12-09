export type InboxType =
  | "skill_draft"
  | "tool_approval"
  | "workflow_gate"
  | "stuck_step"
  | "knowledge_note"
  | "pending_proposal"
  | "improvement_proposal"
  | "paused";

export type StuckDecision = "retry" | "revise" | "accept" | "stop";

export interface WorkflowStep {
  task_id: string;
  step_name: string;
  label: string;
  agent_id: string;
  status: string;
  approval_pending: boolean;
  error: string;
  updated_at: string;
  /** A gate whose approval carries an answer: a repo pick (with the allowlisted repos) or intake answers. */
  reply?: { kind?: string; options?: { id: string; default_branch?: string }[] };
}

export interface CodingRunProgress {
  phase: string;
  phase_seconds?: number;
  detail?: string;
  done?: Record<string, number>;
  steps?: Record<string, StepTiming[]>;
}

export interface CodingJobProgress {
  id: string;
  status: "queued" | "starting" | "running";
  last_output: string;
  started_at: string;
  created_at: string;
  model?: string;
  progress?: CodingRunProgress | null;
}

export interface WorkflowProgress {
  workflow_id: string;
  workflow_type: string;
  label: string;
  workflow_status: string;
  pr_url: string;
  current_step: string;
  state: string;
  kind: "running" | "waiting" | "paused" | "stuck" | "blocked" | "done" | "failed";
  revisions: number;
  stuck_task_id: string;
  updated_at: string;
  coding_job?: CodingJobProgress | null;
  steps: WorkflowStep[];
}

export interface PhaseActivity {
  phase: string;
  state: string;
  workflow_id: string;
  workflow: WorkflowProgress | null;
  children: WorkflowProgress[];
}

export interface InboxItem {
  type: InboxType;
  id: string;
  title: string;
  subtitle?: string;
  created_at?: string;
  href?: string;
  meta?: Record<string, unknown>;
}

export type SkillOrigin = "builtin" | "managed";

export interface SkillDraftFile {
  path: string;
  size: number;
  scan_findings?: string[];
}

export interface SkillRevisionDiff {
  path: string;
  status: "added" | "removed" | "changed";
  diff?: string;
}

export interface SkillDraftProvenance {
  created_by?: string;
  created_by_agent?: string;
  source?: string;
  created_at?: string;
  revision_of?: string;
  [key: string]: unknown;
}

export interface SkillDraftDetail {
  skill_id?: string;
  layout?: "file" | "folder";
  files?: SkillDraftFile[];
  provenance?: SkillDraftProvenance;
  revision_diff?: string;
  revision_diffs?: SkillRevisionDiff[];
  [key: string]: unknown;
}

export interface SkillCreateResult {
  status: string;
  skill_id: string;
  layout: "file" | "folder";
  files?: string[];
  inbox_href: string;
}

export interface UploadFile {
  path: string;
  content: string;
}

export interface AuthConfig {
  mode: "oidc" | "static" | "disabled";
  issuer?: string;
  client_id?: string;
  authorization_endpoint?: string;
  token_endpoint?: string;
  audience?: string | null;
  token_type?: "access" | "id";
  scopes?: string[];
  allow_static_fallback?: boolean;
  error?: string;
  permissions?: string[];
  roles?: string[];
  authenticated?: boolean;
}

export interface ProgramSummary {
  id: string;
  summary?: string;
  display_name?: string;
  current_phase?: string;
  status?: string;
  updated_at?: string;
  artifacts?: Record<string, unknown>;
  program_type?: string;
  program_definition_version?: string;
  program_definition_revision?: string;
  project_id?: string;
  project_id_source?: string;
  excluded_from_autoshare?: boolean;
  owner?: string;
  child_count?: number;
  waiting_on_kind?: string;
  waiting_on_event?: string;
  wait_age_seconds?: number;
  escalated?: boolean;
  recommended_action?: string;
  compensation_status?: string;
  visibility?: ProgramVisibility;
}

export type ProgramVisibility = "private" | "public";
export type ProgramGrantLevel = "read" | "write" | "approve" | "admin";
export type ProgramAccessLevel = "none" | ProgramGrantLevel;

export interface ProgramGrant {
  principal_type: "user" | "team";
  principal_id: string;
  level: ProgramGrantLevel;
  email?: string | null;
  display_name?: string | null;
  granted_by?: string | null;
}

export interface ProgramAccessList {
  program_id: string;
  access_root_id?: string;
  inherited?: boolean;
  visibility?: ProgramVisibility;
  owner?: {
    subject: string;
    email?: string | null;
    display_name?: string | null;
  } | null;
  grants: ProgramGrant[];
  access_level?: ProgramAccessLevel;
}

export interface DirectorySearch {
  users: Array<{
    subject: string;
    email?: string | null;
    display_name?: string | null;
  }>;
  teams: Array<{ slug: string; display_name?: string; member_count?: number }>;
}

export interface PortfolioFilters {
  status: string;
  phase: string;
  owner: string;
  waitingHours: string;
}

export interface PhaseState {
  state: string;
  workflow_id?: string;
  workflow_type?: string;
  workflow_definition_version?: string;
  active_step?: string;
  pending_approvals?: unknown[];
}

export interface ProgramTopologyNode {
  id: string;
  default_workflow_type?: string;
  terminal?: boolean;
  [key: string]: unknown;
}

export interface ProgramTopologyEdge {
  source: string;
  target: string;
  mode?: string;
  [key: string]: unknown;
}

export interface ProgramTopology {
  program_type?: string;
  definition_version?: string;
  display_name?: string;
  nodes?: ProgramTopologyNode[];
  edges?: ProgramTopologyEdge[];
  startable_nodes?: string[];
  [key: string]: unknown;
}

export interface PinnedWorkflowVersion {
  workflow_type?: string;
  definition_version?: string;
  [key: string]: unknown;
}

export interface ProgramEvidenceExport {
  filename: string;
  sha256: string;
}

export interface ProgramStatus {
  program_id?: string;
  summary?: string;
  current_phase?: string;
  entry_phase?: string;
  status?: string;
  program_type?: string;
  program_definition_version?: string;
  program_definition_revision?: string;
  /** Visible/executed branch order from the pinned snapshot (or legacy compat topology). */
  phase_order?: string[];
  phases?: Record<string, PhaseState>;
  /** Full pinned snapshot topology when exposed by status; otherwise loaded from program detail. */
  topology?: ProgramTopology;
  program_definition_snapshot?: ProgramTopology;
  resolved_workflow_versions?: Record<string, PinnedWorkflowVersion>;
  active_workflow_id?: string;
  artifacts?: Record<string, unknown>;
  waiting_on?: {
    kind?: string;
    match?: { task_id?: string; step_name?: string };
    since?: string;
    escalated?: boolean;
  } | null;
  recommended_action?: string;
  compensation?: {
    status?: string;
    failures?: Array<{ kind?: string; ref?: string; detail?: string }>;
  } | null;
  project_id?: string;
  project_id_source?: string;
  excluded_from_autoshare?: boolean;
  outbound_link_count?: number;
  inbound_link_count?: number;
  access_level?: ProgramAccessLevel;
  visibility?: ProgramVisibility;
  links?: {
    outbound?: Array<{ to_program_id?: string; from_program_id?: string }>;
    inbound?: Array<{ to_program_id?: string; from_program_id?: string }>;
  };
}

export interface ProgramDetail {
  id?: string;
  summary?: string;
  program_type?: string;
  program_definition_version?: string;
  program_definition_revision?: string;
  program_definition_snapshot?: ProgramTopology | string | null;
  resolved_workflow_versions?:
    Record<string, PinnedWorkflowVersion> | string | null;
  [key: string]: unknown;
}

export interface WorkflowTask {
  id?: string;
  step_name?: string;
  agent_id?: string;
  status?: string;
  approval_required?: boolean;
  approval_status?: string;
  created_at?: string;
  updated_at?: string;
}

export interface CronProgramConfig {
  program_type: string;
  summary: string;
  entry_node?: string;
  artifacts?: Record<string, unknown>;
  input?: Record<string, unknown>;
  notify?: { channel: string; text?: string };
}

export interface CronJob {
  name: string;
  agent_id: string;
  cron?: string;
  interval_seconds?: number;
  prompt?: string;
  skill_id?: string;
  skill_hints?: string[];
  timezone?: string;
  active_start?: string;
  active_end?: string;
  announce?: Record<string, unknown>;
  kind?: "cron" | "system";
  handler?: string;
  program?: CronProgramConfig;
  last_run?: number | null;
  next_run?: string | null;
}

export interface SessionSummary {
  session_id: string;
  agent_id?: string;
  source?: string;
  binding_key?: string;
  started_at?: string;
  /** The conversation's opening user message, shortened (the list names it by this). */
  first_message?: string;
  /** A title, if the API ever stores one; preferred over the first message. */
  title?: string;
}

export interface TranscriptHit {
  session_id: string;
  seq: number;
  role: string;
  snippet: string;
  created_at?: string;
  agent_id?: string;
  source?: string;
}

export type HealthStatus = "ok" | "degraded" | "unavailable" | "not_configured";

export interface ComponentHealth {
  status: HealthStatus;
  detail?: string | null;
}

export interface HealthReport {
  status: HealthStatus;
  version?: string;
  components?: Record<string, ComponentHealth>;
  metrics?: Record<string, number>;
}

export interface ChatMessage {
  role?: "user" | "assistant" | "tool" | "system" | string;
  content?: unknown;
  text?: string;
  name?: string;
  created_at?: string;
}

export interface SessionMessageResponse {
  status?: string;
  session_id?: string;
  output?: { summary?: string; [key: string]: unknown } | string | null;
  reply?: string;
  content?: string;
  message?: string;
  error?: string | null;
}

export interface NormalizedComponentHealth extends ComponentHealth {
  name: string;
  label: string;
}

export interface NormalizedHealthReport {
  status: HealthStatus;
  version?: string;
  components: NormalizedComponentHealth[];
}

export interface ArtifactRow {
  key: string;
  label: string;
  value: string;
  href?: string;
  expandable: boolean;
}

export type RegistryType = "npm" | "pypi" | "maven" | "docker";

export interface Project {
  id: string;
  tenant_id: string;
  key: string;
  name: string;
  team_slug: string | null;
  jira_project_key: string | null;
  default_base_branch: string | null;
  /** Gherkin acceptance tests: auto (repos with no tests or already using Gherkin), always, never. */
  bdd_mode?: "auto" | "always" | "never";
  revision_autonomy?: "autonomous" | "standard" | "conservative";
  max_parallel_tickets?: number;
  worker_cpu: number | null;
  worker_memory_mb: number | null;
  can_manage?: boolean;
}

export interface KnowledgeNote {
  id: string;
  scope: "org" | "project";
  project_id: string | null;
  kind: "avoid" | "howto";
  title: string;
  body: string;
  why: string;
  applies_to: string[];
  exception_to: string | null;
  status: "proposed" | "active" | "retired" | "rejected";
  version: number;
  evidence: { type?: string; ref?: string; url?: string; excerpt?: string }[];
  source: string;
  proposal_action: string;
  revision_of: string | null;
  base_version: number | null;
  promoted_from: string | null;
  use_count: number;
  updated_at?: string | null;
  tenant_id?: string;
  proposed_by?: string | null;
  approved_by?: string | null;
  created_at?: string | null;
  last_used_at?: string | null;
}

export type KnowledgeEvidence = KnowledgeNote["evidence"][number];

/** A note as the Memory page's list and detail routes return it. */
export interface MemoryNote extends KnowledgeNote {
  project_key: string | null;
  can_write: boolean;
  score?: number;
}

export interface MemoryProject {
  id: string;
  key: string;
  name: string;
}

export interface MemoryListResponse {
  notes: MemoryNote[];
  mode: "hybrid" | "text" | "list";
  is_admin: boolean;
  projects: MemoryProject[];
}

export interface MemoryNoteVersion {
  version: number;
  snapshot?: Record<string, unknown>;
  changed_by: string | null;
  change_reason: string | null;
  created_at: string | null;
}

export interface MemoryDetailResponse {
  note: MemoryNote;
  versions: MemoryNoteVersion[];
  project: MemoryProject | null;
  can_write: boolean;
  is_admin: boolean;
  drafted_from: KnowledgeEvidence[];
}

export interface ProjectRegistry {
  id: string;
  project_id: string;
  type: RegistryType;
  url: string;
  scope: string | null;
  username: string | null;
  has_credential: boolean;
  last_tested_at: string | null;
  last_test_ok: boolean | null;
  last_test_error: string | null;
}

export interface GitHubOverview {
  apps: {
    host: string;
    configured: boolean;
    app_id: string;
    app_slug: string;
    source: "environment" | "stored" | "";
    webhook_secret: boolean;
    install_url: string;
  }[];
  installations: {
    host: string;
    installation_id: number;
    account_login: string;
    account_type: string;
    repository_selection: string;
    suspended: boolean;
    repositories: string[];
    synced_at: string | null;
  }[];
  webhooks: {
    host: string;
    last_received_at: string | null;
    last_day: number;
  }[];
  rate_limits: {
    host: string;
    remaining: number;
    limit: number;
    reset: number;
    observed_at: number;
  }[];
  pat_fallback: boolean;
  can_sync: boolean;
}

export interface ProjectRepository {
  id: string;
  project_id: string;
  github_host: string;
  owner: string;
  repo: string;
  full_name: string;
  repo_url: string;
  installation_id: number | null;
  default_branch: string | null;
  role: string | null;
}

export interface ProjectChecklistItem {
  id: string;
  title: string;
  status: "ok" | "warning" | "failing";
  summary: string;
  details: string[];
  fix: string;
  /** A console route (#/...) where the item is fixed, when there is one. */
  fix_link: string;
}

export interface ProjectChecklist {
  project_id: string;
  items: ProjectChecklistItem[];
  ready: number;
  total: number;
  summary: string;
}

export type BudgetStatus = "ok" | "warning" | "reached";

export interface TeamBudgetOverride {
  id: string;
  team_id: string;
  month: string | null;
  scope: "month" | "permanent";
  amount_usd: number;
  raised_by: string;
  reason: string;
  created_at: string;
}

export interface TeamBudget {
  id: string;
  slug: string;
  display_name: string;
  budget_usd: number;
  spent_usd: number;
  /** spent_usd's parts: model tokens and coding workers' compute (an estimate). */
  model_spent_usd?: number;
  compute_spent_usd?: number;
  percent: number;
  status: BudgetStatus;
  held_tasks: number;
  overrides: TeamBudgetOverride[];
  can_raise: boolean;
}

export interface BudgetsOverview {
  month: string;
  currency: string;
  default_team_monthly: number;
  warn_at_percent: number;
  manager_max_monthly: number;
  teams: TeamBudget[];
  unassigned_spent_usd?: number;
  is_admin: boolean;
  raise_limit: number | null;
}

export type ProgramBudgetAction = "downgrade" | "stop";

/** A delivery program's own LLM budget: a total, not monthly. budget_usd 0 means none. */
export interface ProgramOwnBudget {
  budget_usd: number;
  source: "program" | "default" | "none";
  spent_usd: number;
  spent_month_usd: number;
  percent: number | null;
  status: BudgetStatus | "none";
  action: ProgramBudgetAction;
  currency: string;
  warn_at_percent: number;
  held_jobs: number;
  set_by: string | null;
  set_at: string | null;
  can_set: boolean;
  set_limit: number | null;
  /** spent_usd's parts: model tokens and coding workers' compute (an estimate at list prices). */
  model_spent_usd?: number;
  compute_spent_usd?: number;
  /** Whether compute counts toward the budget (compute_pricing.include_in_budgets). */
  compute_in_budgets?: boolean;
}

export interface ProgramBudget {
  team: Pick<
    TeamBudget,
    "id" | "slug" | "display_name" | "status" | "percent" | "held_tasks"
  > | null;
  program?: ProgramOwnBudget | null;
}

export interface TimelineBar {
  task_id: string;
  step_name: string;
  label: string;
  category: "coding" | "ci" | "review" | "qa" | "merge" | "decision" | "paused" | "other";
  status: string;
  run: number;
  start: string;
  end: string;
  seconds: number;
  open: boolean;
}

export interface LiveItem {
  workflow_id: string;
  workflow_type: string;
  label: string;
  state: string;
  kind: string;
  current_step: string;
  revisions: number;
  pr_url: string;
  stuck_task_id: string;
  coding_job?: CodingJobProgress | null;
  jira_issue_key: string;
  waiting_on: "you" | "paused" | "agent" | "ci" | "queue" | "done";
  in_step_since: string;
  in_step_seconds: number;
  started_at: string;
  elapsed_seconds: number;
  stronger_model: boolean;
  timeline: TimelineBar[];
  program_id?: string;
  program_label?: string;
  /** The pause covering this ticket (its own, its queue's, its program's), or null. */
  paused?: PauseEntry | null;
  /** The run waiting for the resume when one is held: revision, first_run, refresh, retry. */
  held?: string;
  /** The ticket's own title (Jira summary or work order heading); empty when unknown. */
  title?: string;
  /** you: a step waits for a person; paused; loop: going in circles; queued: waiting for a coding slot; ok: on track. */
  health?: LiveHealth;
  /** Why it is going in circles, e.g. "Code review raised the same point in attempts 3, 4 and 5". */
  health_reason?: string;
  /** 0-4 into Building, Testing, Code review, QA, Merge; -1 before the first coding run starts. */
  stage?: number;
  stage_label?: string;
  /** One plain line: "Running tests · re-checking 2 fixed tests". */
  status_line?: string;
  /** The coding attempt (first run is 1). */
  attempt?: number;
  attempt_detail?: {
    review_revisions: number;
    check_revisions: number;
    revision_ceiling: number;
    person_runs: number;
  };
}

export type LiveHealth = "you" | "paused" | "loop" | "queued" | "ok";

/** A ticket or work order that finished in the last day (the Live page keeps today's). */
export interface LiveFinished {
  workflow_id: string;
  program_id: string;
  jira_issue_key: string;
  label: string;
  title: string;
  outcome: string;
  finished_at: string;
  pr_url: string;
}

/** A queued ticket that has not started yet. */
export interface LiveUpNext {
  jira_issue_key: string;
  program_id: string;
  program_label: string;
}

export interface LiveResponse {
  generated_at: string;
  items: LiveItem[];
  capacity: { running: number; queued: number; limit: number | null };
  /** All coding paused by an admin (System page), or null. */
  paused?: PauseEntry | null;
  finished?: LiveFinished[];
  up_next?: LiveUpNext[];
}

export type PauseScope = "ticket" | "program" | "global";

/** One pause (GET /admin/pause, Live, the program board): who paused it, when and why. */
export interface PauseEntry {
  scope?: "ticket" | "queue" | "program" | "global";
  target_id?: string;
  by?: string;
  at?: string;
  reason?: string;
  label?: string;
  kind?: string;
}

export interface HeldTask {
  task_id: string;
  workflow_id: string;
  step_name: string;
  program_id?: string | null;
  hold: { kind?: string; since?: string; by?: string; scope?: string };
  still_paused: boolean;
}

export interface PauseState {
  global: PauseEntry | null;
  programs: (PauseEntry & { program_id: string })[];
  workflows: (PauseEntry & { workflow_id: string; program_id?: string; held: HeldTask[] })[];
  held: HeldTask[];
  can_pause_global: boolean;
}

export type SelfCheckStatus = "ok" | "violation" | "error" | "skipped" | "disabled" | "pending";

export interface SelfCheck {
  id: string;
  title: string;
  status: SelfCheckStatus;
  summary: string;
  last_violation?: { at: string; summary: string } | null;
}

export interface SelfChecksReport {
  checked_at?: string | null;
  checks: SelfCheck[];
}

export interface PauseResult {
  scope: PauseScope;
  target_id: string;
  status: "paused" | "already_paused" | "resumed" | "not_paused";
  message?: string;
  released?: { task_id: string; workflow_id: string; step_name: string; kind?: string }[];
}

export interface RunOutcome {
  outcome?: "merged" | "accepted" | "stopped" | "cancelled" | "failed" | "replaced" | "done";
  decided_by?: string;
  finished_at?: string;
}

export interface HistoryItem extends LiveItem, RunOutcome {
  project: string;
  repo: string;
  /** The model cost of the run's coding jobs; null when no job recorded usage. */
  cost_usd?: number | null;
}

export interface HistoryResponse {
  generated_at: string;
  days: number;
  items: HistoryItem[];
  total: number;
  facets: { projects: string[]; repos: string[]; outcomes: string[] };
}

export interface MetricsTicket {
  workflow_id: string;
  program_id: string;
  program_label: string;
  jira_issue_key: string;
  /** The ticket's own title, empty when unknown. */
  title?: string;
  label: string;
  pr_url: string;
  project: string;
  repo: string;
  outcome: string;
  finished_at: string;
  revisions: number;
  revisions_by_trigger: Record<string, number>;
  first_try: boolean;
  time_to_merge_seconds: number | null;
  you_seconds: number;
  agent_seconds: number;
  coding_runs: number;
  reviewed_runs: number;
  review_fixed: number;
  gate_compared: number;
  gate_disagreed: number;
  cost_usd: number;
  strong_cost_usd: number;
  lost_jobs: number;
  merged_at?: string;
  interventions?: string[];
  autonomous?: boolean;
  versions?: Record<string, unknown>;
  guard?: MetricsTicketGuard;
}

/** Post-merge signals for one ticket: a count, or null when it could not be read ("unknown"). */
export interface MetricsTicketGuard {
  reverts: number | null;
  jira_bugs: number | null;
  smoke_failures: number | null;
  arbiter_overruled: number | null;
  problems: number;
  unknown: string[];
  merged_at: string;
  window_open: boolean;
  window_days: number;
}

export interface MetricsGuardSignal {
  count: number | null;
  checked: number;
  unknown: number;
}

export interface MetricsGuardSummary {
  window_days: number;
  merged: number;
  tickets_with_problems: number;
  problem_rate: number | null;
  fully_checked: number;
  window_open: number;
  signals: Record<"reverts" | "jira_bugs" | "smoke_failures" | "arbiter_overruled", MetricsGuardSignal>;
}

export interface MetricsAutonomy {
  autonomous: number;
  rate: number | null;
  merged_share: number | null;
  intervened: number;
  by_kind: Record<string, number>;
}

export interface ImprovementBudgetStatus {
  month: string;
  cap_usd: number;
  spent_usd: number | null;
  remaining_usd: number | null;
  paused: boolean;
  by_purpose: Record<string, { spent_usd: number; charges: number }>;
  available: boolean;
}

/** One side of a canary: candidate or control tickets (see ts_harness.improvement.canary). */
export interface CanarySide {
  tickets: number;
  finished: number;
  merged: number;
  autonomy_rate: number | null;
  problem_rate: number | null;
  tickets_with_problems: number;
  cost_median_usd?: number | null;
  time_to_merge_median_seconds?: number | null;
}

export interface ReplayScore {
  blocks: number;
  passes: number;
  caught: number;
  false_blocks: number;
  catch_rate: number | null;
  false_block_rate: number | null;
  agreement: number | null;
}

export interface ImprovementEvaluation {
  kind?: string;
  status: string;
  reason?: string;
  at?: string;
  cases?: number;
  compared?: number;
  cost_usd?: number;
  scores?: { current: ReplayScore; candidate: ReplayScore };
}

export type ImprovementStatus =
  | "proposed"
  | "evaluating"
  | "canary"
  | "awaiting_approval"
  | "promoted"
  | "rolled_back"
  | "rejected";

/** A self-improvement proposal (ts_harness.improvement.proposals). */
export interface ImprovementProposal {
  id: number;
  type: "knowledge_note" | "skill_edit" | "setting_change" | "fragment_change" | "needs_design";
  status: ImprovementStatus;
  target: string;
  title: string;
  summary: string;
  pattern_key: string;
  metric: string;
  expected_effect: string;
  risk: string;
  change: {
    diff?: string;
    files?: string[];
    setting?: { name: string; old: unknown; new: unknown };
    note?: { title: string; body: string; scope?: string };
    note_id?: string;
    idea?: string;
    original_type?: string;
    off_limits?: { match?: string; why?: string; section?: string };
    offline_check?: string;
  };
  evidence: {
    tickets?: number;
    pattern?: string;
    examples?: string[];
    refs?: { workflow_id?: string; jira_issue_key?: string; pr_url?: string; project?: string }[];
    digest_id?: string;
  };
  evaluation?: ImprovementEvaluation | null;
  evaluations?: ImprovementEvaluation[];
  canary?: {
    started_at?: string;
    share?: number;
    variant?: string;
    latest?: {
      checked_at: string;
      candidate: CanarySide;
      control: CanarySide;
      decision?: { action: string; reason: string };
    };
  } | null;
  promotion?: { method: string; pr_url?: string; reason?: string; by?: string; at?: string } | null;
  history?: { status?: string; from?: string; actor?: string; reason?: string; at?: string }[];
  cost_usd: number;
  created_at?: string;
  updated_at?: string;
}

export interface ImprovementsResponse {
  available: boolean;
  proposals: ImprovementProposal[];
  budget: ImprovementBudgetStatus;
  rules: {
    replay: { cases: number; min_each: number; catch_margin: number };
    canary: { share: number; min_tickets: number; autonomy_margin: number; max_days: number; enabled: boolean };
  };
}

export interface MetricsStats {
  median: number | null;
  mean: number | null;
  max: number | null;
}

export interface MetricsSummary {
  tickets: number;
  finished: number;
  merged: number;
  first_try: number;
  first_try_rate: number | null;
  revisions: MetricsStats & { total: number; by_trigger: Record<string, number> };
  time_to_merge_seconds: MetricsStats;
  you_seconds: number;
  agent_seconds: number;
  you_share: number | null;
  coding_runs: number;
  reviewed_runs: number;
  review_catch_rate: number | null;
  review_fixed: number;
  gate_compared: number;
  gate_disagreed: number;
  gate_disagreement_rate: number | null;
  cost_usd: { median: number | null; total: number };
  strong_cost_share: number | null;
  lost_jobs: number;
  autonomy?: MetricsAutonomy;
  guard?: MetricsGuardSummary;
}

export interface MetricsResponse {
  generated_at: string;
  days: number;
  include_running: boolean;
  summary: MetricsSummary;
  weekly: { week: string; tickets: number; first_try_rate: number | null; autonomy_rate?: number | null; revisions_mean: number }[];
  tickets: MetricsTicket[];
  facets: { projects: string[]; repos: string[]; group_keys?: string[] };
  group_by?: string;
  groups?: { value: string; tickets: number; summary: MetricsSummary }[];
  improvement_budget?: ImprovementBudgetStatus;
  harness_loop?: HarnessLoopStatus;
}

/** One failure class the harness filed against its own repository (sanitised: no client data). */
export interface HarnessSelfIssue {
  id: string;
  fingerprint: string;
  source: "arbiter" | "ops_alert";
  kind: "code" | "configuration" | "operations" | "unknown";
  component: string;
  title: string;
  occurrences: number;
  first_seen: string;
  last_seen: string;
  issue_number: number | null;
  issue_url: string | null;
  issue_state: string | null;
  fix_status: "none" | "not_fixable" | "needs_human" | "started" | "pr_open" | "merged" | "closed" | "failed";
  fix_reason: string;
  fix_pr_url: string | null;
  fix_started_at: string | null;
  fix_charged_usd: number;
  last_error: string;
}

/** The harness-level loop: switches, what an admin must configure, filed issues and self-fix PRs. */
export interface HarnessLoopStatus {
  settings: { repo: string; branch: string; file_issues: boolean; self_fix: boolean; problems: string[] };
  available: boolean;
  checked_at?: string;
  problems: string[];
  issues: HarnessSelfIssue[];
  limits?: { open_fixes: number; max_open: number; fixes_last_7_days: number; max_per_week: number };
}

export interface StoryFinding {
  severity: string;
  category: string;
  file: string;
  line: number;
  message: string;
}

export interface PrePushReview {
  model?: string;
  reviews?: number;
  fixed?: number;
  open_blocking?: StoryFinding[];
  summary?: string;
  status?: string;
}

export interface WorkerResources {
  cpus?: number;
  memory_mb?: number;
  test_workers?: number;
}

/** How a coding run's compute cost was estimated (recorded when the job ended). */
export interface ComputeDetail {
  cpus?: number;
  memory_mb?: number;
  seconds?: number;
  billed_seconds?: number;
  size_source?: string;
  launcher?: string;
  pricing?: "cloud" | "local";
  price_vcpu_hour?: number;
  price_gb_hour?: number;
  note?: string;
}

export interface StoryEvent {
  at: string;
  kind: "coding" | "ci" | "gate" | "wait" | "decision" | "done" | "paused";
  title: string;
  subtitle?: string;
  status: "ok" | "blocked" | "failed" | "running" | "done" | "paused";
  seconds?: number | null;
  model?: string;
  queued_seconds?: number;
  /** The model cost (tokens); kept for older readers. */
  cost_usd?: number | null;
  model_cost_usd?: number | null;
  compute_cost_usd?: number | null;
  total_cost_usd?: number | null;
  compute?: ComputeDetail | null;
  phases?: Record<string, number> | null;
  /** Timed steps inside each phase ("reviewing (round 1)", "pushing the branch"). */
  steps?: Record<string, StepTiming[]> | null;
  review?: PrePushReview | null;
  /** What the coding worker had: CPUs, memory and the test workers verification used. */
  worker?: WorkerResources | null;
  outcome?: string;
  findings?: StoryFinding[];
  other_findings?: number;
}

export interface CurrentRun {
  title: string;
  /** The running coding job: its file changes are on the run's live feed. */
  job_id?: string;
  model: string;
  started_at: string;
  seconds: number | null;
  queued: boolean;
  phase: string;
  phase_seconds?: number | null;
  detail: string;
  done: Record<string, number>;
  steps?: Record<string, StepTiming[]>;
  /** False when the job has no pre-push reviewer: the card leaves that row out. */
  pre_push_review?: boolean;
}

export interface StepTiming {
  label: string;
  seconds: number;
  active?: boolean;
}

export interface TicketStoryResponse {
  workflow_id: string;
  generated_at: string;
  started_at: string;
  events: StoryEvent[];
  current_run: CurrentRun | null;
  totals: { category: string; label: string; seconds: number; share: number }[];
  /** The model cost (tokens). */
  cost_usd: number;
  model_cost_usd?: number;
  compute_cost_usd?: number;
  total_cost_usd?: number;
  compute_minutes?: number;
  compute_runs?: number;
  /** The ticket's own title (from its work order). */
  title?: string;
  /** Where the time went in plain words: setup, code, testing, review, waiting. */
  time_split?: { key: "setup" | "code" | "testing" | "review" | "waiting"; label: string; seconds: number; share: number }[];
}

/** GET /admin/workflows/{id}/take-over: what a person needs to continue a ticket by hand. */
export interface TakeOverCommand {
  label: string;
  command: string;
}

export interface TakeOver {
  workflow_id: string;
  task_id: string;
  step_name: string;
  repo_url: string;
  repo: string;
  base_branch: string;
  branch: string;
  head_sha: string;
  pr_url: string;
  commands: TakeOverCommand[];
  install_commands_known: boolean;
  checks: { label: string; command: string; passed: boolean | null }[];
  findings_source: string;
  findings: StoryFinding[];
  work_order: { id: string; text: string; truncated: boolean };
  next_step: string;
}

export interface BoardItem {
  key: string;
  title: string;
  column: string;
  blocked_by: string[];
  item: (LiveItem & RunOutcome) | null;
  attempts?: (LiveItem & RunOutcome)[];
}

/** A person's scope amendment to a running work order (GET /admin/workflows/{id}/amendments). */
export interface WorkOrderAmendment {
  id: string;
  text: string;
  person: string;
  source: string;
  date: string;
  at: string;
  comment_id?: string;
  pr_url?: string;
}

export interface WorkOrderAmendments {
  workflow_id: string;
  original: string;
  current: string;
  amendments: WorkOrderAmendment[];
}

export interface BoardResponse {
  generated_at: string;
  program_id: string;
  columns: string[];
  items: BoardItem[];
  totals: { category: string; label: string; seconds: number; share: number }[];
  parallel_limit: number | null;
  /** The pause covering the program (its own, a parent program's, or all coding), or null. */
  paused?: PauseEntry | null;
}

/** One file change a coding run made (the live feed). */
export interface FileEvent {
  id: number;
  job_id: string;
  at: string | null;
  kind: "created" | "edited" | "deleted" | "renamed" | "restored" | "bulk";
  path: string;
  from_path?: string | null;
  paths?: string[];
  file_count: number;
  bulk_kind?: string | null;
  additions: number;
  deletions: number;
  step: string;
  actor: "agent" | "harness";
  truncated: boolean;
  binary: boolean;
  masked: boolean;
  work_order_id?: string | null;
  program_id?: string | null;
  workflow_id?: string | null;
  /** The ticket's own title (the global feed only), empty when unknown. */
  ticket_title?: string;
  job_status?: string | null;
  excerpt?: string;
}

export interface FileEventList {
  events: FileEvent[];
  next_after: number;
}

export interface FileEventDetail {
  event: FileEvent;
  history: FileEvent[];
  failed_checks: { check?: string; command?: string; output_tail?: string }[];
  pr_url?: string | null;
  branch?: string | null;
}
