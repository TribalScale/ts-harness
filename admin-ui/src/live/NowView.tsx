import { useEffect, useId, useState } from "react";
import { apiFetch } from "../api/client";
import type { LiveFinished, LiveHealth, LiveItem, LiveResponse, StoryEvent, TicketStoryResponse } from "../api/types";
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
import { LoadingState } from "../components/LoadingState";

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

function HealthBadge({ health }: { health: LiveHealth }) {
  return <span className={`now-health now-health-${health}`}>{HEALTH_LABELS[health]}</span>;
}

/** The five steps with the current one highlighted; its name is the text equivalent. */
function StageBar({ stage, health, slim = false }: { stage: number; health: LiveHealth; slim?: boolean }) {
  const text = stage >= 0 ? `step ${stage + 1} of ${STAGES.length}, ${STAGES[stage]}` : "not started yet";
  if (slim) {
    const pct = stage >= 0 ? stage * 20 + 15 : 0;
    return (
      <span className="now-slim" role="img" aria-label={`Progress: ${text}`}>
        <span className={`now-slim-fill now-tone-${health}`} style={{ width: `${pct}%` }} />
      </span>
    );
  }
  return (
    <ol className="now-stages" aria-label={`Progress: ${text}`}>
      {STAGES.map((label, index) => {
        const state = index < stage ? "done" : index === stage ? "now" : "todo";
        return (
          <li key={label} className={`now-stage now-stage-${state}`} aria-current={state === "now" ? "step" : undefined}>
            <span className={`now-stage-bar${state === "now" ? ` now-tone-${health}` : ""}`} aria-hidden="true" />
            <span className="now-stage-label">{label}</span>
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
  const cls = phone ? "now-cta now-cta-wide" : "now-cta";
  if (health === "you") {
    if (item.stuck_task_id) return <a className={cls} href={`#/inbox/stuck_step/${item.stuck_task_id}`}>Decide</a>;
    if (item.current_step === "await_human_merge" && item.pr_url)
      return <a className={cls} href={item.pr_url} target="_blank" rel="noreferrer">Open pull request</a>;
    return <a className={cls} href="#/inbox">Decide</a>;
  }
  if (health === "loop" && !phone)
    return (
      <button type="button" className={cls} aria-controls={panelId} onClick={onSeeWhy}>
        See why
      </button>
    );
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
  if (!model && !runs.length) return <p className="now-cost">Not started yet</p>;
  const modelCost = story ? story.model_cost_usd ?? story.cost_usd : null;
  const compute = story?.compute_runs ? story.compute_cost_usd : null;
  const size = workerSize(latest);
  return (
    <p className="now-cost" title={computeTitle(latest?.compute)}>
      {[
        model ? `Built with ${model}` : "",
        modelCost != null ? `model ${money(modelCost)}` : "",
        compute != null ? `compute ${money(compute)}` : "",
        size,
      ]
        .filter(Boolean)
        .join(" · ")}
    </p>
  );
}

function TimeSplit({ story }: { story: TicketStoryResponse | null }) {
  const split = story?.time_split || [];
  return (
    <section className="now-split" aria-label="Where the time went, by kind of work">
      <h4>Where the time went</h4>
      {!story && <LoadingState label="Loading time split" size="inline" />}
      {story && !split.length && <p className="muted">Nothing timed yet.</p>}
      {split.length > 0 && (
        <>
          <div className="now-split-bar" aria-hidden="true">
            {split.map((part) => (
              <span key={part.key} className={`now-split-${part.key}`} style={{ width: `${Math.max(1, part.share * 100)}%` }} />
            ))}
          </div>
          <ul className="now-split-legend">
            {split.map((part) => (
              <li key={part.key} className={`now-split-text-${part.key}`}>
                {part.label} {Math.round(part.share * 100)}% <span className="muted">({preciseDuration(part.seconds)})</span>
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}

function AttemptSection({ item, health, story }: { item: LiveItem; health: LiveHealth; story: TicketStoryResponse | null }) {
  const attempt = item.attempt || item.revisions + 1;
  const job = item.coding_job;
  const running = job && (job.status !== "queued" || job.progress);
  const steps = attemptSteps(item.timeline);
  const state = health === "queued" ? "waiting for a free builder" : health === "you" ? "waiting for you" : health === "paused" ? "paused" : "in progress";
  return (
    <section className="now-attempt" aria-label="Current attempt">
      {!running && (
        <h4>
          {health === "queued" && !item.attempt ? "Not started" : `Attempt ${attempt}`} · {state}
        </h4>
      )}
      {item.health_reason && <p className="now-reason">{item.health_reason}.</p>}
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
        <ul className="now-steps">
          {health === "queued" && (
            <li className="now-step now-step-open">
              <span>Waiting for a free builder</span>
              <span className="now-step-time">{preciseDuration(item.in_step_seconds)}</span>
            </li>
          )}
          {health !== "queued" &&
            steps.map((step, index) => (
              <li key={`${step.label}-${index}`} className={step.open ? "now-step now-step-open" : "now-step"}>
                <span>{step.label}</span>
                <span className="now-step-time">{preciseDuration(step.seconds)}</span>
              </li>
            ))}
        </ul>
      )}
      <p className="muted now-numbers">{attemptNumbers(item)}</p>
      {item.program_label && <p className="muted now-numbers">Program: {item.program_label}</p>}
      {job?.last_output && (
        <details className="now-output">
          <summary>Latest output</summary>
          <code>{stripAnsi(job.last_output)}</code>
        </details>
      )}
    </section>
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
        <a className="now-action-link" href={item.pr_url} target="_blank" rel="noreferrer">
          Pull request
        </a>
      )}
      {item.program_id && (
        <a className="now-action-link" href={`#/programs/${item.program_id}`}>
          Program
        </a>
      )}
    </>
  );
  const secondary = (
    <>
      <button type="button" className="now-action-link link-button" aria-expanded={details} onClick={() => setDetails(!details)}>
        {details ? "Hide details" : "Details"}
      </button>
      {item.stuck_task_id && (
        <button type="button" className="now-action" disabled={retrying} onClick={() => void retry()}>
          {retrying ? "Retrying…" : "Retry"}
        </button>
      )}
      {item.stuck_task_id && (
        <a className="now-action" href={`#/inbox/stuck_step/${item.stuck_task_id}`}>
          Decide in Inbox
        </a>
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
    <div className="now-expanded" id={panelId}>
      {phone && <p className="now-status">{statusLine(item)}</p>}
      <AttemptSection item={item} health={health} story={story.data} />
      <div className="now-side-col">
        {story.error && <div className="error-banner" role="alert">{story.error}</div>}
        {item.program_id && <TimeSplit story={story.data} />}
        <CostLine item={item} story={story.data} />
        {jobId ? (
          <FileFeed jobId={jobId} title="File changes" />
        ) : (
          <section className="file-feed" aria-label="File changes">
            <h4>File changes</h4>
            <p className="muted">No file changes yet.</p>
          </section>
        )}
      </div>
      {phone && <PrimaryAction item={item} health={health} onSeeWhy={() => setOpen(true)} panelId={panelId} phone />}
      <div className="now-actions" aria-label={`Actions for ${key}`} role="group">
        {primaryLinks}
        {phone ? (
          <>
            <button type="button" className="now-action" aria-expanded={more} onClick={() => setMore(!more)}>
              {more ? "Fewer actions" : "More actions"}
            </button>
            {more && <div className="now-more">{secondary}</div>}
          </>
        ) : (
          secondary
        )}
      </div>
      {retryError && <div className="error-banner" role="alert">{retryError}</div>}
      {details && item.program_id && (
        <TicketStory programId={item.program_id} workflowId={item.workflow_id} story={story} hideCurrentRun />
      )}
    </div>
  );

  if (phone) {
    return (
      <li className={`now-row now-row-phone now-row-${health}`}>
        <article aria-labelledby={titleId}>
          <button type="button" className="now-phone-head" aria-expanded={open} aria-controls={panelId} onClick={() => setOpen(!open)}>
            <span className="now-row-meta now-row-meta-split">
              {title && <span className="now-key">{key}</span>}
              <HealthBadge health={health} />
            </span>
            <span id={titleId} className="now-title">
              {title || key}
            </span>
            <StageBar stage={stage} health={health} slim />
            <span className="now-phone-foot">
              <span>
                {stage >= 0 ? STAGES[stage] : "Queued"}
                {health === "loop" && item.attempt ? ` · attempt ${item.attempt}` : ""}
                {health === "you" ? " · waiting for you" : ""}
              </span>
              <span className={when.urgent ? "now-urgent" : "muted"}>{preciseDuration(item.in_step_seconds)}</span>
            </span>
          </button>
          {item.paused && !open && <PauseBadge entry={item.paused} own={item.paused.scope === "ticket"} />}
          {expanded}
        </article>
      </li>
    );
  }

  return (
    <li className={`now-row now-row-${health}`}>
      <article aria-labelledby={titleId}>
        <div className="now-row-main">
          <div className="now-row-text">
            <div className="now-row-meta">
              {title && <span className="now-key">{key}</span>}
              <HealthBadge health={health} />
            </div>
            <h3 id={titleId} className="now-title">
              {title || key}
            </h3>
            <p className="now-status">{statusLine(item)}</p>
            {item.paused && <PauseBadge entry={item.paused} own={item.paused.scope === "ticket"} />}
          </div>
          <StageBar stage={stage} health={health} />
          <div className="now-row-side">
            <div className="now-times">
              <div className={when.urgent ? "now-in-step now-urgent" : "now-in-step"}>{when.inStep}</div>
              <div className="now-total">{when.total}</div>
            </div>
            <PrimaryAction item={item} health={health} onSeeWhy={() => setOpen(true)} panelId={panelId} phone={false} />
            <button
              type="button"
              className="now-toggle"
              aria-expanded={open}
              aria-controls={panelId}
              aria-label={`${open ? "Hide" : "Show"} steps for ${key}`}
              onClick={() => setOpen(!open)}
            >
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d={open ? "M6 15l6-6 6 6" : "M6 9l6 6 6-6"} />
              </svg>
            </button>
          </div>
        </div>
        {expanded}
      </article>
    </li>
  );
}

function FinishedList({ rows, heading, today }: { rows: LiveFinished[]; heading: string; today: boolean }) {
  if (!rows.length) return null;
  return (
    <section className="now-finished" aria-label={heading}>
      <h3 className="now-eyebrow">{heading}</h3>
      <ul>
        {rows.map((row) => {
          const good = row.outcome === "merged" || row.outcome === "accepted" || row.outcome === "done";
          const title = ticketTitle(row);
          return (
            <li key={row.workflow_id}>
              <span>
                <strong>{row.jira_issue_key || row.label}</strong>
                {title ? ` · ${title}` : ""}
              </span>
              <span className={good ? "now-finished-ok" : "muted"}>
                {OUTCOME_WORDS[row.outcome] || row.outcome} {today ? clockTime(row.finished_at) : localTime(row.finished_at)}
              </span>
            </li>
          );
        })}
      </ul>
    </section>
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
    <div className={phone ? "now-view now-view-phone" : "now-view"}>
      <section className="now-summary" aria-label="Summary">
        {tiles.map((tile) => (
          <div key={tile.key} className={`now-tile${tile.tone && tile.value ? ` now-tile-${tile.tone}` : ""}`}>
            <div className="now-tile-value">{tile.value}</div>
            <div className="now-tile-label">{tile.label}</div>
          </div>
        ))}
      </section>
      <p className="now-capacity" aria-label="Coding capacity">
        <span>
          <strong>{data.capacity.running}</strong>
          {data.capacity.limit ? ` of ${data.capacity.limit}` : ""} coding jobs running
        </span>
        <span>
          <strong>{data.capacity.queued}</strong> queued
        </span>
        <span>
          <strong>{items.length}</strong> tickets in progress
        </span>
        {paused > 0 && (
          <span>
            <strong>{paused}</strong> paused
          </span>
        )}
      </p>
      {items.length > 0 && (
        <div className="now-filters" role="group" aria-label="Filter tickets">
          {FILTERS.map((f) => (
            <button
              key={f.key}
              type="button"
              className={filter === f.key ? "now-chip now-chip-on" : "now-chip"}
              aria-pressed={filter === f.key}
              onClick={() => setFilter(f.key)}
            >
              {f.label} <span className="now-chip-count">{healths.filter(f.match).length}</span>
            </button>
          ))}
        </div>
      )}
      {!items.length && (
        <div className="now-empty">
          <p>Nothing is being built right now.</p>
          {(data.up_next || []).length > 0 && (
            <section aria-label="Next in line">
              <h3 className="now-eyebrow">Next in line</h3>
              <ul>
                {(data.up_next || []).map((next) => (
                  <li key={`${next.program_id}-${next.jira_issue_key}`}>
                    <strong>{next.jira_issue_key}</strong> · <a href={`#/programs/${next.program_id}`}>{next.program_label}</a>
                  </li>
                ))}
              </ul>
            </section>
          )}
        </div>
      )}
      {items.length > 0 && !visible.length && <p className="muted">No tickets match this filter.</p>}
      <ul className="now-rows" aria-label="Tickets">
        {visible.map((item) => (
          <TicketRow key={item.workflow_id} item={item} phone={phone} onChanged={onChanged} />
        ))}
      </ul>
      <FinishedList rows={today} heading="Finished today" today />
      {!items.length && !today.length && <FinishedList rows={finished.slice(0, 5)} heading="Recently finished" today={false} />}
    </div>
  );
}
