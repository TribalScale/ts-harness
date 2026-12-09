import { useEffect, useId, useState, type ReactNode } from "react";
import * as stylex from "@stylexjs/stylex";

import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Collapsible } from "@astryxdesign/core/Collapsible";
import { Grid } from "@astryxdesign/core/Grid";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { IconButton } from "@astryxdesign/core/IconButton";
import { Link } from "@astryxdesign/core/Link";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import {
  borderVars,
  colorVars,
  focusVars,
  fontWeightVars,
  radiusVars,
  spacingVars,
  textSizeVars,
} from "@astryxdesign/core/theme/tokens.stylex";
import { ChevronDown, ChevronUp } from "lucide-react";
import { apiFetch } from "../api/client";
import type { LiveFinished, LiveHealth, LiveItem, LiveResponse, StoryEvent, TicketStoryResponse } from "../api/types";
import { ErrorBanner } from "../components/ErrorBanner";
import { FilterChip } from "../components/FilterChip";
import { LoadingState } from "../components/LoadingState";
import { SectionLabel } from "../components/SectionLabel";
import { ToneBadge, type BadgeTone } from "../components/ToneBadge";
import { AmendWorkOrder } from "./AmendWorkOrder";
import { FileFeed } from "./FileFeed";
import {
  HEALTH_LABELS,
  LONG_WAIT_SECONDS,
  OUTCOME_WORDS,
  STAGES,
  attemptNumbers,
  attemptSteps,
  clockTime,
  isToday,
  itemHealth,
  itemStage,
  modelLabel,
  statusLine,
  stripAnsi,
  ticketTitle,
} from "./liveFormat";
import { PauseBadge, PauseButton } from "./PauseControls";
import { CurrentRunBreakdown, TicketStory, computeTitle, localTime, preciseDuration, useTicketStory } from "./TicketStory";
import { SegmentBar } from "./TimeBar";

/** Phone layout below this width: compact stacked cards that expand on tap. */
export const PHONE_QUERY = "(max-width: 640px)";

function useIsPhone(): boolean {
  const query = () => typeof window !== "undefined" && typeof window.matchMedia === "function" && window.matchMedia(PHONE_QUERY).matches;
  const [phone, setPhone] = useState(query);
  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return undefined;
    const media = window.matchMedia(PHONE_QUERY);
    const update = () => setPhone(media.matches);
    update();
    media.addEventListener?.("change", update);
    return () => media.removeEventListener?.("change", update);
  }, []);
  return phone;
}

type Filter = "all" | "attention" | "ok" | "queued";

const FILTERS: { key: Filter; label: string; match: (health: LiveHealth) => boolean }[] = [
  { key: "all", label: "All", match: () => true },
  { key: "attention", label: "Needs attention", match: (h) => h === "you" || h === "loop" || h === "paused" },
  { key: "ok", label: "On track", match: (h) => h === "ok" },
  { key: "queued", label: "Queued", match: (h) => h === "queued" },
];

const HEALTH_BADGE: Record<LiveHealth, BadgeTone> = {
  ok: "success",
  loop: "warning",
  paused: "warning",
  you: "error",
  queued: "neutral",
};

