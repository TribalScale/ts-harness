import { describe, expect, it } from "vitest";
import type { FileEvent } from "../api/types";
import {
  CHECK_WORDS,
  FILE_CHANGE_WORDS,
  FIX_WORDS,
  INTERVENTION_WORDS,
  OUTCOME_WORDS,
  PROPOSAL_WORDS,
  attempts,
  groupByTicket,
  interventionWord,
  isRunLive,
  money,
  outcomeWords,
  relativeTime,
  statusWords,
  steppedInWords,
  weekLabel,
  weeklyTrend,
} from "./liveTabsFormat";

const NOW = Date.parse("2026-01-10T12:00:00Z");
const ago = (seconds: number) => new Date(NOW - seconds * 1000).toISOString();

describe("relativeTime", () => {
  it.each([
    [10, "just now"],
    [50, "1 min ago"],
    [3 * 60, "3 min ago"],
    [59 * 60, "59 min ago"],
    [2 * 3600, "2 h ago"],
    [26 * 3600, "yesterday"],
    [4 * 86400, "4 days ago"],
  ])("%i seconds ago reads %s", (seconds, text) => {
    expect(relativeTime(ago(seconds), NOW)).toBe(text);
  });

  it("shows a date after a month, and nothing for a missing or bad time", () => {
    expect(relativeTime(ago(40 * 86400), NOW)).toMatch(/Dec|1/);
    expect(relativeTime(null, NOW)).toBe("");
    expect(relativeTime("not a date", NOW)).toBe("");
    expect(relativeTime(new Date(NOW + 60000).toISOString(), NOW)).toBe("just now");
  });
});

const event = (id: number, extra: Partial<FileEvent> = {}): FileEvent => ({
  id, job_id: "job-1", at: ago(id * 60), kind: "edited", path: `src/f${id}.ts`, file_count: 1, additions: 1, deletions: 0,
  step: "coding", actor: "agent", truncated: false, binary: false, masked: false, work_order_id: "PROJ-1", program_id: "p1",
  workflow_id: "wf-1", job_status: "succeeded", ...extra,
});

describe("groupByTicket", () => {
  it("groups newest first by ticket, with the title and whether a run is still going", () => {
    const events = [
      event(1, { work_order_id: "PROJ-2", workflow_id: "wf-2", job_status: "running", ticket_title: "Loans" }),
      event(2),
      event(3, { work_order_id: "PROJ-2", workflow_id: "wf-2", ticket_title: "Loans" }),
      event(4, { ticket_title: "Reading list" }),
    ];
    const groups = groupByTicket(events);
    expect(groups.map((g) => [g.ticketKey, g.title, g.live, g.events.map((e) => e.id)])).toEqual([
      ["PROJ-2", "Loans", true, [1, 3]],
      ["PROJ-1", "Reading list", false, [2, 4]],
    ]);
    expect(groups[0].latestAt).toBe(events[0].at);
  });

  it("falls back to the job when a change has no ticket, and to no title when unknown", () => {
    const groups = groupByTicket([event(1, { work_order_id: null, workflow_id: null, job_id: "job-9" })]);
    expect(groups).toHaveLength(1);
    expect(groups[0]).toMatchObject({ id: "job-9", ticketKey: "", title: "" });
  });

  it("treats queued, starting and running jobs as live", () => {
    expect(["queued", "starting", "running"].every(isRunLive)).toBe(true);
    expect(["succeeded", "failed", "lost", "", null, undefined].some(isRunLive)).toBe(false);
  });
});

