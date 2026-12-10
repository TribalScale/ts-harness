import { useCallback, useEffect, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { Badge } from "@astryxdesign/core/Badge";
import { Card } from "@astryxdesign/core/Card";
import { ClickableCard } from "@astryxdesign/core/ClickableCard";
import { Collapsible } from "@astryxdesign/core/Collapsible";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { colorVars } from "@astryxdesign/core/theme/tokens.stylex";
import { apiFetch } from "../api/client";
import type { BoardItem, BoardResponse } from "../api/types";
import { ErrorBanner } from "../components/ErrorBanner";
import { SectionLabel } from "../components/SectionLabel";
import { ToneBadge } from "../components/ToneBadge";
import { StatusPill } from "../components/StatusPill";
import { WAITING_LABELS, WAITING_STATUS } from "./LivePage";
import { OUTCOME_LABELS } from "./HistoryView";
import { CATEGORY_LABELS, Timeline, formatDuration } from "./Timeline";
import { TicketStory } from "./TicketStory";
import { AmendWorkOrder } from "./AmendWorkOrder";
import { PauseBadge, PauseButton } from "./PauseControls";
import { SegmentBar, Swatch } from "./TimeBar";

const POLL_MS = 15000;

export const COLUMN_LABELS: Record<string, string> = {
  waiting_on_blockers: "Waiting on blockers",
  ready: "Ready",
  coding: "Coding",
  in_review: "In review",
  waiting_for_you: "Waiting for you",
  paused: "Paused",
  done: "Done",
  stopped: "Stopped",
};

const styles = stylex.create({
  plainList: { listStyle: "none", margin: 0, padding: 0 },
  // Columns keep a readable width and scroll sideways rather than squeeze.
  column: { flexGrow: 1, flexShrink: 0, flexBasis: "11.25rem", minWidth: "11.25rem" },
  waiting: { borderColor: colorVars["--color-border-error"] },
  wrap: { overflowWrap: "anywhere" },
  // The board never widens the program page: the columns scroll inside it.
  fit: { minWidth: 0, maxWidth: "100%" },
});

function BoardCard({ entry, onOpen, open }: { entry: BoardItem; onOpen: () => void; open: boolean }) {
  const item = entry.item;
  return (
    <li>
      <ClickableCard
        label={entry.title ? `${entry.key} ${entry.title}` : entry.key}
        aria-expanded={open}
        onClick={onOpen}
        padding={2}
        xstyle={entry.column === "waiting_for_you" ? styles.waiting : undefined}
      >
        <VStack gap={1}>
          <Text type="supporting" weight="semibold" color="primary">
            {entry.key}
          </Text>
          {entry.title && (
            <Text type="supporting" xstyle={styles.wrap}>
              {entry.title}
            </Text>
          )}
          {entry.blocked_by.length > 0 && entry.column !== "done" && (
            <HStack gap={1} wrap="wrap" aria-label={`${entry.key} blocked by`} role="group">
              {entry.blocked_by.map((key) => (
                <Badge key={key} variant="neutral" label={`blocked by ${key}`} />
              ))}
            </HStack>
          )}
          {item && entry.column !== "done" && (
            <Text type="supporting">
              {item.state} · {formatDuration(item.in_step_seconds)}
            </Text>
          )}
          {item?.paused && entry.column !== "done" && entry.column !== "stopped" && (
            <HStack gap={1} wrap="wrap">
              <ToneBadge tone="warning" label={`paused by ${item.paused.by || "someone"}`} />
            </HStack>
          )}
          {item && entry.column === "done" && <Text type="supporting">took {formatDuration(item.elapsed_seconds)}</Text>}
        </VStack>
      </ClickableCard>
    </li>
  );
}

/** The program's tickets as a board, each ticket's timeline, and where the time went. */
export function ProgramBoard({ programId }: { programId: string }) {
  const [data, setData] = useState<BoardResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [openKey, setOpenKey] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setData(await apiFetch<BoardResponse>(`/admin/programs/${encodeURIComponent(programId)}/board`));
      setError(null);
    } catch (e: any) {
      setError(String(e?.message || e));
    }
  }, [programId]);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => void load(), POLL_MS);
    return () => window.clearInterval(timer);
  }, [load]);

  if (error) return <ErrorBanner message={error} />;
  if (!data) return null;
  const programPaused = data.paused?.scope === "program" && data.paused.target_id === programId;
  const pauseRow = (
    <HStack gap={2} wrap="wrap" align="center">
      {data.paused && <PauseBadge entry={data.paused} own={programPaused} />}
      {(!data.paused || programPaused) && (
        <PauseButton scope="program" targetId={programId} paused={programPaused} label="this program" onChanged={() => void load()} />
      )}
    </HStack>
  );
  if (!data.items.length) {
    return data.paused ? (
      <Card role="region" aria-label="Ticket board">
        {pauseRow}
      </Card>
    ) : null;
  }
  const opened = data.items.find((entry) => entry.key === openKey);
  const columns = data.columns.filter((column) => column !== "stopped" || data.items.some((e) => e.column === "stopped"));
  return (
    <Card role="region" aria-label="Ticket board" xstyle={styles.fit}>
      <VStack gap={3} xstyle={styles.fit}>
        <SectionLabel level={3}>
          Tickets
          {data.parallel_limit && data.parallel_limit > 1 ? <Text type="inherit"> · up to {data.parallel_limit} at a time</Text> : null}
        </SectionLabel>
        {pauseRow}
        <HStack gap={3} isScrollable paddingBlockEnd={1} xstyle={styles.fit}>
          {columns.map((column) => {
            const entries = data.items.filter((entry) => entry.column === column);
            const name = COLUMN_LABELS[column] || column;
            return (
              <VStack key={column} gap={2} data-column={column} xstyle={styles.column}>
                <Heading level={4}>
                  {name} <Text type="supporting">{entries.length}</Text>
                </Heading>
                <VStack as="ul" gap={2} aria-label={name} xstyle={styles.plainList}>
                  {entries.map((entry) => (
                    <BoardCard
                      key={entry.key}
                      entry={entry}
                      open={openKey === entry.key}
                      onOpen={() => setOpenKey(openKey === entry.key ? null : entry.key)}
                    />
                  ))}
                </VStack>
              </VStack>
            );
          })}
        </HStack>
        {opened?.item && (
          <VStack gap={2} paddingBlockStart={2}>
            <HStack gap={2} align="center" hAlign="between" wrap="wrap">
              <Heading level={4}>{opened.key}</Heading>
              <StatusPill status={WAITING_STATUS[opened.item.waiting_on]} label={WAITING_LABELS[opened.item.waiting_on]} />
            </HStack>
            {opened.item.paused && opened.column !== "done" && opened.column !== "stopped" && (
              <PauseBadge entry={opened.item.paused} own={opened.item.paused.scope === "ticket"} />
            )}
            {opened.column !== "done" && opened.column !== "stopped" && (
              <HStack gap={2} wrap="wrap" align="center">
                <AmendWorkOrder workflowId={opened.item.workflow_id} label={opened.key} />
                {(!opened.item.paused || opened.item.paused.scope === "ticket") && (
                  <PauseButton
                    scope="ticket"
                    targetId={opened.item.workflow_id}
                    paused={opened.item.paused?.scope === "ticket"}
                    label={opened.key}
                    onChanged={() => void load()}
                  />
                )}
              </HStack>
            )}
            <TicketStory programId={programId} workflowId={opened.item.workflow_id} />
            {(opened.attempts || []).length > 0 && (
              <Collapsible defaultIsOpen={false} chevronPosition="start" trigger={<Text>All attempts ({(opened.attempts || []).length + 1})</Text>}>
                <VStack as="ol" gap={3} aria-label={`${opened.key} earlier attempts`} xstyle={styles.plainList}>
                  {(opened.attempts || []).map((attempt, index) => (
                    <VStack as="li" key={attempt.workflow_id} gap={1}>
                      <Text type="supporting">
                        Attempt {(opened.attempts || []).length - index}:{" "}
                        {OUTCOME_LABELS[attempt.outcome || ""] || attempt.state}
                        {attempt.decided_by ? ` by ${attempt.decided_by}` : ""} · took {formatDuration(attempt.elapsed_seconds)}
                      </Text>
                      <Timeline bars={attempt.timeline} label={`${opened.key} attempt ${(opened.attempts || []).length - index} timeline`} />
                    </VStack>
                  ))}
                </VStack>
              </Collapsible>
            )}
          </VStack>
        )}
        {data.totals.length > 0 && (
          <VStack gap={2} paddingBlockStart={2} aria-label="Where the time went" role="group">
            <Heading level={4}>Where the time went</Heading>
            <SegmentBar
              parts={data.totals.map((total) => ({
                key: total.category,
                category: total.category,
                share: total.share,
                title: `${total.label}: ${formatDuration(total.seconds)}`,
              }))}
            />
            <HStack as="ul" gap={5} wrap="wrap" xstyle={styles.plainList}>
              {data.totals.map((total) => (
                <HStack as="li" key={total.category} gap={1.5} align="center">
                  <Swatch category={total.category} />
                  <Text type="supporting" color="primary">
                    {CATEGORY_LABELS[total.category as keyof typeof CATEGORY_LABELS] || total.label}: {formatDuration(total.seconds)} (
                    {Math.round(total.share * 100)}%)
                  </Text>
                </HStack>
              ))}
            </HStack>
          </VStack>
        )}
      </VStack>
    </Card>
  );
}