const styles = stylex.create({
  plainList: { listStyle: "none", margin: 0, padding: 0 },
  minZero: { minWidth: 0 },
  // Summary tiles
  tiles: {
    gridTemplateColumns: {
      default: "repeat(auto-fit, minmax(11.25rem, 1fr))",
      "@media (max-width: 640px)": "repeat(2, minmax(0, 1fr))",
    },
  },
  tileValue: {
    fontSize: { default: "1.75rem", "@media (max-width: 640px)": "1.375rem" },
    fontWeight: fontWeightVars["--font-weight-bold"],
    lineHeight: 1.2,
  },
  tileYou: { backgroundColor: colorVars["--color-error-muted"], borderColor: colorVars["--color-border-error"] },
  tileLoop: { backgroundColor: colorVars["--color-warning-muted"], borderColor: colorVars["--color-border-warning"] },
  inkYou: { color: colorVars["--color-on-error-muted"] },
  inkLoop: { color: colorVars["--color-on-warning-muted"] },
  // Stage bar
  stages: {
    display: "grid",
    gridTemplateColumns: "repeat(5, minmax(0, 1fr))",
    gap: spacingVars["--spacing-1"],
    flexGrow: 1,
    flexShrink: 1,
    flexBasis: "22.5rem",
    minWidth: 0,
    listStyle: "none",
    margin: 0,
    padding: 0,
  },
  stage: { display: "flex", flexDirection: "column", gap: spacingVars["--spacing-1-5"] },
  stageBar: { display: "block", height: "0.375rem", borderRadius: radiusVars["--radius-full"], backgroundColor: colorVars["--color-border"] },
  stageLabel: { fontSize: textSizeVars["--font-size-sm"], color: colorVars["--color-text-secondary"] },
  stageLabelNow: { fontWeight: fontWeightVars["--font-weight-semibold"], color: colorVars["--color-text-primary"] },
  slim: {
    display: "block",
    width: "100%",
    height: "0.375rem",
    overflow: "hidden",
    borderRadius: radiusVars["--radius-full"],
    backgroundColor: colorVars["--color-border"],
  },
  slimFill: (pct: number) => ({ display: "block", height: "100%", width: `${pct}%`, borderRadius: radiusVars["--radius-full"] }),
  toneOk: { backgroundColor: colorVars["--color-accent"] },
  toneWarn: { backgroundColor: colorVars["--color-warning"] },
  toneYou: { backgroundColor: colorVars["--color-error"] },
  toneQueued: { backgroundColor: colorVars["--color-icon-secondary"] },
  // Row
  rowMain: { paddingBlock: spacingVars["--spacing-4"], paddingInline: spacingVars["--spacing-5"] },
  rowText: { flexGrow: 1, flexShrink: 1, flexBasis: "17.5rem", minWidth: 0 },
  urgent: { color: colorVars["--color-text-error"], fontWeight: fontWeightVars["--font-weight-semibold"] },
  expanded: {
    borderTopWidth: borderVars["--border-width"],
    borderTopStyle: "solid",
    borderTopColor: colorVars["--color-border"],
    paddingBlock: { default: spacingVars["--spacing-4"], "@media (max-width: 640px)": spacingVars["--spacing-3"] },
    paddingInline: { default: spacingVars["--spacing-5"], "@media (max-width: 640px)": spacingVars["--spacing-3"] },
  },
  col: { flexGrow: 1, flexShrink: 1, flexBasis: "20rem", minWidth: 0 },
  fullLine: { flexBasis: "100%", width: "100%", minWidth: 0 },
  reason: {
    margin: 0,
    paddingBlock: spacingVars["--spacing-2"],
    paddingInline: spacingVars["--spacing-2"],
    borderRadius: radiusVars["--radius-inner"],
    backgroundColor: colorVars["--color-warning-muted"],
    color: colorVars["--color-on-warning-muted"],
  },
  output: { whiteSpace: "pre-wrap", wordBreak: "break-word", display: "block" },
  hint: { margin: 0 },
  splitCode: { color: colorVars["--color-on-info-muted"] },
  splitTesting: { color: colorVars["--color-text-warning"] },
  splitReview: { color: colorVars["--color-text-success"] },
  splitWaiting: { color: colorVars["--color-text-error"] },
  actions: {
    borderTopWidth: borderVars["--border-width"],
    borderTopStyle: "solid",
    borderTopColor: colorVars["--color-border"],
    paddingTop: spacingVars["--spacing-3"],
  },
  // Phone head: the whole compact card is the disclosure button.
  phoneHead: {
    width: "100%",
    minHeight: "2.75rem",
    padding: spacingVars["--spacing-3"],
    display: "flex",
    flexDirection: "column",
    gap: spacingVars["--spacing-1-5"],
    textAlign: "start",
    color: colorVars["--color-text-primary"],
    backgroundColor: "transparent",
    borderWidth: 0,
    borderRadius: radiusVars["--radius-container"],
    cursor: "pointer",
    font: "inherit",
    outlineStyle: { default: "none", ":focus-visible": "solid" },
    outlineWidth: "2px",
    outlineColor: focusVars["--focus-outline-color"],
    outlineOffset: "2px",
  },
  // Finished lists
  finishedRow: {
    paddingBlock: spacingVars["--spacing-2"],
    paddingInline: spacingVars["--spacing-5"],
    borderBottomWidth: { default: borderVars["--border-width"], ":last-child": 0 },
    borderBottomStyle: "solid",
    borderBottomColor: colorVars["--color-border"],
  },
  good: { color: colorVars["--color-text-success"], fontWeight: fontWeightVars["--font-weight-medium"] },
});

