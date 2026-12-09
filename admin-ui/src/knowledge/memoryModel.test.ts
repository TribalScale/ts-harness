import { describe, expect, it } from "vitest";
import {
  actorLabel,
  actorWords,
  draftedFromWords,
  episodeWords,
  evidenceRows,
  kindLabel,
  scopeWords,
  sourceWords,
  statusBadge,
  useCountWords,
} from "./memoryModel";

describe("note wording", () => {
  it("shows statuses as badge labels", () => {
    expect(statusBadge("proposed")).toEqual({ label: "Suggested", variant: "orange" });
    expect(statusBadge("active").label).toBe("In use");
    expect(statusBadge("retired").label).toBe("Archived");
    expect(statusBadge("rejected").label).toBe("Dismissed");
    expect(statusBadge("needs_review")).toEqual({ label: "Needs review", variant: "neutral" });
  });

  it("names kind, scope and source in words", () => {
    expect(kindLabel("howto")).toBe("How to");
    expect(scopeWords({ scope: "org" })).toBe("Every project");
    expect(scopeWords({ scope: "project", project_key: "PROJ" })).toBe("Project PROJ");
    expect(sourceWords("drafted")).toBe("Drafted from recent tickets");
    expect(sourceWords("manual")).toBe("Written by a person");
    expect(sourceWords("imported_batch")).toBe("Imported batch");
    expect(sourceWords("")).toBe("Not recorded");
  });
});

describe("drafted from", () => {
  it("maps weekly-review patterns to plain words", () => {
    const view = draftedFromWords({
      type: "drafted_from",
      ref: "digest:arbiter:agent-off-track",
      excerpt: "5 tickets: the stuck-step arbiter classified a stopped step this way",
    });
    expect(view.headline).toBe("Drafted from the weekly review of stuck tickets");
    expect(view.detail).toBe("5 tickets showed “agent off track”");
    expect(view.link).toBeNull();
    const ci = draftedFromWords({ ref: "digest:ci:unit-tests", excerpt: "1 ticket: x" });
    expect(ci.headline).toBe("Drafted from the weekly review of failed CI checks");
    expect(ci.detail).toBe("1 ticket showed “unit tests”");
  });

  it("names a run-drafted note and links its pull request", () => {
    const view = draftedFromWords({
      ref: "14b3278b-92eb-4632-8782-842babd43546",
      url: "https://github.com/org/api/pull/7",
      excerpt: "failed_run: migrations missing",
    });
    expect(view.headline).toBe("Drafted from a ticket's coding run");
    expect(view.detail).toBe("From a coding run that failed: migrations missing");
    expect(view.link).toEqual({ label: "PR #7 in org/api", href: "https://github.com/org/api/pull/7", external: true });
    expect(episodeWords("plain text")).toBe("plain text");
  });
});

describe("evidence rows", () => {
  it("shows tickets with their pull requests, programs and comments instead of ids", () => {
    const rows = evidenceRows([
      { type: "drafted_from", ref: "digest:arbiter:agent-off-track", excerpt: "5 tickets" },
      { type: "workflow", ref: "14b3278b-92eb-4632-8782-842babd43546", excerpt: "PROJ-45" },
      { type: "pr", url: "https://github.com/org/web/pull/34" },
      { type: "workflow", ref: "f3b652c2-9b1d-4f0c-8f9d-b8f98ac0ab85", excerpt: "PROJ-52" },
      { type: "pr", url: "https://github.com/org/web/pull/35" },
      { type: "program", ref: "prog-9" },
      { type: "task", ref: "task-1", excerpt: "failed_run" },
      { type: "pr_comment", ref: "org/api#7", url: "local-ref", excerpt: "please migrate first" },
      { type: "pr", url: "https://github.com/org/api/pull/8" },
      { type: "custom_kind", ref: "aa0011bb-92eb-4632-8782-842babd43546" },
    ]);
    expect(rows.map((row) => [row.text, row.link?.label || "", row.note])).toEqual([
      ["Ticket PROJ-45", "PR #34 in org/web", ""],
      ["Ticket PROJ-52", "PR #35 in org/web", ""],
      ["Program", "Open program", ""],
      ["A step: a coding run that failed", "", ""],
      ["Review comment on PR #7 in org/api (local-ref)", "", "please migrate first"],
      ["", "PR #8 in org/api", ""],
      ["Custom kind aa0011bb", "", ""],
    ]);
    expect(rows[2].link?.href).toBe("#/programs/prog-9");
    const visible = rows.map((row) => `${row.text} ${row.link?.label || ""} ${row.note}`).join("\n");
    expect(visible).not.toContain("14b3278b");
  });

  it("falls back to a short form for a workflow without a ticket key", () => {
    const [row] = evidenceRows([{ type: "workflow", ref: "14b3278b-92eb-4632-8782-842babd43546" }]);
    expect(row.text).toBe("A ticket's work");
  });
});

describe("who suggested or approved a note", () => {
  it("says the harness for internal agent ids", () => {
    for (const id of ["harness-improver", "agent", "workflow-runner", "review", "coding-agent", "ci-bot", "renovate[bot]"]) {
      expect(actorWords(id)).toBe("the harness");
    }
    expect(actorLabel("harness-improver")).toBe("The harness");
  });

  it("keeps a person's name or email as written", () => {
    expect(actorWords("lead@example.com")).toBe("lead@example.com");
    expect(actorWords("Sam Lee")).toBe("Sam Lee");
    expect(actorWords("samlee")).toBe("samlee");
    expect(actorLabel("lead@example.com")).toBe("lead@example.com");
  });

  it("calls the anonymous console default an admin and skips empty values", () => {
    expect(actorWords("admin")).toBe("an admin");
    expect(actorLabel("admin")).toBe("An admin");
    expect(actorWords("")).toBe("");
    expect(actorWords(null)).toBe("");
  });

  it("counts runs in words", () => {
    expect(useCountWords(0)).toBe("No runs yet");
    expect(useCountWords(undefined)).toBe("No runs yet");
    expect(useCountWords(1)).toBe("1 run");
    expect(useCountWords(4)).toBe("4 runs");
  });

  it("names the agent source in words", () => {
    expect(sourceWords("agent")).toBe("Suggested by the harness");
  });
});
