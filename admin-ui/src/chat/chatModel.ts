/**
 * Presentation logic for the Chat page, kept out of the components so it can be tested on its own:
 * how a past conversation is named in the list, and how a stored transcript (user and assistant
 * turns, tool calls and tool results) reads as a clean chat with compact activity lines.
 */
import type { ChatMessage, SessionSummary } from "../api/types";
import { isTicketKey, linkName, pullRequestName, ticketFromUrl } from "../format/links";
import { relativeTime } from "../format/relativeTime";

export const UNTITLED_CONVERSATION = "New conversation";
const TITLE_CHARS = 120;

/** The conversation's first message (or the API's title), on one line; never an id. */
export function conversationTitle(session: Pick<SessionSummary, "first_message" | "title">): string {
  const raw = String(session.title || session.first_message || "");
  const line = raw.replace(/\s+/g, " ").trim();
  if (!line) return UNTITLED_CONVERSATION;
  return line.length > TITLE_CHARS ? `${line.slice(0, TITLE_CHARS - 1).trimEnd()}…` : line;
}

/** "orchestrator" is the default helper and goes unsaid; any other agent is named in words. */
export function agentName(agentId: string | null | undefined): string {
  const id = String(agentId || "").trim();
  if (!id || id === "orchestrator") return "";
  return id.replace(/[-_]+/g, " ");
}

/** "2 days ago" or "2 days ago · with program builder". */
export function conversationMeta(session: SessionSummary, now: number = Date.now()): string {
  const when = relativeTime(session.started_at, now) || "Time unknown";
  const agent = agentName(session.agent_id);
  return agent ? `${when} · with ${agent}` : when;
}

// ---- Transcript ----

export interface ChatLink {
  label: string;
  href: string;
  external: boolean;
}

export interface ChatActivity {
  key: string;
  label: string;
  detail: string;
  failed: boolean;
  links: ChatLink[];
}

export type TranscriptEntry =
  | { kind: "message"; id: string; role: "user" | "assistant"; text: string; failed: boolean }
  | { kind: "activity"; id: string; items: ChatActivity[] };

/** A transcript row as the API stores it, plus the local id and failure flag the thread adds. */
export interface TranscriptMessage extends ChatMessage {
  id: string;
  failed?: boolean;
  tool_calls?: unknown;
  tool_call_id?: string;
}

/** What each tool did, in words. Anything not listed reads "Used <tool name in words>". */
const TOOL_WORDS: Record<string, string> = {
  recall_memory: "Looked in memory",
  remember_memory: "Saved a note to memory",
  read_file: "Read a file",
  read_pr_file: "Read a file in a pull request",
  write_file: "Edited a file",
  patch_file: "Edited a file",
  search_files: "Searched files",
  exec: "Ran a command",
  background_logs: "Read command output",
  session_status: "Checked this conversation",
  sessions_list: "Listed conversations",
  sessions_history: "Read a past conversation",
  search_sessions: "Searched past conversations",
  propose_knowledge_note: "Suggested a lesson",
  propose_delegate_task: "Offered to hand work to another agent",
  delegate_task: "Handed work to another agent",
  read_skill_reference: "Read a skill guide",
  skill_doctor: "Checked a skill",
  propose_start_workflow: "Offered to start a workflow",
  start_workflow: "Started a workflow",
  workflow_status: "Checked a workflow",
  workflow_update: "Updated a workflow",
  propose_bridge_workflow: "Offered to connect a workflow",
  bridge_workflow: "Connected a workflow",
  propose_continue_delivery: "Offered to continue delivery",
  continue_delivery: "Continued delivery",
  propose_start_program: "Offered to start a program",
  start_program: "Started a program",
  program_status: "Checked a program",
  propose_set_program_project: "Offered to set a program's project",
  set_program_project: "Set a program's project",
  propose_link_program: "Offered to link a program",
  link_program: "Linked a program",
  unlink_program: "Unlinked a program",
  set_program_autoshare: "Changed program sharing",
  propose_advance_program: "Offered to move a program on",
  advance_program: "Moved a program to its next phase",
  workflow_approve: "Approved a step",
  workflow_reject: "Rejected a step",
  workflow_reject_with_feedback: "Sent a step back with feedback",
  cancel_workflow: "Cancelled a workflow",
  resume_external_event: "Resumed a waiting step",
  channel_send: "Sent a message",
  propose_skill: "Suggested a skill",
  run_coding_backend: "Started a coding run",
};

export function toolWords(name: string): string {
  const id = String(name || "").trim();
  if (!id) return "Used a tool";
  if (TOOL_WORDS[id]) return TOOL_WORDS[id];
  return `Used ${id.replace(/[-_.]+/g, " ")}`;
}

function parseObject(value: unknown): Record<string, unknown> | null {
  if (value && typeof value === "object" && !Array.isArray(value)) return value as Record<string, unknown>;
  if (typeof value !== "string" || !value.trim().startsWith("{")) return null;
  try {
    const parsed = JSON.parse(value);
    return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed : null;
  } catch {
    return null;
  }
}