const HEALTH_TONE: Record<LiveHealth, "toneOk" | "toneWarn" | "toneYou" | "toneQueued"> = {
  ok: "toneOk",
  loop: "toneWarn",
  paused: "toneWarn",
  you: "toneYou",
  queued: "toneQueued",
};

function HealthBadge({ health }: { health: LiveHealth }) {
  return (
    <Text type="inherit" data-testid="now-health">
      <ToneBadge tone={HEALTH_BADGE[health]} label={HEALTH_LABELS[health]} />
    </Text>
  );
}

/** The five steps with the current one highlighted; its name is the text equivalent. */
function StageBar({ stage, health, slim = false }: { stage: number; health: LiveHealth; slim?: boolean }) {
  const text = stage >= 0 ? `step ${stage + 1} of ${STAGES.length}, ${STAGES[stage]}` : "not started yet";
  if (slim) {
    const pct = stage >= 0 ? stage * 20 + 15 : 0;
    return (
      <span role="img" aria-label={`Progress: ${text}`} {...stylex.props(styles.slim)}>
        <span {...stylex.props(styles.slimFill(pct), styles[HEALTH_TONE[health]])} />
      </span>
    );
  }
  return (
    <ol aria-label={`Progress: ${text}`} {...stylex.props(styles.stages)}>
      {STAGES.map((label, index) => {
        const state = index < stage ? "done" : index === stage ? "now" : "todo";
        return (
          <li key={label} data-state={state} aria-current={state === "now" ? "step" : undefined} {...stylex.props(styles.stage)}>
            <span
              aria-hidden="true"
              {...stylex.props(styles.stageBar, state === "done" && styles.toneOk, state === "now" && styles[HEALTH_TONE[health]])}
            />
            <Text type="inherit" xstyle={[styles.stageLabel, state === "now" && styles.stageLabelNow]}>
              {label}
            </Text>
          </li>
        );
      })}
    </ol>
  );
}

function times(item: LiveItem, health: LiveHealth): { inStep: string; total: string; urgent: boolean } {
  if (health === "queued") return { inStep: "Queued", total: `${preciseDuration(item.in_step_seconds)} waiting`, urgent: false };
  if (health === "you")
    return {
      inStep: `${preciseDuration(item.in_step_seconds)} waiting`,
      total: `${preciseDuration(item.elapsed_seconds)} in total`,
      urgent: item.in_step_seconds >= LONG_WAIT_SECONDS,
    };
  return {
    inStep: `${preciseDuration(item.in_step_seconds)} in this step`,
    total: `${preciseDuration(item.elapsed_seconds)} in total`,
    urgent: false,
  };
}

/** The primary action: "Decide" opens the Inbox item; "See why" opens the card on a looping ticket. */
function PrimaryAction({ item, health, onSeeWhy, panelId, phone }: {
  item: LiveItem;
  health: LiveHealth;
  onSeeWhy: () => void;
  panelId: string;
  phone: boolean;
}) {
  const shape = { variant: "primary" as const, size: phone ? ("lg" as const) : ("md" as const), width: phone ? "100%" : undefined, "data-wide": phone ? "true" : undefined };
  if (health === "you") {
    if (item.stuck_task_id) return <Button {...shape} label="Decide" href={`#/inbox/stuck_step/${item.stuck_task_id}`} />;
    if (item.current_step === "await_human_merge" && item.pr_url)
      return <Button {...shape} label="Open pull request" href={item.pr_url} target="_blank" rel="noreferrer" />;
    return <Button {...shape} label="Decide" href="#/inbox" />;
  }
  if (health === "loop" && !phone) return <Button {...shape} label="See why" aria-controls={panelId} onClick={onSeeWhy} />;
  return null;
}

