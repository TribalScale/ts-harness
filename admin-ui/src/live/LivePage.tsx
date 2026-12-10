import { useCallback, useEffect, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { Banner } from "@astryxdesign/core/Banner";
import { Heading } from "@astryxdesign/core/Heading";
import { Link } from "@astryxdesign/core/Link";
import { Tab, TabList } from "@astryxdesign/core/TabList";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { apiFetch } from "../api/client";
import type { LiveItem, LiveResponse } from "../api/types";
import { ErrorBanner } from "../components/ErrorBanner";
import { LoadingState } from "../components/LoadingState";
import type { SemanticStatus } from "../components/StatusPill";
import { HistoryView } from "./HistoryView";
import { MetricsView } from "./MetricsView";
import { FileEventPage } from "./FileEventPage";
import { FileFeed } from "./FileFeed";
import { modelLabel } from "./liveFormat";
import { NowView } from "./NowView";

const POLL_MS = 10000;

const styles = stylex.create({
  // Room between the page and the sidebar (the console's main area has no padding of its own).
  page: {
    boxSizing: "border-box",
    minWidth: 0,
    paddingBlock: { default: spacingVars["--spacing-6"], "@media (max-width: 640px)": spacingVars["--spacing-4"] },
    paddingInline: { default: spacingVars["--spacing-7"], "@media (max-width: 640px)": spacingVars["--spacing-4"] },
  },
});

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
  files: "Files the running tickets add, edit, rename or delete, as it happens, grouped by ticket. Open one to see the change.",
  history: "Finished tickets and work orders: merged, accepted, stopped, cancelled or failed.",
  metrics: "How delivery is going over a period: tickets merged without help, passed first time, time to merge and cost.",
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
    <VStack gap={2} xstyle={styles.page}>
      <VStack as="header" gap={0.5}>
        <Heading level={2}>Live</Heading>
        <Text type="supporting">{TAB_INTROS[tab]}</Text>
      </VStack>
      <TabList role="tablist" aria-label="Live views" value={tab} onChange={(key) => onTab?.(key as LiveTab)} hasDivider>
        {(["now", "files", "history", "metrics"] as const).map((key) => (
          <Tab key={key} value={key} label={TAB_LABELS[key]} panelId={`live-panel-${key}`} />
        ))}
      </TabList>
      {tab !== "now" && (
        <VStack id={`live-panel-${tab}`} role="tabpanel" aria-label={TAB_LABELS[tab]} gap={4} paddingBlockStart={3}>
          {tab === "files" &&
            (fileEventId ? <FileEventPage eventId={fileEventId} /> : <FileFeed all title="File changes in running tickets" />)}
          {tab === "history" && <HistoryView />}
          {tab === "metrics" && <MetricsView />}
        </VStack>
      )}
      {tab === "now" && (
        <VStack id="live-panel-now" role="tabpanel" aria-label={TAB_LABELS.now} gap={4} paddingBlockStart={3}>
          {error && <ErrorBanner message={error} />}
          {data?.paused && (
            <Banner
              status="warning"
              role="status"
              collapsible={false}
              title="All coding is paused."
              description={
                <>
                  {data.paused.by ? `Paused by ${data.paused.by}` : ""}
                  {data.paused.at ? ` at ${new Date(data.paused.at).toLocaleString()}` : ""}
                  {data.paused.reason ? ` · ${data.paused.reason}` : ""}. Running steps finish; queued coding jobs wait. An
                  admin resumes it on the{" "}
                  <Link href="#/system" type="inherit">
                    System page
                  </Link>
                  .
                </>
              }
            />
          )}
          {!data && !error && <LoadingState label="Loading live work" size="page" />}
          {data && <NowView data={data} onChanged={() => void load()} />}
        </VStack>
      )}
    </VStack>
  );
}
