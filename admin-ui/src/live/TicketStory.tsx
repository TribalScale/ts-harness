import { useCallback, useEffect, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { ToneBadge, type BadgeTone } from "../components/ToneBadge";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { HStack } from "@astryxdesign/core/HStack";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { borderVars, colorVars, fontWeightVars, radiusVars, spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { apiFetch } from "../api/client";
import type { ComputeDetail, CurrentRun, StepTiming, StoryEvent, StoryFinding, TicketStoryResponse } from "../api/types";
import { TakeOverPanel } from "../inbox/TakeOverPanel";
import { FileFeed } from "./FileFeed";
import { stripAnsi } from "./liveFormat";
import { ErrorBanner } from "../components/ErrorBanner";
import { LoadingState } from "../components/LoadingState";
import { SegmentBar } from "./TimeBar";

const POLL_MS = 10000;

const pulse = stylex.keyframes({ "50%": { opacity: 0.55 } });

const styles = stylex.create({
  story: { minWidth: 0 },
  minZero: { minWidth: 0 },
  plainList: { listStyle: "none", margin: 0, padding: 0 },
  wrap: { overflowWrap: "anywhere" },
  // A cost with the compute numbers on hover.
  hint: { textDecorationLine: "underline", textDecorationStyle: "dotted", cursor: "help" },
  phase: {
    display: "grid",
    gridTemplateColumns: "1.2rem minmax(9rem, 13rem) 1fr",
    alignItems: "baseline",
    columnGap: spacingVars["--spacing-1"],
    color: colorVars["--color-text-primary"],
  },
  todo: { color: colorVars["--color-text-secondary"] },
  activePhase: { fontWeight: fontWeightVars["--font-weight-semibold"] },
  mark: { color: colorVars["--color-text-secondary"] },
  markDone: { color: colorVars["--color-text-success"] },
  markActive: {
    color: colorVars["--color-accent"],
    animationName: { default: pulse, "@media (prefers-reduced-motion: reduce)": "none" },
    animationDuration: "1.6s",
    animationTimingFunction: "ease-in-out",
    animationIterationCount: "infinite",
  },
  steps: {
    gridColumn: "2 / -1",
    marginBlock: spacingVars["--spacing-0-5"],
    paddingInlineStart: spacingVars["--spacing-2"],
    borderInlineStartWidth: "2px",
    borderInlineStartStyle: "solid",
    borderInlineStartColor: colorVars["--color-border"],
    fontWeight: fontWeightVars["--font-weight-normal"],
  },
  step: {
    display: "flex",
    justifyContent: "space-between",
    gap: spacingVars["--spacing-4"],
    color: colorVars["--color-text-secondary"],
    fontSize: "0.92em",
  },
  stepActive: { color: colorVars["--color-text-primary"], fontWeight: fontWeightVars["--font-weight-semibold"] },
  event: {
    display: "grid",
    gridTemplateColumns: "6.5rem 1rem minmax(0, 1fr)",
    gap: spacingVars["--spacing-2"],
    paddingBlock: spacingVars["--spacing-2"],
    borderTopWidth: { default: borderVars["--border-width"], ":first-child": 0 },
    borderTopStyle: "solid",
    borderTopColor: colorVars["--color-border"],
  },
  dot: {
    width: "0.6rem",
    height: "0.6rem",
    marginTop: "0.35rem",
    borderRadius: radiusVars["--radius-full"],
    backgroundColor: colorVars["--color-border-emphasized"],
  },
  dotOk: { backgroundColor: colorVars["--color-success"] },
  dotBad: { backgroundColor: colorVars["--color-error"] },
  dotYou: { backgroundColor: colorVars["--color-icon-orange"] },
  dotRunning: {
    backgroundColor: colorVars["--color-accent"],
    animationName: { default: pulse, "@media (prefers-reduced-motion: reduce)": "none" },
    animationDuration: "1.6s",
    animationTimingFunction: "ease-in-out",
    animationIterationCount: "infinite",
  },
  meta: { marginInlineStart: "auto" },
  guidance: {
    paddingBlock: spacingVars["--spacing-1"],
    paddingInline: spacingVars["--spacing-2"],
    borderInlineStartWidth: "3px",
    borderInlineStartStyle: "solid",
    borderInlineStartColor: colorVars["--color-border-emphasized"],
    backgroundColor: colorVars["--color-background-muted"],
    whiteSpace: "pre-wrap",
  },
  bad: { color: colorVars["--color-text-error"] },
  finding: {
    paddingBlock: spacingVars["--spacing-1-5"],
    paddingInline: spacingVars["--spacing-2"],
    borderWidth: borderVars["--border-width"],
    borderStyle: "solid",
    borderColor: colorVars["--color-border"],
    borderRadius: radiusVars["--radius-inner"],
    backgroundColor: colorVars["--color-background-card"],
  },
});
const FINDINGS_SHOWN = 2;

export const PHASES: Array<{ key: string; label: string }> = [
  { key: "setup", label: "Setting up" },
  { key: "coding", label: "Writing code" },
  { key: "verification", label: "Running tests" },
  { key: "review", label: "Checking its own work" },
  { key: "push", label: "Pushing the changes" },
];

/** "40 s", "5 m 50 s", "2 h 03 m". */
export function preciseDuration(seconds: number | null | undefined): string {
  const s = Math.max(0, Math.round(seconds || 0));
  if (s < 60) return `${s} s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m} m ${String(s % 60).padStart(2, "0")} s`;
  return `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, "0")} m`;
}

/** Local time; the date too when it is not today. */
export function localTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  const time = date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  const today = new Date().toDateString() === date.toDateString();
  return today ? time : `${date.toLocaleDateString([], { month: "short", day: "numeric" })} ${time}`;
}

function money(value: number | null | undefined): string {
  return value == null ? "" : `$${value.toFixed(2)}`;
}

/** "2 vCPU · 4 GB · 30 m 00 s at $0.04048/vCPU-hour + $0.004445/GB-hour (cloud list price)". */
export function computeTitle(detail: ComputeDetail | null | undefined): string {
  if (!detail) return "";
  const parts: string[] = [];
  if (detail.cpus) parts.push(`${Number(detail.cpus.toFixed(2))} vCPU`);
  if (detail.memory_mb) parts.push(`${Number((detail.memory_mb / 1024).toFixed(1))} GB`);
  if (detail.seconds != null) {
    const billed = detail.billed_seconds && detail.billed_seconds > detail.seconds ? ` (billed ${preciseDuration(detail.billed_seconds)})` : "";
    parts.push(`${preciseDuration(detail.seconds)} of worker time${billed}`);
  }
  const where = detail.pricing === "local" ? "local worker" : "cloud list price";
  const prices = `$${detail.price_vcpu_hour ?? 0}/vCPU-hour + $${detail.price_gb_hour ?? 0}/GB-hour (${where})`;
  const source = detail.size_source ? `Size from: ${detail.size_source}.` : "";
  return [`${parts.join(" · ")} at ${prices}.`, source, detail.note || ""].filter(Boolean).join(" ");
}

/** A run's cost: model, compute and total; the numbers behind compute on hover. */
export function RunCost({ event }: { event: StoryEvent }) {
  const model = event.model_cost_usd ?? event.cost_usd;
  const compute = event.compute_cost_usd;
  if (model == null && compute == null) return null;
  if (compute == null) return <Text type="inherit">{money(model)}</Text>;
  const total = event.total_cost_usd ?? (model || 0) + compute;
  return (
    <span title={computeTitle(event.compute)} {...stylex.props(styles.hint)}>
      model {money(model ?? 0)} · compute {money(compute)} · total {money(total)}
    </span>
  );
}

function phaseLine(phases: Record<string, number>): string {
  return PHASES.filter((p) => phases[p.key] != null)
    .map((p) => `${p.label} ${preciseDuration(phases[p.key])}`)
    .join(" · ");
}

/** Steps worth listing under a phase: more than one, or one inside the running phase. */
function stepsFor(steps: Record<string, StepTiming[]> | null | undefined, phase: string, active: boolean): StepTiming[] {
  const list = steps?.[phase] || [];
  return list.length > 1 || (active && list.length > 0) ? list : [];
}

/** "Pre-push review: reviewing (round 1) 1 m 40 s · fixing 2 review findings 9 m 00 s". */
function stepLines(steps: Record<string, StepTiming[]> | null | undefined): string[] {
  return PHASES.map((p) => ({ label: p.label, list: stepsFor(steps, p.key, false) }))
    .filter((entry) => entry.list.length > 0)
    .map((entry) => `${entry.label}: ${entry.list.map((s) => `${s.label} ${preciseDuration(s.seconds)}`).join(" · ")}`);
}

function reviewLine(event: StoryEvent): string {
  const review = event.review;
  if (!review || !review.status) return "";
  const open = review.open_blocking?.length || 0;
  const fixed = review.fixed || 0;
  if (review.status === "no_review") return "Pre-push review: not available";
  if (review.status === "pass")
    return fixed ? `Pre-push review: found and fixed ${fixed} blocking issue${fixed === 1 ? "" : "s"}` : "Pre-push review: passed";
  if (review.status === "fix_failed") return "Pre-push review: a fix broke the tests and was dropped";
  if (review.status === "out_of_time")
    return `Pre-push review: fixed ${fixed} blocking issue${fixed === 1 ? "" : "s"}, then stopped at its time limit; code review checks the rest`;
  return `Pre-push review: ${open} blocking issue${open === 1 ? "" : "s"} left for code review`;
}

const SEVERITY_BADGE: Record<string, BadgeTone> = { blocker: "error", major: "error", high: "error", minor: "warning", medium: "warning" };

function Severity({ severity }: { severity: string }) {
  return <ToneBadge tone={SEVERITY_BADGE[severity] || "neutral"} label={severity.toUpperCase()} />;
}

function FindingItem({ finding }: { finding: StoryFinding }) {
  const where = finding.file ? `${finding.file}${finding.line ? `:${finding.line}` : ""}` : "";
  return (
    <VStack as="li" gap={1} data-testid="story-finding" xstyle={styles.finding}>
      <HStack gap={1.5} wrap="wrap" align="center">
        {finding.severity && <Severity severity={finding.severity} />}
        {finding.category && <Text type="supporting">{finding.category}</Text>}
        {where && (
          <Text type="code" xstyle={styles.wrap}>
            {where}
          </Text>
        )}
      </HStack>
      <Text as="p" type="supporting" color="primary" xstyle={styles.wrap}>
        {finding.message}
      </Text>
    </VStack>
  );
}

function Findings({ findings, others }: { findings: StoryFinding[]; others?: number }) {
  const [all, setAll] = useState(false);
  if (!findings.length) return null;
  const shown = all ? findings : findings.slice(0, FINDINGS_SHOWN);
  const hidden = findings.length - shown.length;
  return (
    <VStack gap={1.5} paddingBlockStart={1.5}>
      <VStack as="ul" gap={1.5} xstyle={styles.plainList}>
        {shown.map((finding, index) => (
          <FindingItem key={index} finding={finding} />
        ))}
      </VStack>
      {hidden > 0 && (
        <HStack>
          <Button variant="ghost" size="sm" label={`Show ${hidden} more`} onClick={() => setAll(true)} />
        </HStack>
      )}
      {!!others && (
        <Text type="supporting">
          Plus {others} non-blocking finding{others === 1 ? "" : "s"} on the PR.
        </Text>
      )}
    </VStack>
  );
}

const PHASE_MARK: Record<string, string> = { done: "✓", active: "●", todo: "○" };

/** The running coding job: each phase done, the one in progress, and those still to come. */
export function CurrentRunBreakdown({ run }: { run: CurrentRun }) {
  const current = run.phase;
  const phases = run.pre_push_review === false ? PHASES.filter((p) => p.key !== "review") : PHASES;
  const currentIndex = phases.findIndex((p) => p.key === current);
  return (
    <VStack as="section" gap={2} aria-label="Current coding run" role="region">
      <Text>
        <Text type="inherit" weight="semibold">
          {run.title}
        </Text>
        {run.model && <Text type="inherit"> on {run.model}</Text>}
        <Text type="supporting">
          {" "}
          · {run.queued ? "queued for a coding slot" : `running ${preciseDuration(run.seconds)}`}
        </Text>
      </Text>
      {!run.queued && (
        <VStack as="ol" gap={1} xstyle={styles.plainList}>
          {phases.map((phase, index) => {
            const done = run.done?.[phase.key];
            const active = phase.key === current;
            const state = active ? "active" : done != null || (currentIndex >= 0 && index < currentIndex) ? "done" : "todo";
            const steps = stepsFor(run.steps, phase.key, active);
            return (
              <li
                key={phase.key}
                data-phase-state={state}
                {...stylex.props(styles.phase, state === "todo" && styles.todo, active && styles.activePhase)}
              >
                <span aria-hidden="true" {...stylex.props(styles.mark, state === "done" && styles.markDone, active && styles.markActive)}>
                  {PHASE_MARK[state]}
                </span>
                <Text type="inherit">{phase.label}</Text>
                <Text type="inherit" hasTabularNumbers>
                  {active
                    ? `${preciseDuration(run.phase_seconds)}${run.detail && !steps.length ? ` · ${stripAnsi(run.detail)}` : ""}`
                    : done != null
                      ? preciseDuration(done)
                      : ""}
                </Text>
                {steps.length > 0 && (
                  <VStack as="ul" gap={0.5} xstyle={[styles.plainList, styles.steps]}>
                    {steps.map((step, i) => (
                      <li
                        key={`${step.label}-${i}`}
                        data-step-state={step.active ? "active" : "done"}
                        {...stylex.props(styles.step, step.active && styles.stepActive)}
                      >
                        <Text type="inherit">{stripAnsi(step.label)}</Text>
                        <Text type="inherit" hasTabularNumbers>
                          {preciseDuration(step.seconds)}
                        </Text>
                      </li>
                    ))}
                  </VStack>
                )}
              </li>
            );
          })}
        </VStack>
      )}
      {!run.queued && !current && <Text type="supporting">Waiting for the worker's first progress report.</Text>}
      {!run.queued && run.job_id && <FileFeed jobId={run.job_id} title="File changes" />}
    </VStack>
  );
}

/** "2 vCPU · 4 GB · 1 test worker": what the coding worker had. */
function workerLine(worker: StoryEvent["worker"]): string {
  if (!worker) return "";
  const parts: string[] = [];
  if (worker.cpus) parts.push(`${Number(worker.cpus.toFixed(2))} vCPU`);
  if (worker.memory_mb) {
    const gb = worker.memory_mb / 1024;
    parts.push(gb >= 1 ? `${Number(gb.toFixed(1))} GB` : `${worker.memory_mb} MB`);
  }
  if (worker.test_workers)
    parts.push(`${worker.test_workers} test worker${worker.test_workers === 1 ? "" : "s"}`);
  return parts.join(" · ");
}

function EventRow({ event }: { event: StoryEvent }) {
  const meta = [
    event.model,
    workerLine(event.worker),
    event.seconds != null && event.kind !== "decision" ? preciseDuration(event.seconds) : "",
    event.queued_seconds && event.queued_seconds >= 60 ? `queued ${preciseDuration(event.queued_seconds)}` : "",
  ].filter(Boolean);
  const cost = <RunCost event={event} />;
  const review = reviewLine(event);
  const dot =
    event.status === "running"
      ? styles.dotRunning
      : event.kind === "wait" || event.kind === "decision"
        ? styles.dotYou
        : event.status === "ok"
          ? styles.dotOk
          : event.status === "blocked" || event.status === "failed"
            ? styles.dotBad
            : null;
  return (
    <li data-status={event.status} data-kind={event.kind} {...stylex.props(styles.event)}>
      <Text type="supporting" hasTabularNumbers>
        {localTime(event.at)}
      </Text>
      <span aria-hidden="true" {...stylex.props(styles.dot, dot)} />
      <VStack gap={0.5} xstyle={styles.minZero}>
        <HStack gap={1} wrap="wrap" align="start">
          <Text weight="semibold">{event.title}</Text>
          {event.subtitle && event.kind !== "decision" && event.kind !== "paused" && (
            <Text type="supporting"> · {event.subtitle}</Text>
          )}
          {(meta.length > 0 || event.kind === "coding") && (
            <Text type="supporting" hasTabularNumbers xstyle={styles.meta}>
              {meta.join(" · ")}
              {meta.length > 0 && (event.cost_usd != null || event.compute_cost_usd != null) ? " · " : ""}
              {cost}
            </Text>
          )}
        </HStack>
        {(event.kind === "decision" || event.kind === "paused") && event.subtitle && (
          <Text as="p" type="supporting" xstyle={styles.guidance}>
            {event.subtitle}
          </Text>
        )}
        {event.phases && (
          <Text as="p" type="supporting">
            {phaseLine(event.phases)}
          </Text>
        )}
        {stepLines(event.steps).map((line) => (
          <Text as="p" key={line} type="supporting">
            {line}
          </Text>
        ))}
        {review && (
          <Text as="p" type="supporting">
            {review}
          </Text>
        )}
        {event.outcome && (
          <Text as="p" type="supporting" xstyle={event.status === "failed" ? styles.bad : undefined}>
            {event.outcome}
          </Text>
        )}
        {event.findings && <Findings findings={event.findings} others={event.other_findings} />}
      </VStack>
    </li>
  );
}

/** " · model $1.75 · compute $0.05 · total $1.80"; older stories without compute keep "coding cost". */
export function storyCost(data: TicketStoryResponse): string {
  const model = data.model_cost_usd ?? data.cost_usd;
  if (data.compute_cost_usd == null || !data.compute_runs) return model ? ` · coding cost ${money(model)}` : "";
  const total = data.total_cost_usd ?? (model || 0) + data.compute_cost_usd;
  return ` · cost: model ${money(model || 0)} · compute ${money(data.compute_cost_usd)} · total ${money(total)}`;
}

/** A ticket's story, refreshed every 10 seconds while ``enabled``. */
export function useTicketStory(programId: string | undefined, workflowId: string, enabled = true) {
  const [data, setData] = useState<TicketStoryResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!programId) return;
    try {
      setData(
        await apiFetch<TicketStoryResponse>(
          `/admin/programs/${encodeURIComponent(programId)}/tickets/${encodeURIComponent(workflowId)}/story`
        )
      );
      setError(null);
    } catch (e: any) {
      setError(String(e?.message || e));
    }
  }, [programId, workflowId]);

  useEffect(() => {
    if (!enabled || !programId) return undefined;
    void load();
    const timer = window.setInterval(() => void load(), POLL_MS);
    return () => window.clearInterval(timer);
  }, [load, enabled, programId]);

  return { data, error };
}