function money(value: number | null | undefined): string {
  return value == null ? "" : `$${value.toFixed(2)}`;
}

function workerSize(event: StoryEvent | undefined): string {
  const cpus = event?.worker?.cpus ?? event?.compute?.cpus;
  const memory = event?.worker?.memory_mb ?? event?.compute?.memory_mb;
  const parts: string[] = [];
  if (cpus) parts.push(`${Number(cpus.toFixed(2))} vCPU`);
  if (memory) parts.push(memory >= 1024 ? `${Number((memory / 1024).toFixed(1))} GB` : `${memory} MB`);
  return parts.join(", ");
}

/** "Built with Opus · model $1.84 · compute $0.11 · 2 vCPU, 4 GB". */
function CostLine({ item, story }: { item: LiveItem; story: TicketStoryResponse | null }) {
  const runs = (story?.events || []).filter((e) => e.kind === "coding");
  const latest = [...runs].reverse().find((e) => e.model) || runs[runs.length - 1];
  const model = modelLabel(item.coding_job?.model) || latest?.model || "";
  if (!model && !runs.length) return <Text type="supporting">Not started yet</Text>;
  const modelCost = story ? story.model_cost_usd ?? story.cost_usd : null;
  const compute = story?.compute_runs ? story.compute_cost_usd : null;
  const size = workerSize(latest);
  const text = [
    model ? `Built with ${model}` : "",
    modelCost != null ? `model ${money(modelCost)}` : "",
    compute != null ? `compute ${money(compute)}` : "",
    size,
  ]
    .filter(Boolean)
    .join(" · ");
  const hint = computeTitle(latest?.compute);
  // A native title carries the compute numbers on hover.
  return hint ? (
    <span title={hint} {...stylex.props(styles.hint)}>
      <Text type="supporting">{text}</Text>
    </span>
  ) : (
    <Text type="supporting">{text}</Text>
  );
}

const SPLIT_INK: Record<string, "splitCode" | "splitTesting" | "splitReview" | "splitWaiting" | undefined> = {
  code: "splitCode",
  testing: "splitTesting",
  review: "splitReview",
  waiting: "splitWaiting",
};

function TimeSplit({ story }: { story: TicketStoryResponse | null }) {
  const split = story?.time_split || [];
  return (
    <VStack as="section" gap={1.5} aria-label="Where the time went, by kind of work">
      <Heading level={4}>Where the time went</Heading>
      {!story && <LoadingState label="Loading time split" size="inline" />}
      {story && !split.length && <Text type="supporting">Nothing timed yet.</Text>}
      {split.length > 0 && (
        <>
          <SegmentBar parts={split.map((part) => ({ key: part.key, category: part.key, share: part.share }))} />
          <HStack as="ul" gap={3} wrap="wrap" xstyle={styles.plainList}>
            {split.map((part) => {
              const ink = SPLIT_INK[part.key];
              return (
                <li key={part.key}>
                  <Text type="supporting" color="primary" xstyle={ink ? styles[ink] : undefined}>
                    {part.label} {Math.round(part.share * 100)}% <Text type="supporting">({preciseDuration(part.seconds)})</Text>
                  </Text>
                </li>
              );
            })}
          </HStack>
        </>
      )}
    </VStack>
  );
}

