import { describe, expect, it } from "vitest";
import {
  canCancelProgram,
  definitionName,
  isProgramClosed,
  ownerLabel,
  phaseStateLabel,
  programStatusLabel,
  programStatusTone,
  programTickets,
  programTitle,
  relativeTime,
  stepLabel,
  stepStatusLabel,
  waitingLabel,
} from "./programFormat";

const NOW = Date.parse("2026-12-08T12:00:00Z");

describe("programStatusLabel", () => {
  it("uses full plain words, never truncated codes", () => {
    expect(programStatusLabel({ status: "succeeded" })).toBe("Done");
    expect(programStatusLabel({ status: "running" })).toBe("Running");
    expect(programStatusLabel({ status: "cancelled" })).toBe("Cancelled");
    expect(programStatusLabel({ status: "canceled" })).toBe("Cancelled");
    expect(programStatusLabel({ status: "blocked" })).toBe("Blocked");
    expect(programStatusLabel({ status: "some_new_state" })).toBe("Some new state");
    expect(programStatusLabel({})).toBe("Unknown");
  });

  it("says where a program that may continue stopped", () => {
    expect(programStatusLabel({ status: "succeeded", artifacts: { ended_at_phase: "prd" } })).toBe("Done at PRD");
  });

  it("maps statuses to tones", () => {
    expect(programStatusTone("succeeded")).toBe("success");
    expect(programStatusTone("failed")).toBe("danger");
    expect(programStatusTone("waiting")).toBe("warning");
    expect(programStatusTone("cancelled")).toBe("muted");
    expect(programStatusTone("running")).toBe("neutral");
  });
});

describe("canCancelProgram", () => {
  it("shows Cancel only while the program can still stop", () => {
    expect(canCancelProgram("running", true)).toBe(true);
    expect(canCancelProgram("waiting", true)).toBe(true);
    expect(canCancelProgram("blocked", true)).toBe(true);
    expect(canCancelProgram("succeeded", true)).toBe(false);
    expect(canCancelProgram("failed", true)).toBe(false);
    expect(canCancelProgram("cancelled", true)).toBe(false);
    expect(canCancelProgram("CANCELED", true)).toBe(false);
    expect(canCancelProgram("", true)).toBe(false);
  });

  it("needs manage access", () => {
    expect(canCancelProgram("running", false)).toBe(false);
  });

  it("treats finished statuses as closed", () => {
    expect(isProgramClosed("succeeded")).toBe(true);
    expect(isProgramClosed("running")).toBe(false);
    expect(isProgramClosed(undefined)).toBe(false);
  });
});

describe("ownerLabel", () => {
  it("never shows the agent id", () => {
    expect(ownerLabel("orchestrator")).toBe("Started from chat");
    expect(ownerLabel("")).toBe("Started from chat");
    expect(ownerLabel(undefined)).toBe("Started from chat");
  });

  it("turns an email or handle into a name", () => {
    expect(ownerLabel("jane.doe@example.com")).toBe("Jane Doe");
    expect(ownerLabel("sam_lee")).toBe("Sam Lee");
  });

  it("names schedules and hides bare ids", () => {
    expect(ownerLabel("cron")).toBe("Started on a schedule");
    expect(ownerLabel("7852f940-1234-5678")).toBe("A teammate");
  });
});

describe("relativeTime", () => {
  it("reads like a person would say it", () => {
    expect(relativeTime("2026-12-08T11:59:40Z", NOW)).toBe("just now");
    expect(relativeTime("2026-12-08T11:55:00Z", NOW)).toBe("5 min ago");
    expect(relativeTime("2026-12-08T09:00:00Z", NOW)).toBe("3 h ago");
    expect(relativeTime("2026-12-07T10:00:00Z", NOW)).toBe("yesterday");
    expect(relativeTime("2026-12-04T12:00:00Z", NOW)).toBe("4 days ago");
    expect(relativeTime("2026-11-24T12:00:00Z", NOW)).toBe("2 weeks ago");
    expect(relativeTime("2026-09-01T12:00:00Z", NOW)).toMatch(/2026/);
  });

  it("handles missing, invalid, future and unix-second values", () => {
    expect(relativeTime(undefined, NOW)).toBe("");
    expect(relativeTime("not a date", NOW)).toBe("");
    expect(relativeTime("2026-12-08T13:00:00Z", NOW)).toBe("just now");
    expect(relativeTime(NOW / 1000 - 600, NOW)).toBe("10 min ago");
  });
});

describe("stepLabel", () => {
  it("maps internal step names to plain words", () => {
    expect(stepLabel("deliver_work_order", "OpenCode")).toBe("Write the code");
    expect(stepLabel("code_review", "code review")).toBe("Review");
    expect(stepLabel("review_precheck")).toBe("Check against the work order");
    expect(stepLabel("qa_gate", "QA")).toBe("Test it (QA)");
    expect(stepLabel("await_human_merge")).toBe("Merge");
  });

  it("replaces tool names and falls back to the step's own label or id", () => {
    expect(stepLabel("custom_step", "OpenCode")).toBe("Write the code");
    expect(stepLabel("custom_step", "draft the plan")).toBe("Draft the plan");
    expect(stepLabel("custom_step")).toBe("Custom step");
    expect(stepLabel("")).toBe("Step");
  });

  it("says step and phase states in plain words", () => {
    expect(stepStatusLabel({ status: "succeeded" })).toBe("Done");
    expect(stepStatusLabel({ status: "blocked", approval_pending: true })).toBe("Waiting for approval");
    expect(phaseStateLabel("not_started")).toBe("Not started");
    expect(phaseStateLabel("running")).toBe("In progress");
    expect(phaseStateLabel(undefined)).toBe("Not started");
  });
});

describe("program names and tickets", () => {
  it("finds ticket keys in artifacts and the title, once each", () => {
    expect(
      programTickets({ summary: "implement PROJ-12 and PROJ-13", artifacts: { jira_issue_keys: ["PROJ-12", "PROJ-14"] } }),
    ).toEqual(["PROJ-12", "PROJ-14", "PROJ-13"]);
    expect(programTickets({ summary: "Build the reading list" })).toEqual([]);
  });

  it("names a program and its definition for people", () => {
    expect(programTitle({ summary: "implement PROJ-12" })).toBe("implement PROJ-12");
    expect(programTitle({})).toBe("Untitled program");
    expect(definitionName("jira_to_pr")).toBe("Jira to PR");
    expect(definitionName("software_delivery")).toBe("Software delivery");
  });

  it("says what a program waits on", () => {
    expect(waitingLabel("approval", 7200)).toBe("Waiting for approval for 2 h");
    expect(waitingLabel("workflow_gate")).toBe("Waiting on workflow gate");
    expect(waitingLabel(undefined)).toBe("");
  });
});
