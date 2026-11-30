import { screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { jsonResponse, mockFetch, renderPage } from "../test/render";
import { SelfChecksCard } from "./SelfChecksCard";

afterEach(() => {
  vi.restoreAllMocks();
});

describe("SelfChecksCard", () => {
  it("lists each check with its status and last violation", async () => {
    mockFetch((url) => {
      expect(url).toBe("/admin/self-checks");
      return jsonResponse({
        checked_at: "2026-11-30T12:00:00+00:00",
        checks: [
          {
            id: "cron_once",
            title: "System cron jobs run once per period",
            status: "violation",
            summary: "1 system job(s) ran more often than scheduled.",
            last_violation: { at: "2026-11-30T12:00:00+00:00", summary: "1 system job(s) ran more often than scheduled." },
          },
          {
            id: "waiting_flag",
            title: "No moving step carries a waiting-for-a-person flag",
            status: "ok",
            summary: "No moving step carries a waiting-for-a-person flag.",
            last_violation: { at: "2026-11-29T08:00:00+00:00", summary: "2 moving step(s) still carry a waiting flag." },
          },
          { id: "workers_match", title: "Coding workers match coding jobs", status: "skipped", summary: "Workers could not be looked up." },
          { id: "no_way_forward", title: "Blocked steps have a way forward", status: "disabled", summary: "Turned off." },
        ],
      });
    });

    renderPage(<SelfChecksCard />);

    expect(await screen.findByText("System cron jobs run once per period")).toBeInTheDocument();
    expect(screen.getByText("Violation")).toBeInTheDocument();
    expect(screen.getByText("OK")).toBeInTheDocument();
    expect(screen.getByText("Skipped")).toBeInTheDocument();
    expect(screen.getByText("Off")).toBeInTheDocument();
    expect(screen.getByText(/Last violation .*2 moving step\(s\) still carry a waiting flag\./)).toBeInTheDocument();
    // A check failing now shows its summary, not a repeated "last violation" line.
    expect(screen.queryAllByText(/Last violation/)).toHaveLength(1);
  });

  it("says when results cannot be loaded", async () => {
    mockFetch(() => jsonResponse({ error: "forbidden" }, 403));

    renderPage(<SelfChecksCard />);

    expect(await screen.findByText(/Self-checks unavailable/)).toBeInTheDocument();
  });
});