function AttemptSection({ item, health, story }: { item: LiveItem; health: LiveHealth; story: TicketStoryResponse | null }) {
  const attempt = item.attempt || item.revisions + 1;
  const job = item.coding_job;
  const running = job && (job.status !== "queued" || job.progress);
  const steps = attemptSteps(item.timeline);
  const state = health === "queued" ? "waiting for a free builder" : health === "you" ? "waiting for you" : health === "paused" ? "paused" : "in progress";
  const stepRow = (key: string, label: string, seconds: number, open: boolean) => (
    <HStack as="li" key={key} gap={3} hAlign="between">
      <Text weight={open ? "semibold" : undefined}>{label}</Text>
      <Text type="supporting" hasTabularNumbers textWrap="nowrap">
        {preciseDuration(seconds)}
      </Text>
    </HStack>
  );
  return (
    <VStack as="section" gap={3} aria-label="Current attempt" xstyle={styles.col}>
      {!running && (
        <Heading level={4}>
          {health === "queued" && !item.attempt ? "Not started" : `Attempt ${attempt}`} · {state}
        </Heading>
      )}
      {item.health_reason && (
        <Text as="p" xstyle={styles.reason}>
          {item.health_reason}.
        </Text>
      )}
      {running && (
        <CurrentRunBreakdown
          run={
            story?.current_run
              ? { ...story.current_run, title: `Attempt ${attempt}`, job_id: undefined }
              : {
                  title: `Attempt ${attempt}`,
                  model: modelLabel(job.model),
                  started_at: job.started_at,
                  seconds: job.started_at ? (Date.now() - Date.parse(job.started_at)) / 1000 : null,
                  queued: job.status === "queued",
                  phase: job.progress?.phase || "",
                  phase_seconds: job.progress?.phase_seconds,
                  detail: job.progress?.detail || "",
                  done: job.progress?.done || {},
                  steps: job.progress?.steps || {},
                }
          }
        />
      )}
      {!running && (
        <VStack as="ul" gap={1.5} xstyle={styles.plainList}>
          {health === "queued" && stepRow("queued", "Waiting for a free builder", item.in_step_seconds, true)}
          {health !== "queued" && steps.map((step, index) => stepRow(`${step.label}-${index}`, step.label, step.seconds, step.open))}
        </VStack>
      )}
      <Text type="supporting">{attemptNumbers(item)}</Text>
      {item.program_label && <Text type="supporting">Program: {item.program_label}</Text>}
      {job?.last_output && (
        <Collapsible defaultIsOpen={false} chevronPosition="start" trigger={<Text type="supporting">Latest output</Text>}>
          <Text type="code" xstyle={styles.output}>
            {stripAnsi(job.last_output)}
          </Text>
        </Collapsible>
      )}
    </VStack>
  );
}

