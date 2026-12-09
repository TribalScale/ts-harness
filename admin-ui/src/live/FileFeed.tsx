import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { colorVars } from "@astryxdesign/core/theme/tokens.stylex";
import { Badge } from "@astryxdesign/core/Badge";
import { Card } from "@astryxdesign/core/Card";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Link } from "@astryxdesign/core/Link";
import { List, ListItem } from "@astryxdesign/core/List";
import { StatusDot } from "@astryxdesign/core/StatusDot";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { apiFetch } from "../api/client";
import type { FileEvent, FileEventList } from "../api/types";
import { EmptyPanel } from "../components/EmptyPanel";
import { ErrorBanner } from "../components/ErrorBanner";
import { SkeletonRows } from "../components/LoadingState";
import {
  FILE_CHANGE_BADGE,
  FILE_CHANGE_WORDS,
  groupByTicket,
  isRunLive,
  relativeTime,
  type TicketFiles,
} from "./liveTabsFormat";

/** How often the feed asks for new file changes. */
export const FILE_FEED_POLL_MS = 5000;
const MAX_SHOWN = 200;

/** The change type in plain words (kept for older imports; the feed uses FILE_CHANGE_WORDS). */
export const KIND_LABELS: Record<FileEvent["kind"], string> = FILE_CHANGE_WORDS;

