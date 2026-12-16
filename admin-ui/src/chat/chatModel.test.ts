import { describe, expect, it } from "vitest";
import {
  UNTITLED_CONVERSATION,
  activitySummary,
  agentName,
  assistantText,
  conversationMeta,
  conversationTitle,
  currentStepWords,
  mergeTranscript,
  toolDoingWords,
  toolWords,
  transcriptEntries,
  type TranscriptMessage,
} from "./chatModel";

describe("while the assistant works", () => {
  it("words a running tool from the same table as the activity lines", () => {
    expect(toolWords("recall_memory")).toBe("Looked in memory");
    expect(toolDoingWords("recall_memory")).toBe("Searching memory");
    expect(toolDoingWords("start_program")).toBe("Starting a program");
    expect(toolDoingWords("custom.lookup")).toBe("Using custom lookup");
  });

  it("names the current turn's latest tool call, and nothing from earlier turns", () => {
    const earlier: TranscriptMessage[] = [
      { id: "t0", role: "user", content: "First" },
      { id: "t1", role: "assistant", content: "", tool_calls: [{ id: "a", function: { name: "recall_memory", arguments: "{}" } }] },
    ];
    expect(currentStepWords(earlier)).toBe("Searching memory");
    const now: TranscriptMessage[] = [...earlier, { id: "t2", role: "user", content: "Next" }];
    expect(currentStepWords(now)).toBe("");
    now.push({
      id: "t3",
      role: "assistant",
      content: "",
      tool_calls: [{ id: "b", function: { name: "program_status", arguments: '{"ticket_key":"PROJ-12"}' } }],
    });
    expect(currentStepWords(now)).toBe("Checking a program · PROJ-12");
  });

  it("keeps a sent message until the server has it, then shows the server's copy once", () => {
    const local: TranscriptMessage[] = [
      { id: "transcript-0-user", role: "user", content: "Hi" },
      { id: "transcript-1-assistant", role: "assistant", content: "Hello" },
      { id: "local-1", role: "user", content: "Hi" },
    ];
    const before = [
      { id: "transcript-0-user", role: "user", content: "Hi" },
      { id: "transcript-1-assistant", role: "assistant", content: "Hello" },
    ];
    // An earlier "Hi" does not count as the new one.
    expect(mergeTranscript(before, local).map((m) => m.id)).toEqual([
      "transcript-0-user",
      "transcript-1-assistant",
      "local-1",
    ]);
    const after = [...before, { id: "transcript-2-user", role: "user", content: "Hi" }];
    expect(mergeTranscript(after, local).map((m) => m.id)).toEqual([
      "transcript-0-user",
      "transcript-1-assistant",
      "transcript-2-user",
    ]);
  });

  it("matches a message with attachments by what was typed", () => {
    const local: TranscriptMessage[] = [
      { id: "local-1", role: "user", content: "See this\n\nAttached: plan.pdf", sent_text: "See this" },
    ];
    const server = [{ id: "transcript-0-user", role: "user", content: "See this" }];
    expect(mergeTranscript(server, local)).toEqual(server);
  });
});

describe("conversation list wording", () => {
  it("names a conversation by its title or first message, never its id", () => {
    expect(conversationTitle({ first_message: "  What is blocked\n on PROJ-12? " })).toBe("What is blocked on PROJ-12?");
    expect(conversationTitle({ title: "Release plan", first_message: "hi" })).toBe("Release plan");
    expect(conversationTitle({})).toBe(UNTITLED_CONVERSATION);
    const long = conversationTitle({ first_message: "word ".repeat(60) });
    expect(long.length).toBeLessThanOrEqual(120);
    expect(long.endsWith("…")).toBe(true);
  });

  it("gives a relative time and names agents other than the default", () => {
    const now = Date.parse("2026-12-08T12:00:00Z");
    expect(conversationMeta({ session_id: "s", agent_id: "orchestrator", started_at: "2026-12-06T11:00:00Z" }, now)).toBe(
      "2 days ago",
    );
    expect(conversationMeta({ session_id: "s", agent_id: "builder-agent", started_at: "2026-12-08T11:00:00Z" }, now)).toBe(
      "1 hour ago · with builder agent",
    );
    expect(conversationMeta({ session_id: "s" }, now)).toBe("Time unknown");
    expect(agentName("orchestrator")).toBe("");
  });
});

describe("transcript entries", () => {
  const m = (id: string, row: Omit<TranscriptMessage, "id">): TranscriptMessage => ({ id, ...row });

  it("keeps user and assistant turns and unwraps stored summaries", () => {
    const entries = transcriptEntries([
      m("1", { role: "user", content: "Show blocked work" }),
      m("2", { role: "assistant", content: '{"summary": "Two tickets are blocked."}' }),
      m("3", { role: "system", content: "session metadata" }),
      m("4", { role: "assistant", content: "" }),
    ]);
    expect(entries).toEqual([
      { kind: "message", id: "1", role: "user", text: "Show blocked work", failed: false },
      { kind: "message", id: "2", role: "assistant", text: "Two tickets are blocked.", failed: false },
    ]);
    expect(assistantText('{"other": 1}')).toBe('{"other": 1}');
  });

  it("turns tool calls into compact activity with links, and never shows tool payloads", () => {
    const entries = transcriptEntries([
      m("1", { role: "user", content: "Start PROJ-12" }),
      m("2", {
        role: "assistant",
        content: "",
        tool_calls: [
          { id: "c1", type: "function", function: { name: "start_program", arguments: '{"ticket_key":"PROJ-12"}' } },
          { id: "c2", type: "function", function: { name: "search_sessions", arguments: { query: "checkout" } } },
        ],
      }),
      m("3", { role: "tool", tool_call_id: "c1", content: '{"program_id":"prog-1","pr_url":"https://github.com/org/web/pull/34"}' }),
      m("4", { role: "tool", tool_call_id: "c2", content: '{"error":"search is off"}' }),
      m("5", {
        role: "assistant",
        content: "",
        tool_calls: [{ id: "c3", function: { name: "custom_thing", arguments: "not json" } }],
      }),
      m("6", { role: "assistant", content: "Started it." }),
    ]);
    expect(entries).toHaveLength(3);
    const activity = entries[1];
    expect(activity.kind).toBe("activity");
    if (activity.kind !== "activity") return;
    expect(activity.items.map((item) => [item.label, item.detail, item.failed])).toEqual([
      ["Started a program", "PROJ-12", false],
      ["Searched past conversations", "“checkout”", true],
      ["Used custom thing", "", false],
    ]);
    expect(activity.items[0].links).toEqual([
      { label: "Open program", href: "#/programs/prog-1", external: false },
      { label: "PR #34 in org/web", href: "https://github.com/org/web/pull/34", external: true },
    ]);
    expect(JSON.stringify(entries)).not.toContain("search is off");
    expect(entries[2]).toMatchObject({ kind: "message", text: "Started it." });
  });

  it("marks failed local messages", () => {
    const [entry] = transcriptEntries([m("x", { role: "user", content: "retry me", failed: true })]);
    expect(entry).toMatchObject({ kind: "message", failed: true });
  });

  it("summarizes a run of activity", () => {
    const item = { key: "k", label: "Checked a program", detail: "", failed: false, links: [] };
    expect(activitySummary([item])).toBe("Checked a program");
    expect(activitySummary([item, item])).toBe("Checked a program and 1 more step");
    expect(activitySummary([item, item, item])).toBe("Checked a program and 2 more steps");
    expect(toolWords("")).toBe("Used a tool");
  });
});