function TicketRow({ item, phone, onChanged }: { item: LiveItem; phone: boolean; onChanged?: () => void }) {
  const [open, setOpen] = useState(false);
  const [details, setDetails] = useState(false);
  const [more, setMore] = useState(false);
  const [retrying, setRetrying] = useState(false);
  const [retryError, setRetryError] = useState<string | null>(null);
  const panelId = useId();
  const titleId = useId();
  const story = useTicketStory(item.program_id, item.workflow_id, open);
  const health = itemHealth(item);
  const stage = itemStage(item);
  const key = item.jira_issue_key || item.label;
  const title = ticketTitle(item);
  const when = times(item, health);
  const jobId = item.coding_job?.status !== "queued" ? item.coding_job?.id || story.data?.current_run?.job_id : story.data?.current_run?.job_id;
  const actionSize = phone ? "lg" : "sm";

  async function retry() {
    setRetrying(true);
    setRetryError(null);
    try {
      await apiFetch("/admin/workflows/decide", {
        method: "POST",
        body: JSON.stringify({ workflow_id: item.workflow_id, task_id: item.stuck_task_id, action: "retry" }),
      });
      onChanged?.();
    } catch (e: any) {
      setRetryError(String(e?.message || e));
    } finally {
      setRetrying(false);
    }
  }

  const primaryLinks = (
    <>
      {item.pr_url && (
        <Link href={item.pr_url} target="_blank" weight="medium">
          Pull request
        </Link>
      )}
      {item.program_id && (
        <Link href={`#/programs/${item.program_id}`} weight="medium">
          Program
        </Link>
      )}
    </>
  );
  const secondary = (
    <>
      <Button variant="ghost" size={actionSize} label={details ? "Hide details" : "Details"} aria-expanded={details} onClick={() => setDetails(!details)} />
      {item.stuck_task_id && (
        <Button variant="secondary" size={actionSize} label={retrying ? "Retrying…" : "Retry"} isDisabled={retrying} onClick={() => void retry()} />
      )}
      {item.stuck_task_id && (
        <Button variant="secondary" size={actionSize} label="Decide in Inbox" href={`#/inbox/stuck_step/${item.stuck_task_id}`} />
      )}
      {item.kind !== "done" && <AmendWorkOrder workflowId={item.workflow_id} label={key} />}
      {item.kind !== "done" && (!item.paused || item.paused.scope === "ticket") && (
        <PauseButton
          scope="ticket"
          targetId={item.workflow_id}
          paused={item.paused?.scope === "ticket"}
          label={key}
          onChanged={() => onChanged?.()}
        />
      )}
    </>
  );

  const expanded = open && (
    <HStack id={panelId} gap={phone ? 3 : 6} wrap="wrap" align="start" xstyle={styles.expanded}>
      {phone && <Text xstyle={styles.fullLine}>{statusLine(item)}</Text>}
      <AttemptSection item={item} health={health} story={story.data} />
      <VStack gap={3} xstyle={styles.col}>
        {story.error && <ErrorBanner message={story.error} />}
        {item.program_id && <TimeSplit story={story.data} />}
        <CostLine item={item} story={story.data} />
        {jobId ? (
          <FileFeed jobId={jobId} title="File changes" />
        ) : (
          <VStack as="section" gap={1} aria-label="File changes">
            <Heading level={4}>File changes</Heading>
            <Text type="supporting">No file changes yet.</Text>
          </VStack>
        )}
      </VStack>
      {phone && (
        <HStack xstyle={styles.fullLine}>
          <PrimaryAction item={item} health={health} onSeeWhy={() => setOpen(true)} panelId={panelId} phone />
        </HStack>
      )}
      <HStack gap={2} wrap="wrap" align="center" aria-label={`Actions for ${key}`} role="group" xstyle={[styles.fullLine, styles.actions]}>
        {primaryLinks}
        {phone ? (
          <>
            <Button variant="secondary" size="lg" label={more ? "Fewer actions" : "More actions"} aria-expanded={more} onClick={() => setMore(!more)} />
            {more && (
              <HStack gap={2} wrap="wrap" align="center" xstyle={styles.fullLine}>
                {secondary}
              </HStack>
            )}
          </>
        ) : (
          secondary
        )}
      </HStack>
      {retryError && (
        <HStack xstyle={styles.fullLine}>
          <ErrorBanner message={retryError} />
        </HStack>
      )}
      {details && item.program_id && (
        <VStack xstyle={styles.fullLine}>
          <TicketStory programId={item.program_id} workflowId={item.workflow_id} story={story} hideCurrentRun />
        </VStack>
      )}
    </HStack>
  );

  const keyText = title ? (
    <Text type="supporting" weight="semibold" data-testid="now-key">
      {key}
    </Text>
  ) : null;

  if (phone) {
    return (
      <li data-health={health}>
        <Card role="article" aria-labelledby={titleId} padding={0}>
          <button type="button" aria-expanded={open} aria-controls={panelId} onClick={() => setOpen(!open)} {...stylex.props(styles.phoneHead)}>
            <HStack as="span" gap={2} align="center" hAlign="between" width="100%">
              {keyText}
              <HealthBadge health={health} />
            </HStack>
            <Text id={titleId} weight="semibold">
              {title || key}
            </Text>
            <StageBar stage={stage} health={health} slim />
            <HStack as="span" gap={2} hAlign="between" width="100%">
              <Text type="supporting">
                {stage >= 0 ? STAGES[stage] : "Queued"}
                {health === "loop" && item.attempt ? ` · attempt ${item.attempt}` : ""}
                {health === "you" ? " · waiting for you" : ""}
              </Text>
              <Text type="supporting" hasTabularNumbers data-urgent={when.urgent ? "true" : undefined} xstyle={when.urgent ? styles.urgent : undefined}>
                {preciseDuration(item.in_step_seconds)}
              </Text>
            </HStack>
          </button>
          {item.paused && !open && (
            <VStack paddingInline={3} paddingBlockEnd={3}>
              <PauseBadge entry={item.paused} own={item.paused.scope === "ticket"} />
            </VStack>
          )}
          {expanded}
        </Card>
      </li>
    );
  }

  return (
    <li data-health={health}>
      <Card role="article" aria-labelledby={titleId} padding={0}>
        <HStack gap={4} wrap="wrap" align="center" xstyle={styles.rowMain}>
          <VStack gap={0.5} xstyle={styles.rowText}>
            <HStack gap={2} align="center" wrap="wrap">
              {keyText}
              <HealthBadge health={health} />
            </HStack>
            <Heading level={3} id={titleId}>
              {title || key}
            </Heading>
            <Text color="secondary">{statusLine(item)}</Text>
            {item.paused && <PauseBadge entry={item.paused} own={item.paused.scope === "ticket"} />}
          </VStack>
          <StageBar stage={stage} health={health} />
          <HStack gap={4} align="center">
            <VStack gap={0} align="end">
              <Text
                weight="semibold"
                hasTabularNumbers
                data-testid="now-in-step"
                data-urgent={when.urgent ? "true" : undefined}
                xstyle={when.urgent ? styles.urgent : undefined}
              >
                {when.inStep}
              </Text>
              <Text type="supporting" hasTabularNumbers>
                {when.total}
              </Text>
            </VStack>
            <PrimaryAction item={item} health={health} onSeeWhy={() => setOpen(true)} panelId={panelId} phone={false} />
            <IconButton
              variant="secondary"
              label={`${open ? "Hide" : "Show"} steps for ${key}`}
              icon={open ? <ChevronUp size={18} aria-hidden="true" /> : <ChevronDown size={18} aria-hidden="true" />}
              aria-expanded={open}
              aria-controls={panelId}
              onClick={() => setOpen(!open)}
            />
          </HStack>
        </HStack>
        {expanded}
      </Card>
    </li>
  );
}

