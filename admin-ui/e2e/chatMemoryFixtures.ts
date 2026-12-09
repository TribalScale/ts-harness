/**
 * Gateway answers for the Chat and Memory pages in the browser tests and review screenshots,
 * kept apart from fixtures.ts so other pages' fixtures can change without touching these.
 * Neutral sample data: Jira project PROJ, repositories org/web and org/api.
 */
import type { MemoryDetailResponse, MemoryListResponse, MemoryNote, SessionSummary } from "../src/api/types";

function ago(seconds: number): string {
  return new Date(Date.now() - seconds * 1000).toISOString();
}

const HOUR = 3600;
const DAY = 24 * HOUR;

export const CHAT_SESSION_ID = "60731746-5b1e-4c55-9a51-3f2a0c7d1e01";

export function chatSessions(): SessionSummary[] {
  return [
    {
      session_id: CHAT_SESSION_ID,
      agent_id: "orchestrator",
      source: "web",
      binding_key: "web:review-1",
      started_at: ago(2 * HOUR),
      first_message: "What is blocking PROJ-12 and can you start the delivery program for it?",
    },
    {
      session_id: "4604e4e0-0f6a-4b8e-8d0c-6c3b7a1d2e02",
      agent_id: "orchestrator",
      source: "web",
      binding_key: "web:review-2",
      started_at: ago(DAY + 3 * HOUR),
      first_message: "Summarize delivery status for org/web this week",
    },
    {
      session_id: "a5c8c0d2-7e3f-4a1b-b2c4-1d9e8f7a6b03",
      agent_id: "orchestrator",
      source: "web",
      binding_key: "web:review-3",
      started_at: ago(2 * DAY + HOUR),
      first_message: "Which approvals need attention?",
    },
    {
      session_id: "04f52e27-3c2d-4e1f-9a8b-7c6d5e4f3a04",
      agent_id: "builder-agent",
      source: "web",
      binding_key: "web:review-4",
      started_at: ago(5 * DAY),
      first_message: "Draft a program that files bugs from support emails as PROJ tickets",
    },
    {
      session_id: "b58d3c25-1a2b-4c3d-8e9f-0a1b2c3d4e05",
      agent_id: "orchestrator",
      source: "web",
      binding_key: "web:review-5",
      started_at: ago(12 * DAY),
    },
  ];
}

export function chatMessages() {
  return {
    session_id: CHAT_SESSION_ID,
    agent_id: "orchestrator",
    source: "web",
    program_id: "prog-proj-12",
    messages: [
      { role: "user", content: "What is blocking PROJ-12 and can you start the delivery program for it?" },
      {
        role: "assistant",
        content: "",
        tool_calls: [
          {
            id: "call-1",
            type: "function",
            function: { name: "workflow_status", arguments: JSON.stringify({ ticket_key: "PROJ-12" }) },
          },
          {
            id: "call-2",
            type: "function",
            function: { name: "recall_memory", arguments: JSON.stringify({ query: "checkout tests org/web" }) },
          },
        ],
      },
      { role: "tool", tool_call_id: "call-1", content: JSON.stringify({ status: "blocked", ticket: "PROJ-12" }) },
      { role: "tool", tool_call_id: "call-2", content: JSON.stringify({ notes: [] }) },
      {
        role: "assistant",
        content: JSON.stringify({
          summary:
            "PROJ-12 is waiting on a failing checkout test in org/web (https://github.com/org/web/pull/41). Do you want me to start the delivery program so it gets fixed and re-reviewed?",
        }),
      },
      { role: "user", content: "Yes, start it." },
      {
        role: "assistant",
        content: "",
        tool_calls: [
          {
            id: "call-3",
            type: "function",
            function: { name: "start_program", arguments: JSON.stringify({ ticket_key: "PROJ-12" }) },
          },
        ],
      },
      {
        role: "tool",
        tool_call_id: "call-3",
        content: JSON.stringify({ program_id: "prog-proj-12", status: "running" }),
      },
      {
        role: "assistant",
        content:
          "Started. The program is fixing the checkout test now; I will ask you before anything merges.\n\nYou can follow it from the program page.",
      },
    ],
  };
}

export function chatSearchHits() {
  return {
    hits: [
      {
        session_id: CHAT_SESSION_ID,
        seq: 5,
        role: "assistant",
        snippet: "PROJ-12 is waiting on a failing checkout test in org/web",
        created_at: ago(2 * HOUR),
        agent_id: "orchestrator",
        source: "web",
      },
    ],
  };
}

const PROJECTS = [
  { id: "proj-1", key: "PROJ", name: "Storefront" },
  { id: "proj-2", key: "OPS", name: "Operations" },
];

function note(partial: Partial<MemoryNote> & Pick<MemoryNote, "id" | "title" | "body">): MemoryNote {
  return {
    scope: "project",
    project_id: "proj-1",
    project_key: "PROJ",
    kind: "howto",
    why: "",
    applies_to: [],
    exception_to: null,
    status: "active",
    version: 1,
    evidence: [],
    source: "manual",
    proposal_action: "add",
    revision_of: null,
    base_version: null,
    promoted_from: null,
    use_count: 0,
    can_write: true,
    proposed_by: null,
    approved_by: null,
    created_at: ago(10 * DAY),
    updated_at: ago(10 * DAY),
    ...partial,
  };
}

export const MEMORY_NOTE_ID = "8c258365-bfa7-4947-8abd-bc5f50cd396e";

