import { useCallback, useEffect, useState } from "react";
import { apiFetch } from "../api/client";
import type { LiveItem, LiveResponse } from "../api/types";
import { LoadingState } from "../components/LoadingState";
import type { SemanticStatus } from "../components/StatusPill";
import { HistoryView } from "./HistoryView";
import { MetricsView } from "./MetricsView";
import { FileEventPage } from "./FileEventPage";
import { FileFeed } from "./FileFeed";
import { modelLabel } from "./liveFormat";
import { NowView } from "./NowView";
import "./live.css";

const POLL_MS = 10000;

export const WAITING_LABELS: Record<LiveItem["waiting_on"], string> = {
  you: "Waiting for you",
  paused: "Paused",
  agent: "Agent working",
  ci: "Waiting for CI",
  queue: "Queued for a coding slot",
  done: "Done",
};

export const WAITING_STATUS: Record<LiveItem["waiting_on"], SemanticStatus> = {
  you: "danger",
  paused: "warning",
  agent: "neutral",
  ci: "warning",
  queue: "muted",
  done: "success",
};

/** "claude-opus-5-5" reads as "Opus" (kept here for older imports). */
export { modelLabel };

export type LiveTab = "now" | "files" | "history" | "metrics";

const TAB_LABELS: Record<LiveTab, string> = { now: "Now", files: "Files", history: "History", metrics: "Metrics" };

const TAB_INTROS: Record<LiveTab, string> = {
  now: "What's being built right now, refreshed every 10 seconds.",
  files: "Files the running tickets create, edit, rename or delete, as it happens. Open one for its change.",
  history: "Finished tickets and work orders: merged, accepted, stopped, cancelled or failed.",
  metrics: "Delivery quality over a period: first-try pass rate, revisions, time to merge, review catch rate and cost.",
};

export function LivePage({
  tab = "now",
  onTab,
  fileEventId,
}: {
  tab?: LiveTab;
  onTab?: (tab: LiveTab) => void;
  /** A file change to show (#/live/files/<id>). */
  fileEventId?: string;
}) {
  const [data, setData] = useState<LiveResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setData(await apiFetch<LiveResponse>("/admin/live"));
      setError(null);
    } catch (e: any) {
      setError(String(e?.message || e));
    }
  }, []);

  useEffect(() => {
    if (tab !== "now") return undefined;
    void load();
    const timer = window.setInterval(() => void load(), POLL_MS);
    return () => window.clearInterval(timer);
  }, [load, tab]);

  return (
    <div className="page live-page">
      <header className="page-header">
        <h2>Live</h2>
        <p className="muted">{TAB_INTROS[tab]}</p>
      </header>
      <div className="live-tabs" role="tablist" aria-label="Live views">
        {(["now", "files", "history", "metrics"] as const).map((key) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={tab === key}
            className={tab === key ? "live-tab live-tab-active" : "live-tab"}
            onClick={() => onTab?.(key)}
          >
            {TAB_LABELS[key]}
          </button>
        ))}
      </div>
      {tab === "files" && (fileEventId ? <FileEventPage eventId={fileEventId} /> : <FileFeed all title="File changes in running tickets" />)}
      {tab === "history" && <HistoryView />}
      {tab === "metrics" && <MetricsView />}
      {tab === "now" && error && <div className="error-banner" role="alert">{error}</div>}
      {tab === "now" && data?.paused && (
        <div className="pause-banner" role="status">
          <strong>All coding is paused.</strong> {data.paused.by ? `Paused by ${data.paused.by}` : ""}
          {data.paused.at ? ` at ${new Date(data.paused.at).toLocaleString()}` : ""}
          {data.paused.reason ? ` · ${data.paused.reason}` : ""}. Running steps finish; queued coding jobs wait.
          An admin resumes it on the <a href="#/system">System page</a>.
        </div>
      )}
      {tab === "now" && !data && !error && <LoadingState label="Loading live work" size="page" />}
      {tab === "now" && data && <NowView data={data} onChanged={() => void load()} />}
    </div>
  );
}