function RowList({ label, children }: { label: string; children: ReactNode }) {
  return (
    <Card padding={0}>
      <VStack as="ul" gap={0} paddingInline={5} paddingBlock={1} aria-label={label} xstyle={styles.plainList}>
        {children}
      </VStack>
    </Card>
  );
}

function FinishedList({ rows, heading, today }: { rows: LiveFinished[]; heading: string; today: boolean }) {
  if (!rows.length) return null;
  return (
    <VStack as="section" gap={2} aria-label={heading}>
      <SectionLabel level={3}>{heading}</SectionLabel>
      <RowList label={`${heading} tickets`}>
        {rows.map((row) => {
          const good = row.outcome === "merged" || row.outcome === "accepted" || row.outcome === "done";
          const title = ticketTitle(row);
          return (
            <HStack as="li" key={row.workflow_id} gap={2} wrap="wrap" hAlign="between" xstyle={styles.finishedRow}>
              <Text>
                <Text type="inherit" weight="semibold">
                  {row.jira_issue_key || row.label}
                </Text>
                {title ? ` · ${title}` : ""}
              </Text>
              <Text type={good ? "body" : "supporting"} xstyle={good ? styles.good : undefined}>
                {OUTCOME_WORDS[row.outcome] || row.outcome} {today ? clockTime(row.finished_at) : localTime(row.finished_at)}
              </Text>
            </HStack>
          );
        })}
      </RowList>
    </VStack>
  );
}