describe("plain words", () => {
  it("names every file change and outcome in plain words", () => {
    expect(FILE_CHANGE_WORDS).toMatchObject({ created: "Added", edited: "Edited", deleted: "Deleted" });
    for (const outcome of ["merged", "accepted", "stopped", "cancelled", "failed"]) {
      expect(outcomeWords(outcome)).toBe(OUTCOME_WORDS[outcome]);
      expect(outcomeWords(outcome)).toMatch(/^[A-Z][a-z]+$/);
    }
    expect(outcomeWords(undefined)).toBe("Finished");
    expect(outcomeWords("timed_out")).toBe("Timed out");
  });

  it("never shows a raw status for proposals, checks or self-fixes", () => {
    expect(statusWords(PROPOSAL_WORDS, "rejected")).toBe("Not adopted");
    expect(statusWords(PROPOSAL_WORDS, "awaiting_approval")).toBe("Waiting for approval");
    expect(statusWords(CHECK_WORDS, "not_needed")).toBe("Not needed");
    expect(statusWords(CHECK_WORDS, "failed")).toBe("Did not pass");
    expect(statusWords(FIX_WORDS, "pr_open")).toBe("Draft fix ready");
    expect(statusWords(CHECK_WORDS, "some_new_state")).toBe("Some new state");
    expect(statusWords(CHECK_WORDS, "")).toBe("–");
    for (const words of [...Object.values(PROPOSAL_WORDS), ...Object.values(CHECK_WORDS), ...Object.values(FIX_WORDS)]) {
      expect(words).not.toMatch(/_/);
    }
  });

  it("formats attempts and money", () => {
    expect(attempts(1)).toBe("1 attempt");
    expect(attempts(3)).toBe("3 attempts");
    expect(attempts(0)).toBe("1 attempt");
    expect(money(4.2)).toBe("$4.20");
    expect(money(null)).toBe("–");
  });
});

describe("weeklyTrend", () => {
  const weeks = [
    { week: "2026-01-05", tickets: 3, first_try_rate: 0.4, autonomy_rate: null, revisions_mean: 2 },
    { week: "2026-01-12", tickets: 2, first_try_rate: 0.5, autonomy_rate: 0.5, revisions_mean: 2.5 },
  ];

  it("reads rates in points and says whether it moved the good way", () => {
    expect(weeklyTrend(weeks, "first_try_rate")).toEqual({ direction: "up", better: true, text: "Up 10 points on the week before" });
    expect(weeklyTrend(weeks, "revisions_mean", false)).toEqual({ direction: "up", better: false, text: "Up 0.5 on the week before" });
  });

  it("is null without two weeks of data, and flat when nothing changed", () => {
    expect(weeklyTrend(weeks, "autonomy_rate")).toBeNull();
    expect(weeklyTrend([], "first_try_rate")).toBeNull();
    expect(weeklyTrend([weeks[0], { ...weeks[1], first_try_rate: 0.4 }], "first_try_rate")).toMatchObject({ direction: "flat", better: null });
  });
});

describe("metrics wording", () => {
  it("has words for every intervention kind the backend reports", () => {
    // ts_harness.improvement.guard.INTERVENTION_KINDS
    const kinds = [
      "decision_retry", "decision_revise", "decision_accept", "decision_stop", "jira_reply",
      "revise_grant", "pr_changes_requested", "pr_closed", "human_change_requests",
      "accepted_by_person", "stopped_by_person",
    ];
    for (const kind of kinds) {
      expect(INTERVENTION_WORDS[kind]).toBeTruthy();
      expect(interventionWord(kind)).not.toMatch(/_/);
    }
    expect(interventionWord("decision_stop")).toBe("Stopped it");
    expect(interventionWord("accepted_by_person")).toBe("Accepted as it was");
    expect(interventionWord("something_new")).toBe("Stepped in");
  });

  it("says how a person stepped in once per wording, No for an untouched merge", () => {
    expect(steppedInWords(["decision_stop", "stopped_by_person"], "stopped")).toBe("Stopped it");
    expect(steppedInWords(["revise_grant", "pr_closed"], "stopped")).toBe("Allowed another revision, Closed the PR");
    expect(steppedInWords([], "merged")).toBe("No");
    expect(steppedInWords(undefined, "running")).toBe("–");
  });

  it("names a week by its first day", () => {
    const now = Date.parse("2026-12-08T12:00:00Z");
    expect(weekLabel("2026-11-23", now)).toBe("Week of Nov 23");
    expect(weekLabel("2025-12-29", now)).toBe("Week of Dec 29, 2025");
    expect(weekLabel("2026-01-05", now)).toBe("Week of Jan 5");
    expect(weekLabel("soon", now)).toBe("soon");
    expect(weekLabel("", now)).toBe("–");
  });
});
