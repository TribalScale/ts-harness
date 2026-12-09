import { describe, expect, it } from "vitest";
import { fullTime, relativeTime } from "./relativeTime";
import { isTicketKey, linkName, linkifyText, pullRequestName, shortId, shortUrl, ticketFromUrl } from "./links";

describe("relativeTime", () => {
  const now = new Date(2026, 11, 8, 12, 0, 0).getTime();
  const ago = (ms: number) => new Date(now - ms).toISOString();
  const minute = 60_000;
  const hour = 60 * minute;
  const day = 24 * hour;

  it("reads recent times in words", () => {
    expect(relativeTime(ago(20_000), now)).toBe("just now");
    expect(relativeTime(ago(minute), now)).toBe("1 minute ago");
    expect(relativeTime(ago(5 * minute), now)).toBe("5 minutes ago");
    expect(relativeTime(ago(hour), now)).toBe("1 hour ago");
    expect(relativeTime(ago(3 * hour), now)).toBe("3 hours ago");
    expect(relativeTime(ago(day + hour), now)).toBe("yesterday");
    expect(relativeTime(ago(2 * day), now)).toBe("2 days ago");
    expect(relativeTime(ago(6 * day), now)).toBe("6 days ago");
  });

  it("falls back to a date after a week", () => {
    expect(relativeTime(new Date(2026, 10, 29, 9, 0).toISOString(), now)).toBe("Nov 29");
    expect(relativeTime(new Date(2025, 10, 29, 9, 0).toISOString(), now)).toBe("Nov 29, 2025");
  });

  it("says nothing for a missing or unreadable time", () => {
    expect(relativeTime(undefined, now)).toBe("");
    expect(relativeTime("", now)).toBe("");
    expect(relativeTime("not a date", now)).toBe("");
    expect(fullTime("not a date")).toBe("");
    expect(fullTime("2026-12-08T10:00:00Z")).not.toBe("");
  });

  it("treats a time slightly in the future as just now", () => {
    expect(relativeTime(new Date(now + 5_000).toISOString(), now)).toBe("just now");
  });
});

describe("link names", () => {
  it("names pull requests, tickets and other links", () => {
    expect(pullRequestName("https://github.com/org/web/pull/34")).toBe("PR #34 in org/web");
    expect(pullRequestName("https://github.com/org/api/pull/7/files")).toBe("PR #7 in org/api");
    expect(pullRequestName("https://example.com/docs")).toBe("");
    expect(ticketFromUrl("https://example.atlassian.net/browse/PROJ-12")).toBe("PROJ-12");
    expect(linkName("https://example.atlassian.net/browse/PROJ-12")).toBe("PROJ-12");
    expect(linkName("https://github.com/org/web/actions/runs/123")).toBe("github.com/org/web/actions/runs/123");
    expect(shortUrl("https://example.com/a/very/long/path/that/keeps/going/and/going/forever", 30)).toHaveLength(30);
    expect(isTicketKey("PROJ-12")).toBe(true);
    expect(isTicketKey("proj-12")).toBe(false);
    expect(shortId("14b3278b-92eb-4632-8782-842babd43546")).toBe("14b3278b");
    expect(shortId("wf-42")).toBe("wf-42");
  });

  it("splits text into plain runs and links, leaving trailing punctuation out", () => {
    expect(linkifyText("See https://github.com/org/web/pull/34. Then PROJ-12.")).toEqual([
      { text: "See " },
      { text: "https://github.com/org/web/pull/34", href: "https://github.com/org/web/pull/34" },
      { text: ". Then PROJ-12." },
    ]);
    expect(linkifyText("no links here")).toEqual([{ text: "no links here" }]);
  });
});
