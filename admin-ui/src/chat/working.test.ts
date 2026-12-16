import { expect, it } from "vitest";
import { WORKING_ACTIVITY, isWorkingActivity, thinkingLabel, thinkingWords } from "./working";

it("treats every working status as in progress", () => {
  for (const status of WORKING_ACTIVITY) {
    expect(isWorkingActivity(status)).toBe(true);
  }
});

it("leaves waiting and finished programs quiet", () => {
  for (const status of ["blocked", "failed", "succeeded", "cancelled", ""]) {
    expect(isWorkingActivity(status)).toBe(false);
  }
});

it("says Thinking by default, the current step while sending, the program status otherwise", () => {
  expect(thinkingWords({ sending: true, step: "", activity: "" })).toBe("Thinking");
  expect(thinkingWords({ sending: true, step: "Searching memory", activity: "running" })).toBe("Searching memory");
  expect(thinkingWords({ sending: false, step: "", activity: "pending" })).toBe("Starting a program");
  expect(thinkingWords({ sending: false, step: "", activity: "Running" })).toBe("Working on the program");
  expect(thinkingWords({ sending: false, step: "", activity: "revising" })).toBe("Revising the program");
});

it("adds the seconds only after 15 of them", () => {
  expect(thinkingLabel("Thinking", 14)).toBe("Thinking…");
  expect(thinkingLabel("Thinking", 15)).toBe("Thinking… 15 s");
  expect(thinkingLabel("Searching memory", 20.7)).toBe("Searching memory… 20 s");
});