/** Assistant turns are sometimes stored as `{"summary": "..."}`; show the summary. */
export function assistantText(content: unknown): string {
  const parsed = parseObject(content);
  if (parsed && typeof parsed.summary === "string") return parsed.summary;
  return typeof content === "string" ? content : "";
}

function messageText(message: TranscriptMessage): string {
  if (message.role === "tool" || message.role === "system") return "";
  const content = message.role === "assistant" ? assistantText(message.content) : message.content;
  if (typeof content === "string" && content.trim()) return content;
  if (typeof message.text === "string" && message.text.trim()) return message.text;
  return "";
}

const STRING_KEYS_FOR_TICKET = ["ticket_key", "jira_issue_key", "issue_key", "jira_key", "key"];
// Only the tool's own failure counts: a result that reports a *ticket* as blocked or failed is news,
// not a tool that did not work.
const FAILED_STATUSES = new Set(["error", "denied"]);

function ticketOf(...sources: (Record<string, unknown> | null)[]): string {
  for (const source of sources) {
    if (!source) continue;
    for (const key of STRING_KEYS_FOR_TICKET) {
      if (isTicketKey(source[key])) return String(source[key]).trim();
    }
  }
  return "";
}

function detailOf(args: Record<string, unknown> | null, ticket: string): string {
  if (ticket) return ticket;
  if (!args) return "";
  for (const key of ["query", "q"]) {
    const value = args[key];
    if (typeof value === "string" && value.trim()) return `“${value.trim()}”`;
  }
  for (const key of ["path", "file", "skill_id", "skill"]) {
    const value = args[key];
    if (typeof value === "string" && value.trim()) return value.trim();
  }
  return "";
}

function linksOf(args: Record<string, unknown> | null, result: Record<string, unknown> | null): ChatLink[] {
  const links: ChatLink[] = [];
  const seen = new Set<string>();
  const add = (link: ChatLink) => {
    if (seen.has(link.href)) return;
    seen.add(link.href);
    links.push(link);
  };
  const programId = String(result?.program_id || args?.program_id || "").trim();
  if (programId) add({ label: "Open program", href: `#/programs/${encodeURIComponent(programId)}`, external: false });
  for (const source of [result, args]) {
    if (!source) continue;
    for (const key of ["pr_url", "html_url", "url", "jira_url", "issue_url"]) {
      const value = source[key];
      if (typeof value !== "string" || !/^https?:\/\//.test(value)) continue;
      add({ label: pullRequestName(value) || ticketFromUrl(value) || linkName(value), href: value, external: true });
    }
  }
  return links;
}

interface ToolCall {
  id: string;
  name: string;
  args: Record<string, unknown> | null;
}

function toolCallsOf(message: TranscriptMessage): ToolCall[] {
  if (!Array.isArray(message.tool_calls)) return [];
  return message.tool_calls.map((raw, index) => {
    const call = (raw || {}) as Record<string, unknown>;
    const fn = (call.function || {}) as Record<string, unknown>;
    return {
      id: String(call.id || `${message.id}-call-${index}`),
      name: String(fn.name || call.name || ""),
      args: parseObject(fn.arguments ?? call.arguments ?? call.args),
    };
  });
}

/**
 * The transcript as chat entries: user and assistant turns as messages, and each run of tool
 * calls between them as one compact activity entry (what was done, in words, with links to the
 * program, pull request or ticket it touched). Raw tool payloads and system rows never show.
 */
export function transcriptEntries(messages: TranscriptMessage[]): TranscriptEntry[] {
  const results = new Map<string, Record<string, unknown> | null>();
  for (const message of messages) {
    if (message.role === "tool" && message.tool_call_id) {
      results.set(String(message.tool_call_id), parseObject(message.content));
    }
  }
  const entries: TranscriptEntry[] = [];
  for (const message of messages) {
    const calls = message.role === "assistant" ? toolCallsOf(message) : [];
    const text = messageText(message).trim() ? messageText(message) : "";
    if (text && (message.role === "user" || message.role === "assistant")) {
      entries.push({ kind: "message", id: message.id, role: message.role, text, failed: Boolean(message.failed) });
    }
    if (!calls.length) continue;
    const items = calls.map((call) => {
      const result = results.get(call.id) ?? null;
      const status = String(result?.status || "").toLowerCase();
      const ticket = ticketOf(call.args, result);
      return {
        key: call.id,
        label: toolWords(call.name),
        detail: detailOf(call.args, ticket),
        failed: Boolean(result?.error) || FAILED_STATUSES.has(status),
        links: linksOf(call.args, result),
      };
    });
    const last = entries[entries.length - 1];
    if (last?.kind === "activity") last.items.push(...items);
    else entries.push({ kind: "activity", id: `${message.id}-activity`, items });
  }
  return entries;
}

/** One line for a collapsed run of activity: "Checked a program and 2 more steps". */
export function activitySummary(items: ChatActivity[]): string {
  if (!items.length) return "";
  const first = items[0].label;
  if (items.length === 1) return first;
  const more = items.length - 1;
  return `${first} and ${more} more step${more === 1 ? "" : "s"}`;
}
