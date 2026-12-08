import { describe, expect, it } from "vitest";
import { stripAnsi } from "./ansi";
import { formatDuration, secondsSince, waitedText } from "./duration";

describe("formatDuration", () => {
  it("reads seconds, minutes, hours and days", () => {
    expect(formatDuration(40)).toBe("40 s");
    expect(formatDuration(350)).toBe("5 m 50 s");
    expect(formatDuration(2 * 3600 + 10 * 60)).toBe("2 h 10 m");
    expect(formatDuration(3 * 86400 + 4 * 3600)).toBe("3 d 04 h");
    expect(formatDuration(null)).toBe("0 s");
    expect(formatDuration(-5)).toBe("0 s");
  });

  it("measures how long something has waited", () => {
    const now = Date.parse("2026-12-08T12:00:00Z");
    expect(secondsSince("2026-12-08T11:59:20Z", now)).toBe(40);
    expect(waitedText("2026-12-08T09:50:00Z", now)).toBe("Waiting 2 h 10 m");
    expect(waitedText("", now)).toBe("");
    expect(waitedText("not a date", now)).toBe("");
  });
});

describe("stripAnsi", () => {
  it("removes escape codes and the bare leftovers", () => {
    expect(stripAnsi("\u001b[31mfailed\u001b[0m")).toBe("failed");
    expect(stripAnsi("tests passed[0m")).toBe("tests passed");
    expect(stripAnsi("[1;32mok[0m done")).toBe("ok done");
    expect(stripAnsi("see items[0] and [note]")).toBe("see items[0] and [note]");
    expect(stripAnsi(undefined)).toBe("");
  });
});