/** The Now tab: a summary, filters, one row per ticket, and what finished today. */
export function NowView({ data, onChanged }: { data: LiveResponse; onChanged: () => void }) {
  const phone = useIsPhone();
  const [filter, setFilter] = useState<Filter>("all");
  const items = data.items || [];
  const healths = items.map(itemHealth);
  const count = (h: LiveHealth) => healths.filter((x) => x === h).length;
  const finished = data.finished || [];
  const today = finished.filter((row) => isToday(row.finished_at));
  const mergedToday = today.filter((row) => row.outcome === "merged").length;
  const paused = items.filter((item) => item.paused).length;
  const visible = items.filter((_, index) => FILTERS.find((f) => f.key === filter)!.match(healths[index]));
  const tiles = [
    { key: "built", value: count("ok") + count("loop"), label: "being built", tone: "" },
    { key: "you", value: count("you"), label: "waiting for you", tone: "you" },
    { key: "loop", value: count("loop"), label: "going in circles", tone: "loop" },
    { key: "merged", value: mergedToday, label: "merged today", tone: "" },
  ];
  return (
    <VStack gap={4}>
      <Grid gap={phone ? 2 : 3} aria-label="Summary" role="region" xstyle={styles.tiles}>
        {tiles.map((tile) => {
          const tone = tile.value ? tile.tone : "";
          const ink = tone === "you" ? styles.inkYou : tone === "loop" ? styles.inkLoop : undefined;
          return (
            <Card key={tile.key} padding={phone ? 3 : 4} xstyle={tone === "you" ? styles.tileYou : tone === "loop" ? styles.tileLoop : undefined}>
              <VStack gap={0}>
                <Text type="inherit" xstyle={[styles.tileValue, ink]} hasTabularNumbers>
                  {tile.value}
                </Text>
                <Text color="secondary" xstyle={ink}>
                  {tile.label}
                </Text>
              </VStack>
            </Card>
          );
        })}
      </Grid>
      <HStack as="p" gap={4} wrap="wrap" aria-label="Coding capacity" xstyle={styles.hint}>
        <Text color="secondary">
          <Text type="inherit" weight="semibold">
            {data.capacity.running}
          </Text>
          {data.capacity.limit ? ` of ${data.capacity.limit}` : ""} coding jobs running
        </Text>
        <Text color="secondary">
          <Text type="inherit" weight="semibold">
            {data.capacity.queued}
          </Text>{" "}
          queued
        </Text>
        <Text color="secondary">
          <Text type="inherit" weight="semibold">
            {items.length}
          </Text>{" "}
          tickets in progress
        </Text>
        {paused > 0 && (
          <Text color="secondary">
            <Text type="inherit" weight="semibold">
              {paused}
            </Text>{" "}
            paused
          </Text>
        )}
      </HStack>
      {items.length > 0 && (
        <HStack gap={2} wrap="wrap" role="group" aria-label="Filter tickets">
          {FILTERS.map((f) => (
            <FilterChip
              key={f.key}
              label={f.label}
              count={healths.filter(f.match).length}
              isPressed={filter === f.key}
              size={phone ? "lg" : "md"}
              onPress={() => setFilter(f.key)}
            />
          ))}
        </HStack>
      )}
      {!items.length && (
        <VStack gap={2}>
          <Text color="secondary">Nothing is being built right now.</Text>
          {(data.up_next || []).length > 0 && (
            <VStack as="section" gap={2} aria-label="Next in line">
              <SectionLabel level={3}>Next in line</SectionLabel>
              <RowList label="Next in line tickets">
                {(data.up_next || []).map((next) => (
                  <HStack as="li" key={`${next.program_id}-${next.jira_issue_key}`} xstyle={styles.finishedRow}>
                    <Text>
                      <Text type="inherit" weight="semibold">
                        {next.jira_issue_key}
                      </Text>{" "}
                      · <Link href={`#/programs/${next.program_id}`} type="inherit">{next.program_label}</Link>
                    </Text>
                  </HStack>
                ))}
              </RowList>
            </VStack>
          )}
        </VStack>
      )}
      {items.length > 0 && !visible.length && <Text type="supporting">No tickets match this filter.</Text>}
      <VStack as="ul" gap={2} aria-label="Tickets" xstyle={styles.plainList}>
        {visible.map((item) => (
          <TicketRow key={item.workflow_id} item={item} phone={phone} onChanged={onChanged} />
        ))}
      </VStack>
      <FinishedList rows={today} heading="Finished today" today />
      {!items.length && !today.length && <FinishedList rows={finished.slice(0, 5)} heading="Recently finished" today={false} />}
    </VStack>
  );
}