export function eventTime(at: string | null | undefined): string {
  if (!at) return "";
  const date = new Date(at);
  return Number.isNaN(date.getTime()) ? "" : date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

/** "src/a.ts", "edited 68 files in docs", "a.ts → b.ts". */
export function eventSummary(event: FileEvent): string {
  if (event.kind === "bulk") {
    const what = (event.bulk_kind && FILE_CHANGE_WORDS[event.bulk_kind as FileEvent["kind"]]?.toLowerCase()) || "changed";
    return `${what} ${event.file_count} files in ${event.path}`;
  }
  if (event.kind === "renamed" && event.from_path) return `${event.from_path} → ${event.path}`;
  return event.path;
}

/**
 * A path that breaks after its slashes (and around the rename arrow) before it breaks inside a
 * name, so a long path on a phone wraps at a folder rather than leaving one letter on a new line.
 */
export function BreakablePath({ text }: { text: string }) {
  const parts = text.split(/(\/| → )/);
  return (
    <>
      {parts.map((part, index) =>
        part === "/" || part === " → " ? (
          <Fragment key={index}>
            {part}
            <wbr />
          </Fragment>
        ) : (
          <Fragment key={index}>{part}</Fragment>
        ),
      )}
    </>
  );
}

const styles = stylex.create({
  added: { color: colorVars["--color-text-success"] },
  removed: { color: colorVars["--color-text-error"] },
  // A long path breaks anywhere instead of pushing past the row on a phone.
  path: { overflowWrap: "break-word", wordBreak: "normal", minWidth: 0 },
});

/** "+34 −8" in green and red, or nothing when no lines changed. */
export function LineCounts({ additions, deletions }: { additions: number; deletions: number }) {
  if (!(additions > 0 || deletions > 0)) return null;
  return (
    <Text type="supporting" hasTabularNumbers>
      <Text type="inherit" xstyle={styles.added}>
        +{additions}
      </Text>{" "}
      <Text type="inherit" xstyle={styles.removed}>
        −{deletions}
      </Text>
    </Text>
  );
}

/** One file change: its type, the file (opens the change), line counts, step, live dot and when. */
function FileRow({ event, now }: { event: FileEvent; now: number }) {
  const live = isRunLive(event.job_status);
  const details = [event.step, event.actor === "harness" ? "by the harness" : ""].filter(Boolean);
  return (
    <ListItem
      itemKey={event.id}
      align="first-line"
      startContent={<Badge variant={FILE_CHANGE_BADGE[event.kind]} label={FILE_CHANGE_WORDS[event.kind]} />}
      label={
        <Text type="code" xstyle={styles.path}>
          <Link href={`#/live/files/${event.id}`} type="inherit">
            <BreakablePath text={eventSummary(event)} />
          </Link>
        </Text>
      }
      description={
        <HStack gap={2} wrap="wrap" align="center">
          {live && <StatusDot variant="success" isPulsing label="Run still going" tooltip="The run is still going" />}
          <Text type="supporting" textWrap="nowrap" hasTabularNumbers>
            {relativeTime(event.at, now)}
          </Text>
          <LineCounts additions={event.additions} deletions={event.deletions} />
          {details.map((detail) => (
            <Text key={detail} type="supporting">
              {detail}
            </Text>
          ))}
        </HStack>
      }
    />
  );
}

function TicketGroup({ group, now }: { group: TicketFiles; now: number }) {
  const name = group.ticketKey || "Ticket";
  const label = group.title ? `${name} ${group.title}` : name;
  return (
    <Card padding={4} aria-label={`${label} file changes`} data-testid="file-ticket-group">
      <VStack gap={2}>
        <HStack gap={2} wrap="wrap" align="center" hAlign="between">
          <VStack gap={0.5}>
            <Text type="supporting" weight="semibold">
              {name}
            </Text>
            <Heading level={3}>{group.title || "Untitled ticket"}</Heading>
          </VStack>
          <HStack gap={3} align="center" wrap="wrap">
            {group.live ? (
              <HStack gap={1.5} align="center">
                <StatusDot variant="success" isPulsing label="Still running" />
                <Text type="supporting">Still running</Text>
              </HStack>
            ) : (
              <Text type="supporting">Run finished</Text>
            )}
            <Text type="supporting">
              {group.events.length} {group.events.length === 1 ? "change" : "changes"}
            </Text>
            {group.programId && (
              <Link href={`#/programs/${group.programId}`} type="supporting">
                Program
              </Link>
            )}
          </HStack>
        </HStack>
        <List hasDividers density="compact" edge="flush" aria-label={`${name} files`}>
          {group.events.map((event) => (
            <FileRow key={event.id} event={event} now={now} />
          ))}
        </List>
      </VStack>
    </Card>
  );
}

/**
 * File changes as they happen: one run's (``jobId``), or every running ticket's (``all``, the
 * Files tab, grouped by ticket). New changes appear at the top; each opens its detail page.
 */
export function FileFeed({ jobId, all = false, title = "Files" }: { jobId?: string; all?: boolean; title?: string }) {
  const [events, setEvents] = useState<FileEvent[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  const after = useRef(0);
  const url = all ? "/admin/live/files?active=1" : jobId ? `/admin/coding-jobs/${encodeURIComponent(jobId)}/files` : "";

  const load = useCallback(async () => {
    if (!url) return;
    try {
      const sep = url.includes("?") ? "&" : "?";
      const out = await apiFetch<FileEventList>(`${url}${sep}after=${after.current}`);
      const fresh = out.events || [];
      after.current = Math.max(after.current, out.next_after || 0);
      if (fresh.length) {
        // A run's events come oldest first, the global feed newest first: show newest first.
        const ordered = [...fresh].sort((a, b) => b.id - a.id);
        setEvents((current) => [...ordered, ...current.filter((e) => !ordered.some((n) => n.id === e.id))].slice(0, MAX_SHOWN));
      }
      setError(null);
    } catch (e: any) {
      setError(String(e.message || e));
    } finally {
      setLoaded(true);
      setNow(Date.now());
    }
  }, [url]);

  useEffect(() => {
    after.current = 0;
    setEvents([]);
    setLoaded(false);
    load();
    const timer = window.setInterval(load, FILE_FEED_POLL_MS);
    return () => window.clearInterval(timer);
  }, [load]);

  const groups = useMemo(() => (all ? groupByTicket(events) : []), [all, events]);

  if (!url) return null;
  return (
    <VStack as="section" gap={3} aria-label={title}>
      {all ? (
        events.length > 0 && (
          <Text type="supporting">
            {events.length} {events.length === 1 ? "change" : "changes"} across {groups.length}{" "}
            {groups.length === 1 ? "ticket" : "tickets"}. Open a file to see what changed.
          </Text>
        )
      ) : (
        <Heading level={4}>{title}</Heading>
      )}
      {error && <ErrorBanner message={error} />}
      {!loaded && !events.length && <SkeletonRows label="Loading file changes" rows={3} rowHeight={36} />}
      {loaded && !error && !events.length &&
        (all ? (
          <EmptyPanel
            title="No file changes right now"
            description="While a ticket is being built, every file it adds, edits or deletes shows up here within a few seconds, grouped by ticket. Open a file to see the change."
          />
        ) : (
          <EmptyPanel compact title="No file changes yet." />
        ))}
      {all && groups.map((group) => <TicketGroup key={group.id} group={group} now={now} />)}
      {!all && events.length > 0 && (
        <List hasDividers density="compact" edge="flush" aria-label={`${title} list`}>
          {events.map((event) => (
            <FileRow key={event.id} event={event} now={now} />
          ))}
        </List>
      )}
    </VStack>
  );
}
