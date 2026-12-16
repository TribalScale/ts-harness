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
  /** What was typed, for a message sent from this page whose bubble also lists attached files. */
  sent_text?: string;
}

/**
 * What each tool did, and is doing, in words: the activity lines use the first, the thinking row
 * the second. Anything not listed reads "Used <tool name in words>" / "Using <tool name in words>".
 */
const TOOL_WORDS: Record<string, readonly [done: string, doing: string]> = {
  recall_memory: ["Looked in memory", "Searching memory"],
  remember_memory: ["Saved a note to memory", "Saving a note to memory"],
  read_file: ["Read a file", "Reading a file"],
  read_pr_file: ["Read a file in a pull request", "Reading a file in a pull request"],
  write_file: ["Edited a file", "Editing a file"],
  patch_file: ["Edited a file", "Editing a file"],
  search_files: ["Searched files", "Searching files"],
  exec: ["Ran a command", "Running a command"],
  background_logs: ["Read command output", "Reading command output"],
  session_status: ["Checked this conversation", "Checking this conversation"],
  sessions_list: ["Listed conversations", "Listing conversations"],
  sessions_history: ["Read a past conversation", "Reading a past conversation"],
  search_sessions: ["Searched past conversations", "Searching past conversations"],
  propose_knowledge_note: ["Suggested a lesson", "Suggesting a lesson"],
  propose_delegate_task: ["Offered to hand work to another agent", "Offering to hand work to another agent"],
  delegate_task: ["Handed work to another agent", "Handing work to another agent"],
  read_skill_reference: ["Read a skill guide", "Reading a skill guide"],
  skill_doctor: ["Checked a skill", "Checking a skill"],
  propose_start_workflow: ["Offered to start a workflow", "Offering to start a workflow"],
  start_workflow: ["Started a workflow", "Starting a workflow"],
  workflow_status: ["Checked a workflow", "Checking a workflow"],
  workflow_update: ["Updated a workflow", "Updating a workflow"],
  propose_bridge_workflow: ["Offered to connect a workflow", "Offering to connect a workflow"],
  bridge_workflow: ["Connected a workflow", "Connecting a workflow"],
  propose_continue_delivery: ["Offered to continue delivery", "Offering to continue delivery"],
  continue_delivery: ["Continued delivery", "Continuing delivery"],
  propose_start_program: ["Offered to start a program", "Offering to start a program"],
  start_program: ["Started a program", "Starting a program"],
  program_status: ["Checked a program", "Checking a program"],
  propose_set_program_project: ["Offered to set a program's project", "Offering to set a program's project"],
  set_program_project: ["Set a program's project", "Setting a program's project"],
  propose_link_program: ["Offered to link a program", "Offering to link a program"],
  link_program: ["Linked a program", "Linking a program"],
  unlink_program: ["Unlinked a program", "Unlinking a program"],
  set_program_autoshare: ["Changed program sharing", "Changing program sharing"],
  propose_advance_program: ["Offered to move a program on", "Offering to move a program on"],
  advance_program: ["Moved a program to its next phase", "Moving a program to its next phase"],
  workflow_approve: ["Approved a step", "Approving a step"],
  workflow_reject: ["Rejected a step", "Rejecting a step"],
  workflow_reject_with_feedback: ["Sent a step back with feedback", "Sending a step back with feedback"],
  cancel_workflow: ["Cancelled a workflow", "Cancelling a workflow"],
  resume_external_event: ["Resumed a waiting step", "Resuming a waiting step"],
  channel_send: ["Sent a message", "Sending a message"],
  propose_skill: ["Suggested a skill", "Suggesting a skill"],
  run_coding_backend: ["Started a coding run", "Starting a coding run"],
};

export function toolWords(name: string): string {
  const id = String(name || "").trim();
  if (!id) return "Used a tool";
  if (TOOL_WORDS[id]) return TOOL_WORDS[id][0];
  return `Used ${id.replace(/[-_.]+/g, " ")}`;
}

/** The same words while the tool runs: "Searching memory", "Starting a program". */
export function toolDoingWords(name: string): string {
  const id = String(name || "").trim();
  if (!id) return "Using a tool";
  if (TOOL_WORDS[id]) return TOOL_WORDS[id][1];
  return `Using ${id.replace(/[-_.]+/g, " ")}`;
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

// ---- While the assistant works ----

/**
 * The step the assistant is on in the current turn, in words ("Searching memory · “billing”"),
 * from the last tool call after your latest message; "" when it has not used a tool yet.
 */
export function currentStepWords(messages: TranscriptMessage[]): string {
  let lastUser = -1;
  messages.forEach((message, index) => {
    if (message.role === "user") lastUser = index;
  });
  for (let index = messages.length - 1; index > lastUser; index -= 1) {
    const message = messages[index];
    if (message.role !== "assistant") continue;
    const calls = toolCallsOf(message);
    if (!calls.length) continue;
    const call = calls[calls.length - 1];
    const detail = detailOf(call.args, ticketOf(call.args));
    const words = toolDoingWords(call.name);
    return detail ? `${words} · ${detail}` : words;
  }
  return "";
}

/** Ids the thread gives rows loaded from the server; anything else was added on this page. */
export const TRANSCRIPT_ID_PREFIX = "transcript-";

function isServerRow(message: TranscriptMessage): boolean {
  return message.id.startsWith(TRANSCRIPT_ID_PREFIX);
}

/**
 * The reloaded transcript with what this page added since its last load (the message you just
 * sent, the reply the send returned, a failed message) kept at the end until the server has
 * them. A local row counts as saved once a server row with the same role and text appears at or
 * after the position it was added at, so an earlier identical message never hides a new one and
 * nothing shows twice.
 */
export function mergeTranscript(server: TranscriptMessage[], local: TranscriptMessage[]): TranscriptMessage[] {
  const used = new Set<number>();
  const kept: TranscriptMessage[] = [];
  let serverRowsBefore = 0;
  for (const message of local) {
    if (isServerRow(message)) {
      serverRowsBefore += 1;
      continue;
    }
    const texts = new Set([messageText(message).trim(), String(message.sent_text || "").trim()].filter(Boolean));
    const match = server.findIndex(
      (row, index) =>
        index >= serverRowsBefore && !used.has(index) && row.role === message.role && texts.has(messageText(row).trim()),
    );
    if (match >= 0) used.add(match);
    else kept.push(message);
  }
  return kept.length ? [...server, ...kept] : server;
}

/** One line for a collapsed run of activity: "Checked a program and 2 more steps". */
export function activitySummary(items: ChatActivity[]): string {
  if (!items.length) return "";
  const first = items[0].label;
  if (items.length === 1) return first;
  const more = items.length - 1;
  return `${first} and ${more} more step${more === 1 ? "" : "s"}`;
}