/**
 * One ticket's story: where the time went, the current run's phases, and every event in order.
 * The Live page passes the story it already loads (``story``) and shows the current run itself
 * (``hideCurrentRun``).
 */
export function TicketStory({
  programId,
  workflowId,
  story,
  hideCurrentRun = false,
}: {
  programId: string;
  workflowId: string;
  story?: { data: TicketStoryResponse | null; error: string | null };
  hideCurrentRun?: boolean;
}) {
  const own = useTicketStory(programId, workflowId, story === undefined);
  const { data, error } = story ?? own;

  if (error) return <ErrorBanner message={error} />;
  if (!data) return <LoadingState label="Loading ticket story" />;
  const totals = data.totals || [];
  const events = data.events || [];
  const total = totals.reduce((sum, t) => sum + t.seconds, 0);
  return (
    <VStack gap={3} paddingBlockStart={3} xstyle={styles.story}>
      {totals.length > 0 && (
        <VStack as="section" gap={1} aria-label="Where the time went">
          <SegmentBar
            size="sm"
            parts={totals.map((t) => ({
              key: t.category,
              category: t.category,
              share: t.share,
              title: `${t.label}: ${preciseDuration(t.seconds)}`,
            }))}
          />
          <Text as="p" type="supporting">
            {totals.map((t) => `${t.label} ${preciseDuration(t.seconds)}`).join(" · ")}
            {` · total ${preciseDuration(total)}`}
            {storyCost(data)}
          </Text>
          {data.compute_runs ? (
            <Text as="p" type="supporting">
              Compute: {data.compute_minutes ?? 0} min of coding worker time over {data.compute_runs} run
              {data.compute_runs === 1 ? "" : "s"}, an estimate at list prices; hover a run's cost for its size and price.
            </Text>
          ) : null}
        </VStack>
      )}
      {data.current_run && !hideCurrentRun && (
        <Card variant="muted" padding={3}>
          <CurrentRunBreakdown run={data.current_run} />
        </Card>
      )}
      <VStack as="ol" gap={0} aria-label="What happened" xstyle={styles.plainList}>
        {events.map((event, index) => (
          <EventRow key={`${event.at}-${index}`} event={event} />
        ))}
      </VStack>
      {events.some((e) => e.kind === "wait" && e.status === "running") && <TakeOverPanel workflowId={workflowId} />}
      <Text as="p" type="supporting">
        Times are in your local time.
      </Text>
    </VStack>
  );
}
