import { useCallback, useEffect, useState } from "react";
import { apiFetch } from "../api/client";
import type { ComputeDetail, CurrentRun, StepTiming, StoryEvent, StoryFinding, TicketStoryResponse } from "../api/types";
import { TakeOverPanel } from "../inbox/TakeOverPanel";
import { FileFeed } from "./FileFeed";
import { stripAnsi } from "./liveFormat";
import { LoadingState } from "../components/LoadingState";

const POLL_MS = 10000;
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
  if (compute == null) return <span className="story-cost">{money(model)}</span>;
  const total = event.total_cost_usd ?? (model || 0) + compute;
  return (
    <span className="story-cost" title={computeTitle(event.compute)}>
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

function FindingItem({ finding }: { finding: StoryFinding }) {
  const where = finding.file ? `${finding.file}${finding.line ? `:${finding.line}` : ""}` : "";
  return (
    <li className="story-finding">
      <div className="story-finding-head">
        {finding.severity && (
          <span className={`story-severity story-severity-${finding.severity}`}>{finding.severity}</span>
        )}
        {finding.category && <span className="muted">{finding.category}</span>}
        {where && <code className="story-finding-where">{where}</code>}
      </div>
      <p className="story-finding-message">{finding.message}</p>
    </li>
  );
}

function Findings({ findings, others }: { findings: StoryFinding[]; others?: number }) {
  const [all, setAll] = useState(false);
  if (!findings.length) return null;
  const shown = all ? findings : findings.slice(0, FINDINGS_SHOWN);
  const hidden = findings.length - shown.length;
  return (
    <div className="story-findings">
      <ul>
        {shown.map((finding, index) => (
          <FindingItem key={index} finding={finding} />
        ))}
      </ul>
      {hidden > 0 && (
        <button type="button" className="link-button" onClick={() => setAll(true)}>
          Show {hidden} more
        </button>
      )}
      {!!others && <p className="muted">Plus {others} non-blocking finding{others === 1 ? "" : "s"} on the PR.</p>}
    </div>
  );
}

/** The running coding job: each phase done, the one in progress, and those still to come. */
export function CurrentRunBreakdown({ run }: { run: CurrentRun }) {
  const current = run.phase;
  const phases = run.pre_push_review === false ? PHASES.filter((p) => p.key !== "review") : PHASES;
  const currentIndex = phases.findIndex((p) => p.key === current);
  return (
    <section className="story-current" aria-label="Current coding run">
      <div className="story-current-head">
        <strong>{run.title}</strong>
        {run.model && <span> on {run.model}</span>}
        <span className="muted">
          {" "}
          · {run.queued ? "queued for a coding slot" : `running ${preciseDuration(run.seconds)}`}
        </span>
      </div>
      {!run.queued && (
        <ol className="story-phases">
          {phases.map((phase, index) => {
            const done = run.done?.[phase.key];
            const active = phase.key === current;
            const state = active ? "active" : done != null || (currentIndex >= 0 && index < currentIndex) ? "done" : "todo";
            const steps = stepsFor(run.steps, phase.key, active);
            return (
              <li key={phase.key} className={`story-phase story-phase-${state}`}>
                <span className="story-phase-mark" aria-hidden="true">
                  {state === "done" ? "✓" : state === "active" ? "●" : "○"}
                </span>
                <span className="story-phase-label">{phase.label}</span>
                <span className="story-phase-time">
                  {active
                    ? `${preciseDuration(run.phase_seconds)}${run.detail && !steps.length ? ` · ${stripAnsi(run.detail)}` : ""}`
                    : done != null
                      ? preciseDuration(done)
                      : ""}
                </span>
                {steps.length > 0 && (
                  <ul className="story-steps">
                    {steps.map((step, i) => (
                      <li key={`${step.label}-${i}`} className={step.active ? "story-step story-step-active" : "story-step"}>
                        <span className="story-step-label">{stripAnsi(step.label)}</span>
                        <span className="story-step-time">{preciseDuration(step.seconds)}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </li>
            );
          })}
        </ol>
      )}
      {!run.queued && !current && <p className="muted">Waiting for the worker's first progress report.</p>}
      {!run.queued && run.job_id && <FileFeed jobId={run.job_id} title="File changes" />}
    </section>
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
  return (
    <li className={`story-event story-event-${event.status} story-kind-${event.kind}`}>
      <span className="story-time">{localTime(event.at)}</span>
      <span className="story-dot" aria-hidden="true" />
      <div className="story-body">
        <div className="story-title">
          <strong>{event.title}</strong>
          {event.subtitle && event.kind !== "decision" && event.kind !== "paused" && (
            <span className="muted"> · {event.subtitle}</span>
          )}
          {(meta.length > 0 || event.kind === "coding") && (
            <span className="story-meta">
              {meta.join(" · ")}
              {meta.length > 0 && (event.cost_usd != null || event.compute_cost_usd != null) ? " · " : ""}
              {cost}
            </span>
          )}
        </div>
        {(event.kind === "decision" || event.kind === "paused") && event.subtitle && (
          <p className="story-guidance">{event.subtitle}</p>
        )}
        {event.phases && <p className="story-detail">{phaseLine(event.phases)}</p>}
        {stepLines(event.steps).map((line) => (
          <p key={line} className="story-detail muted">
            {line}
          </p>
        ))}
        {review && <p className="story-detail">{review}</p>}
        {event.outcome && <p className={event.status === "failed" ? "story-detail story-bad" : "story-detail"}>{event.outcome}</p>}
        {event.findings && <Findings findings={event.findings} others={event.other_findings} />}
      </div>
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

  if (error) return <div className="error-banner" role="alert">{error}</div>;
  if (!data) return <LoadingState label="Loading ticket story" />;
  const totals = data.totals || [];
  const events = data.events || [];
  const total = totals.reduce((sum, t) => sum + t.seconds, 0);
  return (
    <div className="ticket-story">
      {totals.length > 0 && (
        <section className="story-totals" aria-label="Where the time went">
          <div className="board-totals-bar">
            {totals.map((t) => (
              <span
                key={t.category}
                className={`story-bar-${t.category}`}
                style={{ width: `${Math.max(1, t.share * 100)}%` }}
                title={`${t.label}: ${preciseDuration(t.seconds)}`}
              />
            ))}
          </div>
          <p className="story-totals-legend">
            {totals.map((t) => `${t.label} ${preciseDuration(t.seconds)}`).join(" · ")}
            {` · total ${preciseDuration(total)}`}
            {storyCost(data)}
          </p>
          {data.compute_runs ? (
            <p className="muted story-cost-note">
              Compute: {data.compute_minutes ?? 0} min of coding worker time over {data.compute_runs} run
              {data.compute_runs === 1 ? "" : "s"}, an estimate at list prices; hover a run's cost for its size and price.
            </p>
          ) : null}
        </section>
      )}
      {data.current_run && !hideCurrentRun && <CurrentRunBreakdown run={data.current_run} />}
      <ol className="story-events" aria-label="What happened">
        {events.map((event, index) => (
          <EventRow key={`${event.at}-${index}`} event={event} />
        ))}
      </ol>
      {events.some((e) => e.kind === "wait" && e.status === "running") && <TakeOverPanel workflowId={workflowId} />}
      <p className="muted story-footnote">Times are in your local time.</p>
    </div>
  );
}