export function memoryNotes(): MemoryNote[] {
  return [
    note({
      id: MEMORY_NOTE_ID,
      title: "Screenshot tests must match the designed state and fit at 1440×900 without wrapping the toolbar",
      body:
        "For screenshot tickets, seed each scenario to the exact designed state (statuses, expanded groups, stacked cards) and fix scenarios reused from earlier tickets too. Check a single-row toolbar and untruncated text at 1440×900; CI fonts are wider. Keep the designed labels.",
      why: "Five tickets stalled last week: QA rejected screenshots for the wrong seed state, a wrapped toolbar or cut-off text in CI, even though the functional tests passed.",
      applies_to: ["implement", "revise", "**/*.steps.ts", "**/fixtures/**"],
      status: "proposed",
      source: "drafted",
      proposed_by: "harness-improver",
      created_at: ago(4 * DAY),
      updated_at: ago(4 * DAY),
      evidence: [
        {
          type: "drafted_from",
          ref: "digest:arbiter:agent-off-track",
          url: "",
          excerpt: "5 tickets: the stuck-step arbiter classified a stopped step this way",
        },
        { type: "workflow", ref: "14b3278b-92eb-4632-8782-842babd43546", url: "", excerpt: "PROJ-45" },
        { type: "pr", ref: "", url: "https://github.com/org/web/pull/34", excerpt: "" },
        { type: "workflow", ref: "f3b652c2-9b1d-4f0c-8f9d-b8f98ac0ab85", url: "", excerpt: "PROJ-52" },
        { type: "pr", ref: "", url: "https://github.com/org/web/pull/38", excerpt: "" },
        { type: "workflow", ref: "3ab12911-50d5-44bd-a183-c488c5ac8e1d", url: "", excerpt: "PROJ-57" },
      ],
    }),
    note({
      id: "c0a1b2c3-0000-4000-8000-000000000002",
      title: "\"Restore to base\" means diff against the base branch, not the last commit",
      body: "In org/api, when review asks to restore a file, check it out from the PR's base branch, then commit only that file.",
      scope: "org",
      project_id: null,
      project_key: null,
      status: "proposed",
      source: "drafted",
      updated_at: ago(8 * DAY),
      evidence: [
        {
          type: "drafted_from",
          ref: "f3b652c2-9b1d-4f0c-8f9d-b8f98ac0ab85",
          url: "https://github.com/org/api/pull/12",
          excerpt: "failed_run: the review asked for a restore and the file came back from the wrong commit",
        },
        { type: "program", ref: "prog-proj-30", url: "", excerpt: "" },
      ],
    }),
    note({
      id: "c0a1b2c3-0000-4000-8000-000000000003",
      title: "Don't change the date-dependent packaging step to make a weekend test pass",
      body: "In org/api, the packaging step depends on the day of the week; fix the test's clock instead of the step.",
      kind: "avoid",
      status: "active",
      use_count: 14,
      approved_by: "lead@example.com",
      updated_at: ago(3 * DAY),
    }),
    note({
      id: "c0a1b2c3-0000-4000-8000-000000000004",
      title: "PR titles start with the ticket key",
      body: "Start every pull request title with the Jira key, for example \"PROJ-12: Fix checkout total\".",
      scope: "org",
      project_id: null,
      project_key: null,
      status: "active",
      use_count: 52,
      updated_at: ago(20 * DAY),
    }),
    note({
      id: "c0a1b2c3-0000-4000-8000-000000000005",
      title: "Run database migrations before the API tests",
      body: "The org/api test suite needs the schema migrated first; run the migrate script in setup.",
      kind: "howto",
      status: "retired",
      use_count: 9,
      updated_at: ago(40 * DAY),
    }),
  ];
}

export function memoryList(): MemoryListResponse {
  return { notes: memoryNotes(), mode: "hybrid", is_admin: true, projects: PROJECTS };
}

export function memoryDetail(id: string): MemoryDetailResponse | null {
  const found = memoryNotes().find((item) => item.id === id);
  if (!found) return null;
  return {
    note: found,
    versions: [
      {
        version: 1,
        snapshot: {},
        changed_by: found.proposed_by || "lead@example.com",
        change_reason: found.source === "drafted" ? "drafted from the weekly review" : "created",
        created_at: found.created_at || null,
      },
    ],
    project: found.project_id ? PROJECTS.find((project) => project.id === found.project_id) || null : null,
    can_write: true,
    is_admin: true,
    drafted_from: found.evidence.filter((item) => item.type === "drafted_from"),
  };
}

/**
 * The answer for a Chat or Memory API path, or undefined when the path is not one of theirs.
 * mockApi.ts calls this before its catch-all.
 */
export function chatMemoryResponse(path: string, method: string): unknown {
  if (method !== "GET") return undefined;
  if (path === "/admin/sessions") return { sessions: chatSessions(), total: chatSessions().length };
  if (path === "/admin/sessions/search") return chatSearchHits();
  if (path.startsWith("/admin/sessions/") && path.endsWith("/messages")) {
    const id = decodeURIComponent(path.split("/")[3] || "");
    return id === CHAT_SESSION_ID ? chatMessages() : { session_id: id, messages: [] };
  }
  if (path === "/admin/knowledge/notes") return memoryList();
  if (path.startsWith("/admin/knowledge/notes/")) {
    return memoryDetail(decodeURIComponent(path.slice("/admin/knowledge/notes/".length))) || undefined;
  }
  return undefined;
}
