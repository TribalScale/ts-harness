import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { ApiError, apiFetch } from "../api/client";
import type {
  HeldTask,
  ImprovementProposal,
  InboxItem,
  InboxType,
  PauseScope,
  SkillDraftDetail,
  StuckDecision,
} from "../api/types";
import { canManageSkills } from "../auth/session";
import {
  SkillDraftFiles,
  SkillDraftProvenance,
  SkillDraftRevisionDiffs,
} from "./SkillDraftFiles";
import { ActionButton } from "./ActionButton";
import { EmptyPanel } from "../components/EmptyPanel";
import { LoadingState, SkeletonRows } from "../components/LoadingState";
import { PageState } from "../components/PageState";
import { useMediaQuery } from "../layout/useMediaQuery";
import { publishInboxCount } from "../layout/inboxCount";
import { GateReview } from "../programs/GateReview";
import { ProposalDetail } from "../live/ImprovementsPanel";
import { PauseButton } from "../live/PauseControls";
import { AmendWorkOrder } from "../live/AmendWorkOrder";
import { stripAnsi } from "../format/ansi";
import { TakeOverPanel } from "./TakeOverPanel";
import "./inbox.css";
import {
  DECISION_LABEL,
  FILTERS,
  RECOMMENDED_LABEL,
  alternativeDecision,
  cardView,
  groupItems,
  humanStep,
  pullRequestLabel,
  stuckDecisionsOf,
  stuckSummary,
  waitedFor,
  type ArbiterView,
  type CardView,
} from "./inboxModel";

export { stuckSummary } from "./inboxModel";

const HELD_KIND_TEXT: Record<string, string> = {
  revision: "Paused (revision waiting)",
  first_run: "Paused (first coding run waiting)",
  refresh: "Paused (branch refresh waiting)",
  retry: "Paused (retry waiting)",
  queue_start: "Paused (new tickets waiting)",
};

/** A paused ticket, ticket queue, program or all coding: who, when, why, what waits, and Resume. */
function PausedDetail({ item, onChanged }: { item: InboxItem; onChanged: () => void }) {
  const meta = (item.meta || {}) as {
    scope?: PauseScope;
    target_id?: string;
    by?: string;
    at?: string;
    reason?: string;
    label?: string;
    held?: HeldTask[];
    can_resume?: boolean;
  };
  const held = meta.held || [];
  return (
    <div className="detail-sections">
      <section className="detail-card">
        <h3>Paused</h3>
        <p>
          {item.title}. Paused by {meta.by || "someone"}
          {meta.at ? ` at ${new Date(meta.at).toLocaleString()}` : ""}.
        </p>
        {meta.reason && <p className="muted">Reason: {meta.reason}</p>}
        <p className="muted">
          Steps that were already running finish. The next coding run or revision waits here, with its feedback kept,
          and starts where it stopped when you resume.
        </p>
      </section>
      <section className="detail-card">
        <h3>Waiting for the resume</h3>
        {held.length ? (
          <ul>
            {held.map((task) => (
              <li key={task.task_id}>
                {HELD_KIND_TEXT[task.hold.kind || ""] || "Paused"} · <span className="mono">{task.step_name}</span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="muted">Nothing is held yet: the next coding run will wait here.</p>
        )}
      </section>
      {meta.scope === "program" && meta.target_id && (
        <p>
          <a href={`#/programs/${meta.target_id}`}>Open program</a>
        </p>
      )}
      {meta.can_resume && meta.scope ? (
        <PauseButton
          scope={meta.scope}
          targetId={meta.target_id || ""}
          paused
          label={meta.scope === "global" ? "all coding" : meta.label || "it"}
          onChanged={onChanged}
        />
      ) : (
        <p className="muted">Only an admin can resume all coding (System page).</p>
      )}
    </div>
  );
}

function typeLabel(type: InboxType): string {
  if (type === "skill_draft") return "Skill draft";
  if (type === "tool_approval") return "Tool approval";
  if (type === "stuck_step") return "Stuck step";
  if (type === "knowledge_note") return "Knowledge note";
  if (type === "pending_proposal") return "Chat proposal";
  if (type === "improvement_proposal") return "Improvement";
  if (type === "paused") return "Paused";
  return "Workflow gate";
}

const EVIDENCE_KIND: Record<string, string> = {
  failed_run: "a coding run that failed",
  revision_limit: "a ticket that used all its revisions",
  run_limit: "a ticket that reached the limit of coding runs",
  conflicting_feedback: "a reviewer and tests that disagreed",
  disputed_upheld: "a reviewer and tests that disagreed",
};

/** "failed_run: the build broke" -> "From a coding run that failed: the build broke". */
function evidenceExcerpt(excerpt: string): string {
  const match = /^([a-z_]+):\s*(.*)$/s.exec(excerpt.trim());
  if (!match) return excerpt.trim();
  const kind = EVIDENCE_KIND[match[1]] || match[1].replace(/_/g, " ");
  return match[2] ? `From ${kind}: ${match[2]}` : `From ${kind}`;
}

type Evidence = { type?: string; ref?: string; url?: string; excerpt?: string };

/** Where a lesson came from, as links people can follow; ids stay in the details. */
function NoteSources({ evidence }: { evidence: Evidence[] }) {
  const lines: ReactNode[] = [];
  const seen = new Set<string>();
  for (const [index, entry] of evidence.entries()) {
    const type = String(entry.type || "");
    if (type === "drafted_from" && entry.excerpt) {
      lines.push(<li key={`d${index}`}>{evidenceExcerpt(String(entry.excerpt))}</li>);
    }
    const url = String(entry.url || "");
    if (url && /\/pull\/\d+/.test(url) && !seen.has(url)) {
      seen.add(url);
      lines.push(
        <li key={`p${index}`}>
          <a href={url} target="_blank" rel="noreferrer">
            {pullRequestLabel(url)}
          </a>
        </li>,
      );
    }
    if (type === "program" && entry.ref && !seen.has(`program:${entry.ref}`)) {
      seen.add(`program:${entry.ref}`);
      lines.push(
        <li key={`g${index}`}>
          <a href={`#/programs/${encodeURIComponent(String(entry.ref))}`}>Program</a>
        </li>,
      );
    }
    if (type === "workflow" && entry.excerpt && /^[A-Z][A-Z0-9]+-\d+$/.test(String(entry.excerpt))) {
      const key = String(entry.excerpt);
      if (!seen.has(key)) {
        seen.add(key);
        lines.push(<li key={`t${index}`}>Ticket {key}</li>);
      }
    }
  }
  if (!lines.length) return null;
  return (
    <section className="ibx-section" aria-label="Where it came from">
      <h3>Where it came from</h3>
      <ul className="ibx-plain-list">{lines}</ul>
    </section>
  );
}

function KnowledgeNoteReview({ meta }: { meta: Record<string, unknown> | null | undefined }) {
  const note = (meta?.note || {}) as Record<string, unknown>;
  const target = (meta?.target || null) as Record<string, unknown> | null;
  const evidence = (Array.isArray(meta?.evidence) ? meta.evidence : []) as Evidence[];
  return (
    <div className="detail-sections" aria-label="Knowledge note proposal">
      <section className="ibx-lesson">
        <h3>The lesson</h3>
        <p>{String(note.body || note.title || "")}</p>
      </section>
      {note.why ? <p className="muted">{String(note.why)}</p> : null}
      {target && (
        <section className="ibx-section">
          <h3>It replaces this note</h3>
          <p>
            {String(target.title || "")}: {String(target.body || "")}
          </p>
        </section>
      )}
      <NoteSources evidence={evidence} />
    </div>
  );
}

/** A value worth showing, or "" for the empty, null and "Not provided" ones. */
function present(detail: Record<string, unknown> | null, keys: string[]): string {
  if (!detail) return "";
  for (const key of keys) {
    const value = detail[key];
    if (value === undefined || value === null || value === "") continue;
    if (typeof value === "string") return value;
    if (typeof value === "number" || typeof value === "boolean") return String(value);
    return JSON.stringify(value, null, 2);
  }
  return "";
}

function itemRecord(item: InboxItem): Record<string, unknown> {
  return { ...item };
}

function revisionOfValue(detail: Record<string, unknown> | null): string {
  const direct = detail?.revision_of;
  if (direct !== undefined && direct !== null && direct !== "") return String(direct);
  const metadata = detail?.metadata;
  if (!metadata || typeof metadata !== "object") return "";
  const provenance = (metadata as Record<string, unknown>).provenance;
  if (!provenance || typeof provenance !== "object") return "";
  const nested = (provenance as Record<string, unknown>).revision_of;
  return nested !== undefined && nested !== null && nested !== "" ? String(nested) : "";
}

/** What the automatic PRD checks found on the draft this gate approves. */
function PrdChecksCard({ findings }: { findings: string[] }) {
  return (
    <section className="detail-card" aria-label="Draft checks">
      <h3>Draft checks</h3>
      {findings.length === 0 ? (
        <p>The automatic PRD checks found no issues.</p>
      ) : (
        <>
          <p>
            The automatic PRD checks found {findings.length} {findings.length === 1 ? "issue" : "issues"}. They do not
            block approval.
          </p>
          <ul>
            {findings.map((finding) => (
              <li key={finding}>{finding}</li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}

function Badge({ view }: { view: CardView }) {
  return <span className={`ibx-badge ibx-tone-${view.tone}`}>{view.badge}</span>;
}

function TechFacts({ rows }: { rows: [string, ReactNode][] }) {
  const shown = rows.filter(([, value]) => value !== "" && value !== null && value !== undefined);
  if (!shown.length) return null;
  return (
    <dl className="ibx-facts">
      {shown.map(([label, value]) => (
        <div key={label}>
          <dt>{label}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

export function InboxPage({
  selectedType,
  selectedId,
  onSelect,
}: {
  selectedType?: InboxType;
  selectedId?: string;
  onSelect: (type: InboxType, id: string) => void;
}) {
  const [items, setItems] = useState<InboxItem[]>([]);
  const [filter, setFilter] = useState<"all" | InboxType>("all");
  const [moreOpen, setMoreOpen] = useState(false);
  const [listError, setListError] = useState<string | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ title: string; detail: string } | null>(null);
  const [detail, setDetail] = useState<Record<string, unknown> | null>(null);
  const [listLoading, setListLoading] = useState(true);
  const [detailLoading, setDetailLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [guidance, setGuidance] = useState("");
  // A person's show/hide choice for one item; otherwise decisions open expanded, suggestions folded.
  const [detailsToggle, setDetailsToggle] = useState<{ key: string; open: boolean } | null>(null);
  // What a gate's approval (or rejection) carries: a repo for a repo pick, answers, or feedback.
  const [gateReply, setGateReply] = useState("");
  const skillsOk = canManageSkills();
  const phone = useMediaQuery("(max-width: 768px)");
  const autoSelected = useRef(false);
  // Gates decided in this tab: kept out of the list so a lagging refresh cannot offer them again.
  const decided = useRef(new Set<string>());

  async function load() {
    setListError(null);
    setListLoading(true);
    try {
      const data = await apiFetch<{ items: InboxItem[] }>("/admin/inbox");
      setItems((data.items || []).filter((item) => !decided.current.has(item.id)));
    } catch (e: any) {
      setListError(String(e.message || e));
    } finally {
      setListLoading(false);
    }
  }

  useEffect(() => {
    load();
  }, []);

  const visibleItems = useMemo(
    () => items.filter((item) => item.type !== "skill_draft" || skillsOk),
    [items, skillsOk],
  );

  const counts = useMemo(() => {
    const result: Record<string, number> = { all: visibleItems.length };
    for (const f of FILTERS) if (f.key !== "all") result[f.key] = 0;
    for (const item of visibleItems) result[item.type] = (result[item.type] || 0) + 1;
    return result;
  }, [visibleItems]);

  const visible = useMemo(
    () => visibleItems.filter((item) => filter === "all" || item.type === filter),
    [visibleItems, filter],
  );
  const grouped = useMemo(() => groupItems(visible), [visible]);
  const allGrouped = useMemo(() => groupItems(visibleItems), [visibleItems]);
  const ordered = useMemo(() => [...grouped.now, ...grouped.later], [grouped]);

  useEffect(() => {
    if (!listLoading && !listError) publishInboxCount(allGrouped.now.length);
  }, [allGrouped, listLoading, listError]);

  const selectedItem = useMemo(
    () => visibleItems.find((i) => i.type === selectedType && i.id === selectedId),
    [selectedId, selectedType, visibleItems],
  );
  const selectedView = selectedItem ? cardView(selectedItem) : null;
  const itemKey = `${selectedType}:${selectedId}`;
  const detailsOpen =
    detailsToggle?.key === itemKey ? detailsToggle.open : selectedView ? selectedView.group === "now" : true;
  const setDetailsOpen = (next: (open: boolean) => boolean) => setDetailsToggle({ key: itemKey, open: next(detailsOpen) });

  async function loadDetail(item = selectedItem) {
    if (!item) return;
    setDetailError(null);
    setDetailLoading(item.type === "skill_draft" || item.type === "tool_approval");
    try {
      if (item.type === "skill_draft") {
        setDetail(await apiFetch<Record<string, unknown>>(`/admin/skills/drafts/${encodeURIComponent(item.id)}`));
      } else if (item.type === "tool_approval") {
        setDetail(await apiFetch<Record<string, unknown>>(`/admin/approvals/${encodeURIComponent(item.id)}`));
      } else {
        setDetail(item.meta || itemRecord(item));
      }
    } catch (e: any) {
      setDetail(null);
      setDetailError(String(e.message || e));
    } finally {
      setDetailLoading(false);
    }
  }

  useEffect(() => {
    setGuidance("");
    setGateReply("");
  }, [selectedType, selectedId]);


  useEffect(() => {
    if (!selectedType || !selectedId || !selectedItem) {
      setDetail(null);
      setDetailError(null);
      setDetailLoading(false);
      return;
    }
    void loadDetail(selectedItem);
  }, [selectedType, selectedId, selectedItem]);

  // Wide screens show both panes at once, so seeding the most urgent item avoids an empty
  // detail pane. On a phone the detail is its own screen: auto-selecting there would
  // immediately reopen whatever the person just went back from.
  useEffect(() => {
    if (phone || autoSelected.current || selectedId || !ordered[0]) return;
    autoSelected.current = true;
    onSelect(ordered[0].type, ordered[0].id);
  }, [ordered, selectedId, onSelect, phone]);

  async function actNote(status: "active" | "rejected") {
    const note = (detail?.note || selectedItem?.meta?.note || {}) as { id?: string; version?: number };
    const id = String(note.id || selectedId || "");
    if (!id) return;
    setBusy(true);
    try {
      await apiFetch(`/admin/notes/${encodeURIComponent(id)}/status`, {
        method: "POST",
        body: JSON.stringify({
          status,
          expected_version: note.version,
          reason: status === "rejected" ? "rejected from inbox" : "",
        }),
      });
      await load();
      setDetail(null);
    } catch (e: unknown) {
      if (e instanceof ApiError && e.status === 409) {
        setDetailError("Changed by someone else. Reload the inbox.");
      } else {
        setDetailError(e instanceof Error ? e.message : String(e));
      }
    } finally {
      setBusy(false);
    }
  }

  async function actSkill(approve: boolean) {
    if (!selectedId) return;
    setBusy(true);
    try {
      const path = approve ? "approve" : "reject";
      await apiFetch(`/admin/skills/drafts/${encodeURIComponent(selectedId)}/${path}`, {
        method: "POST",
        body: JSON.stringify({ reason: approve ? "" : "rejected from inbox" }),
      });
      await load();
      setDetail(null);
    } catch (e: any) {
      setDetailError(String(e.message || e));
    } finally {
      setBusy(false);
    }
  }

  async function actTool(approved: boolean) {
    if (!selectedId) return;
    setBusy(true);
    setNotice(null);
    try {
      const result = await apiFetch<{ resume?: { status: string; error?: string } }>(
        `/admin/approvals/${encodeURIComponent(selectedId)}/decide`,
        { method: "POST", body: JSON.stringify({ approved }) },
      );
      if (result?.resume?.status === "failed") {
        setNotice({
          title: "Workflow stage did not resume",
          detail: `${approved ? "Approved" : "Rejected"}, but the workflow stage did not resume: ${
            result.resume.error || "unknown error"
          }`,
        });
      }
      await load();
      setDetail(null);
    } catch (e: any) {
      if (e instanceof ApiError && e.status === 409) {
        setNotice({ title: "Already decided", detail: `Someone already decided this request (${e.message}).` });
        await load();
        setDetail(null);
      } else {
        setDetailError(String(e.message || e));
      }
    } finally {
      setBusy(false);
    }
  }

  async function actProposal() {
    const sessionId = String(selectedItem?.meta?.session_id || "");
    if (!sessionId) return;
    setBusy(true);
    setNotice(null);
    try {
      await apiFetch("/admin/proposals/cancel", { method: "POST", body: JSON.stringify({ session_id: sessionId }) });
      setNotice({ title: "Proposal cancelled", detail: "A yes in that conversation will not start it now." });
      await load();
      setDetail(null);
    } catch (e: any) {
      setDetailError(String(e.message || e));
    } finally {
      setBusy(false);
    }
  }

  async function actImprovement(action: "approve" | "reject") {
    const proposal = selectedItem?.meta?.proposal as ImprovementProposal | undefined;
    if (!proposal) return;
    setBusy(true);
    setNotice(null);
    try {
      const result = await apiFetch<ImprovementProposal>(
        `/admin/improvements/${encodeURIComponent(String(proposal.id))}/decision`,
        { method: "POST", body: JSON.stringify({ action, reason: action === "reject" ? "rejected from inbox" : "" }) },
      );
      if (action === "approve") {
        setNotice({
          title: "Proposal promoted",
          detail: result?.promotion?.pr_url
            ? `Pull request opened (not merged): ${result.promotion.pr_url}`
            : `Apply the change by hand: ${result?.promotion?.reason || "see the proposal"}`,
        });
      }
      await load();
      setDetail(null);
    } catch (e: unknown) {
      if (e instanceof ApiError && e.status === 409) {
        setDetailError("Changed meanwhile. Reload the inbox.");
      } else {
        setDetailError(e instanceof Error ? e.message : String(e));
      }
    } finally {
      setBusy(false);
    }
  }

  async function actGate(approve: boolean) {
    const taskId = String(detail?.task_id || selectedId || "");
    if (!taskId || decided.current.has(taskId)) return;
    setBusy(true);
    setNotice(null);
    try {
      const result = await apiFetch<{ status?: string; approval_status?: string }>(
        approve ? "/admin/workflows/approve" : "/admin/workflows/reject",
        { method: "POST", body: JSON.stringify({ id: taskId, ...(gateReply.trim() ? { comments: gateReply.trim() } : {}) }) },
      );
      // Hide it at once: a refresh can still list it for a moment while the next step starts,
      // and a second click must not approve it again.
      decided.current.add(taskId);
      setItems((current) => current.filter((item) => item.id !== taskId));
      if (result?.status === "already_decided") {
        setNotice({ title: "Already decided", detail: `This gate was already ${result.approval_status || "decided"}.` });
      }
      await load();
      setDetail(null);
    } catch (e: any) {
      setDetailError(String(e.message || e));
    } finally {
      setBusy(false);
    }
  }

  async function actStuck(action: StuckDecision, guidanceText?: string) {
    const meta = detail || selectedItem?.meta || {};
    const workflowId = String(meta.workflow_id || "");
    const taskId = String(meta.task_id || selectedId || "");
    if (!workflowId || !taskId) return;
    setBusy(true);
    setNotice(null);
    try {
      await apiFetch("/admin/workflows/decide", {
        method: "POST",
        body: JSON.stringify({
          workflow_id: workflowId,
          task_id: taskId,
          action,
          ...(guidanceText !== undefined
            ? { guidance: guidanceText.trim() }
            : action === "revise" || action === "retry"
              ? { guidance: guidance.trim() }
              : {}),
        }),
      });
      await load();
      setDetail(null);
    } catch (e: any) {
      if (e instanceof ApiError && e.status === 409) {
        setNotice({ title: "Already decided", detail: String(e.message || e) });
        await load();
        setDetail(null);
      } else {
        setDetailError(String(e.message || e));
      }
    } finally {
      setBusy(false);
    }
  }

  // ---- Stuck steps: what happened, our recommendation, the decision and the evidence ----

  function stuckPlan(meta: Record<string, unknown>) {
    const decisions = stuckDecisionsOf(meta);
    const arbiter = (meta.arbiter || null) as ArbiterView | null;
    const rec = arbiter?.recommendation || null;
    const recAction = rec && decisions.includes(rec.action as StuckDecision) ? (rec.action as StuckDecision) : null;
    let primary: StuckDecision | null;
    let secondary: StuckDecision | null;
    if (recAction) {
      primary = recAction;
      secondary = alternativeDecision(recAction, decisions);
    } else {
      primary = (["revise", "retry", "accept"] as StuckDecision[]).find((d) => decisions.includes(d)) || null;
      secondary = primary === "accept" ? null : decisions.includes("accept") ? "accept" : null;
    }
    const destructive: StuckDecision | null = decisions.includes("stop") && primary !== "stop" ? "stop" : null;
    const used = new Set([primary, secondary, destructive]);
    const others = decisions.filter((d) => !used.has(d));
    return { decisions, arbiter, rec, recAction, primary, secondary, destructive, others };
  }

  function applyPrimary(plan: ReturnType<typeof stuckPlan>) {
    if (!plan.primary) return;
    if (plan.recAction && plan.primary === plan.recAction) {
      const note = guidance.trim();
      const text = [plan.rec?.guidance || "", note].filter(Boolean).join("\n\n");
      void actStuck(plan.primary, text);
      return;
    }
    void actStuck(plan.primary);
  }

  function stuckButtons(plan: ReturnType<typeof stuckPlan>) {
    return (
      <div className="ibx-decision-buttons">
        {plan.primary && (
          <ActionButton variant="primary" busy={busy} onClick={() => applyPrimary(plan)}>
            {plan.recAction ? RECOMMENDED_LABEL[plan.primary] : DECISION_LABEL[plan.primary]}
          </ActionButton>
        )}
        {plan.secondary && (
          <ActionButton variant="secondary" busy={busy} onClick={() => void actStuck(plan.secondary as StuckDecision)}>
            {DECISION_LABEL[plan.secondary]}
          </ActionButton>
        )}
        {plan.destructive && (
          <ActionButton variant="danger" busy={busy} onClick={() => void actStuck("stop")}>
            {DECISION_LABEL.stop}
          </ActionButton>
        )}
      </div>
    );
  }

  function stuckHeadline(meta: Record<string, unknown>) {
    const plan = stuckPlan(meta);
    const codingRun = plan.decisions.includes("revise");
    const step = humanStep(String(meta.step_name || ""));
    const workOrder = String(meta.work_order || "");
    const arbiter = plan.arbiter;
    const summary = codingRun
      ? stuckSummary(String(meta.reason || ""), workOrder, step)
      : `The ${step ? step.toLowerCase() : "step"} step stopped after its automatic retries. Retry runs it again, with your note if you add one; accept continues with its last output as it is; stop ends it.`;
    const diagnosis = arbiter?.current ? stripAnsi(String(arbiter.reason || "")) : "";
    return { summary, diagnosis };
  }

  function renderStuckBody(meta: Record<string, unknown>) {
    const plan = stuckPlan(meta);
    const codingRun = plan.decisions.includes("revise");
    const prUrl = typeof meta.pr_url === "string" ? meta.pr_url : "";
    const programId = typeof meta.program_id === "string" ? meta.program_id : "";
    const ticketUrl = typeof meta.ticket_url === "string" ? meta.ticket_url : "";
    const ticketKey = String(meta.ticket_key || "");
    const workflowId = typeof meta.workflow_id === "string" ? meta.workflow_id : "";
    // The error is what stopped the step; the feedback is the last attempt's own summary or QA's
    // findings. Showing the feedback as the reason sent people after the wrong problem.
    const error = stripAnsi(String(meta.error || "")).trim();
    const feedback = stripAnsi(String(meta.feedback || "")).trim();
    const reason = error || feedback || "No reason recorded.";
    const arbiter = plan.arbiter;
    const recText = plan.rec
      ? String(plan.rec.guidance || "").trim() ||
        `We recommend “${DECISION_LABEL[plan.rec.action as StuckDecision] || humanStep(plan.rec.action)}”.`
      : "";
    const canNote = plan.decisions.includes("revise") || plan.decisions.includes("retry");
    const actionsTried = (arbiter?.actions || []).filter((a) => a && a.action);
    return (
      <>
        <section
          className={plan.rec ? "ibx-decide ibx-decide-rec" : "ibx-decide"}
          aria-label={plan.rec ? "Our recommendation" : "Your decision"}
        >
          <h3 className="ibx-decide-title">
            {plan.rec && (
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M9 18h6" />
                <path d="M10 22h4" />
                <path d="M12 2a7 7 0 0 0-4 12.7V17h8v-2.3A7 7 0 0 0 12 2z" />
              </svg>
            )}
            {plan.rec ? "Our recommendation" : "What would you like to do?"}
          </h3>
          {recText && <p className="ibx-rec-text">{recText}</p>}
          {arbiter?.question && (
            <p>
              <strong>Question:</strong> {arbiter.question}
            </p>
          )}
          {canNote && (
            <label className="ibx-note">
              <span>Add a note for the next attempt (optional)</span>
              <textarea
                rows={2}
                value={guidance}
                onChange={(event) => setGuidance(event.target.value)}
                placeholder="What should the next attempt do differently?"
              />
            </label>
          )}
          {!phone && stuckButtons(plan)}
        </section>

        <div className="ibx-links">
          <button
            type="button"
            className="ibx-details-toggle"
            aria-expanded={detailsOpen}
            aria-controls="ibx-details"
            onClick={() => setDetailsOpen((open) => !open)}
          >
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d={detailsOpen ? "M6 15l6-6 6 6" : "M6 9l6 6 6-6"} />
            </svg>
            {detailsOpen ? "Hide details" : "Show details"}
          </button>
          {prUrl && (
            <a href={prUrl} target="_blank" rel="noreferrer">
              Pull request
            </a>
          )}
          {ticketUrl && (
            <a href={ticketUrl} target="_blank" rel="noreferrer">
              Open ticket
            </a>
          )}
          {programId && <a href={`#/programs/${programId}`}>Program</a>}
        </div>

        <div className="ibx-other" role="group" aria-label="Other actions">
          <span className="ibx-other-label">Other actions:</span>
          {plan.others.map((decision) => (
            <ActionButton key={decision} variant="secondary" size="sm" busy={busy} onClick={() => void actStuck(decision)}>
              {DECISION_LABEL[decision]}
            </ActionButton>
          ))}
          {workflowId && codingRun && (
            <AmendWorkOrder workflowId={workflowId} label={ticketKey || String(meta.work_order || "this ticket")} onDone={() => void load()} />
          )}
          {workflowId && <PauseButton scope="ticket" targetId={workflowId} paused={false} label="this ticket" onChanged={() => void load()} />}
        </div>

        {workflowId && (
          <TakeOverPanel
            workflowId={workflowId}
            taskId={typeof meta.task_id === "string" ? meta.task_id : undefined}
            title="Work on this locally"
            hint="The branch, commands and findings to carry on with this on your own computer."
            note="You need access to this repository"
          />
        )}

        {detailsOpen && (
          <div className="ibx-details" id="ibx-details">
            <section className="ibx-section">
              <h3>Why it is stuck</h3>
              <p className="ibx-prewrap">{reason}</p>
            </section>
            {error && feedback && feedback !== error && (
              <section className="ibx-section">
                <h3>Last attempt</h3>
                <p className="ibx-prewrap">{feedback}</p>
              </section>
            )}
            {arbiter && (
              <section className="ibx-section" aria-label="Automatic review of the stop">
                <h3>What the automatic review found</h3>
                {(arbiter.why || arbiter.reason) && <p>{stripAnsi(String(arbiter.why || arbiter.reason))}</p>}
                {arbiter.why && arbiter.reason && arbiter.why !== arbiter.reason && (
                  <p className="muted">{stripAnsi(String(arbiter.reason))}</p>
                )}
                {actionsTried.length > 0 && (
                  <>
                    <h4>Attempts</h4>
                    <ol className="ibx-attempts">
                      {actionsTried.map((a, index) => (
                        <li key={index}>
                          {a.at && <span className="muted">{new Date(a.at).toLocaleString()}</span>}
                          <span>
                            {DECISION_LABEL[a.action as StuckDecision] || humanStep(a.action)}
                            {a.reason ? `: ${a.reason}` : ""}
                          </span>
                        </li>
                      ))}
                    </ol>
                  </>
                )}
              </section>
            )}
            <section className="ibx-section">
              <h3>Technical details</h3>
              <TechFacts
                rows={[
                  ["Work order", String(meta.work_order || "")],
                  ["Step", String(meta.step_name || "")],
                  [
                    "Pull request",
                    prUrl ? (
                      <a href={prUrl} target="_blank" rel="noreferrer">
                        {pullRequestLabel(prUrl, ticketKey)}
                      </a>
                    ) : (
                      ""
                    ),
                  ],
                  ["Stop reason", String(meta.reason || "")],
                  ["Workflow", workflowId ? <span className="mono">{workflowId}</span> : ""],
                  ["Task", meta.task_id ? <span className="mono">{String(meta.task_id)}</span> : ""],
                ]}
              />
            </section>
            <details className="detail-raw">
              <summary>Raw metadata</summary>
              <pre className="mono">{JSON.stringify(meta, null, 2)}</pre>
            </details>
          </div>
        )}
      </>
    );
  }

  // ---- Every other type: the existing review panels, without empty template rows ----

  function renderOtherBody(type: InboxType) {
    if (type === "paused" && selectedItem) return <PausedDetail item={selectedItem} onChanged={() => void load()} />;
    if (type === "improvement_proposal" && selectedItem?.meta?.proposal)
      return <ProposalDetail proposal={selectedItem.meta.proposal as ImprovementProposal} />;
    const fallbackDetail = selectedItem ? itemRecord(selectedItem) : null;
    const raw = detail || selectedItem?.meta || fallbackDetail || {};
    const timestampDetail = detail || selectedItem?.meta || fallbackDetail;
    const programId =
      typeof detail?.program_id === "string" || typeof detail?.program_id === "number" ? String(detail.program_id) : "";
    const summary = present(detail, ["summary", "title", "content", "description"]);
    const actor = present(detail, ["requester", "actor", "agent_id", "owner"]);
    const command = type === "tool_approval" || type === "skill_draft" ? present(detail, ["command", "tool", "name"]) : "";
    const when = present(timestampDetail, ["created_at", "updated_at", "submitted_at"]);
    const revisionOf = type === "skill_draft" ? revisionOfValue(detail) : "";
    const gateTaskId =
      type === "workflow_gate" ? String(detail?.task_id || selectedItem?.meta?.task_id || selectedId || "") : "";
    const note = type === "knowledge_note" ? ((detail?.note || selectedItem?.meta?.note || {}) as Record<string, unknown>) : null;

    return (
      <div className="detail-sections">
        {type !== "knowledge_note" && summary && summary !== selectedItem?.title && (
          <section className="detail-card">
            <h3>Summary</h3>
            <p>{summary}</p>
          </section>
        )}
        {type !== "knowledge_note" && actor && (
          <section className="detail-card">
            <h3>Asked by</h3>
            <p>{actor}</p>
          </section>
        )}
        {command && (
          <section className="detail-card">
            <h3>Command</h3>
            <p className="mono">{command}</p>
          </section>
        )}
        {type === "tool_approval" && detail?.workflow_id ? (
          <section className="detail-card">
            <h3>Workflow</h3>
            <p>When you decide, the waiting workflow step carries on.</p>
          </section>
        ) : null}
        {type === "workflow_gate" && gateTaskId && (
          <div className="detail-card">
            <GateReview taskId={gateTaskId} />
          </div>
        )}
        {type === "workflow_gate" && (
          <GateReplyCard
            reply={(selectedItem?.meta?.reply || detail?.reply) as GateReply | undefined}
            value={gateReply}
            onChange={setGateReply}
          />
        )}
        {type === "workflow_gate" && Array.isArray(detail?.prd_checks) && (
          <PrdChecksCard findings={(detail?.prd_checks as unknown[]).map(String)} />
        )}
        {type === "workflow_gate" && programId && (
          <p>
            <a href={`#/programs/${programId}`}>Open program</a>
          </p>
        )}
        {type === "skill_draft" && detail && <SkillDraftProvenance detail={detail as SkillDraftDetail} />}
        {type === "skill_draft" && detail && selectedId && (
          <SkillDraftFiles skillId={selectedId} detail={detail as SkillDraftDetail} />
        )}
        {type === "skill_draft" && revisionOf && (
          <SkillDraftRevisionDiffs detail={(detail || {}) as SkillDraftDetail} revisionOf={revisionOf} />
        )}
        {type === "knowledge_note" && (
          <KnowledgeNoteReview meta={(detail || selectedItem?.meta) as Record<string, unknown>} />
        )}
        {type === "pending_proposal" && (
          <p>
            This offer is waiting for a yes or no in {String(selectedItem?.meta?.source || "chat")}. Cancel it so a later
            yes there cannot start it, or answer it in the conversation. In the chat, <code>/cancel</code> does the same.
          </p>
        )}
        <div className="ibx-links">
          <button
            type="button"
            className="ibx-details-toggle"
            aria-expanded={detailsOpen}
            aria-controls="ibx-details"
            onClick={() => setDetailsOpen((open) => !open)}
          >
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d={detailsOpen ? "M6 15l6-6 6 6" : "M6 9l6 6 6-6"} />
            </svg>
            {detailsOpen ? "Hide details" : "Show details"}
          </button>
        </div>
        {detailsOpen && (
          <div className="ibx-details" id="ibx-details">
            <TechFacts
              rows={[
                ["Kind", typeLabel(type)],
                [
                  "Note",
                  note ? [note.scope, note.proposal_action, note.kind].filter(Boolean).map(String).join(" · ") : "",
                ],
                ["Step", type === "workflow_gate" ? present(detail, ["step_name"]) : ""],
                ["Received", when],
                ["Workflow", detail?.workflow_id ? <span className="mono">{String(detail.workflow_id)}</span> : ""],
                ["Id", selectedId ? <span className="mono">{selectedId}</span> : ""],
              ]}
            />
            {type === "knowledge_note" && Array.isArray((detail || selectedItem?.meta)?.evidence) && (
              <section className="ibx-section">
                <h3>Evidence</h3>
                <ul className="ibx-plain-list">
                  {(((detail || selectedItem?.meta)?.evidence || []) as Evidence[]).map((entry, index) => (
                    <li key={index}>
                      {String(entry.type || "evidence")}
                      {entry.ref ? <span className="mono"> {String(entry.ref)}</span> : null}
                      {entry.url ? (
                        <>
                          {" "}
                          <a href={String(entry.url)} target="_blank" rel="noreferrer">
                            {pullRequestLabel(String(entry.url))}
                          </a>
                        </>
                      ) : null}
                      {entry.excerpt ? ` ${String(entry.excerpt)}` : ""}
                    </li>
                  ))}
                </ul>
              </section>
            )}
            <details className="detail-raw">
              <summary>Raw metadata</summary>
              <pre className="mono">{JSON.stringify(raw, null, 2)}</pre>
            </details>
          </div>
        )}
      </div>
    );
  }

  function noteButtons() {
    const note = (detail?.note || selectedItem?.meta?.note || {}) as { id?: string };
    const id = String(note.id || selectedId || "");
    return (
      <>
        <ActionButton variant="primary" busy={busy} onClick={() => void actNote("active")}>
          Use this lesson
        </ActionButton>
        <a className="ibx-button-link" href={`#/memory/${encodeURIComponent(id)}`}>
          Edit first
        </a>
        <ActionButton variant="ghost" busy={busy} onClick={() => void actNote("rejected")}>
          Dismiss
        </ActionButton>
      </>
    );
  }

  /** The decision buttons for every type but stuck steps (which keep theirs by the recommendation). */
  function renderActions(type: InboxType) {
    if (type === "skill_draft" && !skillsOk) return null;
    if (!detail && type !== "workflow_gate" && type !== "pending_proposal" && type !== "knowledge_note") return null;
    if (type === "paused") return null;
    return (
      <>
        {type === "skill_draft" && (
          <>
            <ActionButton variant="primary" busy={busy} onClick={() => void actSkill(true)}>
              Approve
            </ActionButton>
            <ActionButton variant="danger" busy={busy} onClick={() => void actSkill(false)}>
              Reject
            </ActionButton>
          </>
        )}
        {type === "tool_approval" && (
          <>
            <ActionButton variant="primary" busy={busy} onClick={() => void actTool(true)}>
              Approve
            </ActionButton>
            <ActionButton variant="danger" busy={busy} onClick={() => void actTool(false)}>
              Reject
            </ActionButton>
          </>
        )}
        {type === "knowledge_note" && noteButtons()}
        {type === "improvement_proposal" && (
          <>
            {(selectedItem?.meta?.proposal as ImprovementProposal | undefined)?.type !== "needs_design" && (
              <ActionButton variant="primary" busy={busy} onClick={() => void actImprovement("approve")}>
                Approve
              </ActionButton>
            )}
            <ActionButton variant="danger" busy={busy} onClick={() => void actImprovement("reject")}>
              {(selectedItem?.meta?.proposal as ImprovementProposal | undefined)?.type === "needs_design" ? "Dismiss" : "Reject"}
            </ActionButton>
          </>
        )}
        {type === "pending_proposal" && (
          <ActionButton variant="danger" busy={busy} onClick={() => void actProposal()}>
            Cancel proposal
          </ActionButton>
        )}
        {type === "workflow_gate" && (
          <>
            <ActionButton variant="primary" busy={busy} onClick={() => void actGate(true)}>
              Approve
            </ActionButton>
            <ActionButton variant="danger" busy={busy} onClick={() => void actGate(false)}>
              Reject
            </ActionButton>
          </>
        )}
      </>
    );
  }

  // ---- List ----

  const filters = FILTERS.filter((f) => f.key !== "skill_draft" || skillsOk);
  const shownChips = filters.filter((f) => f.key === "all" || counts[f.key] > 0 || f.key === filter);
  const moreChips = filters.filter((f) => f.key !== "all" && counts[f.key] === 0 && f.key !== filter);

  function chip(f: { key: "all" | InboxType; label: string }) {
    const empty = f.key !== "all" && counts[f.key] === 0;
    return (
      <button
        key={f.key}
        type="button"
        aria-pressed={filter === f.key}
        className={`ibx-chip${filter === f.key ? " active" : ""}${empty ? " empty" : ""}`}
        onClick={() => setFilter(f.key)}
      >
        {f.label} <span className="ibx-chip-count">{counts[f.key]}</span>
      </button>
    );
  }

  function card(item: InboxItem) {
    const view = cardView(item);
    const selected = selectedType === item.type && selectedId === item.id;
    const waited = waitedFor(view);
    return (
      <li key={`${item.type}:${item.id}`}>
        <button
          type="button"
          className={`ibx-card${selected ? " selected" : ""}`}
          aria-current={selected ? "true" : undefined}
          title={view.title}
          onClick={() => onSelect(item.type, item.id)}
        >
          <span className="ibx-card-top">
            <span className="ibx-key">{view.key}</span>
            <Badge view={view} />
          </span>
          <span className="ibx-card-title">{view.title}</span>
          {view.group === "now" && <span className="ibx-card-line">{view.headline}</span>}
          {waited && <span className="ibx-card-waited">{waited}</span>}
        </button>
      </li>
    );
  }

  const needCount = allGrouped.now.length;
  const suggestionCount = allGrouped.later.length;
  const summaryLine =
    needCount || suggestionCount
      ? [
          needCount ? `${needCount} ${needCount === 1 ? "thing needs" : "things need"} you` : "Nothing needs you now",
          suggestionCount ? `${suggestionCount} ${suggestionCount === 1 ? "suggestion" : "suggestions"}` : "",
        ]
          .filter(Boolean)
          .join(" · ")
      : "";

  const list = (
    <section className="ibx-list" aria-label="Inbox items">
      <div className="ibx-list-head">
        <h1>Inbox</h1>
        {summaryLine && <p className="ibx-subtle">{summaryLine}</p>}
      </div>
      <div className="ibx-chips" role="group" aria-label="Filter by type">
        {shownChips.map(chip)}
        {moreChips.length > 0 && (
          <button
            type="button"
            className="ibx-chip ibx-more"
            aria-expanded={moreOpen}
            aria-controls="ibx-more-chips"
            onClick={() => setMoreOpen((open) => !open)}
          >
            {moreOpen ? "Fewer" : `More (${moreChips.length})`}
          </button>
        )}
        <button
          type="button"
          className="ibx-refresh"
          aria-label="Refresh"
          title="Refresh"
          disabled={listLoading && items.length > 0}
          onClick={() => void load()}
        >
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d="M21 12a9 9 0 1 1-3-6.7" />
            <path d="M21 3v6h-6" />
          </svg>
        </button>
      </div>
      {moreOpen && moreChips.length > 0 && (
        <div className="ibx-chips" id="ibx-more-chips" role="group" aria-label="More types">
          {moreChips.map(chip)}
        </div>
      )}
      {notice && <PageState kind="error" title={notice.title} detail={notice.detail} />}
      {listError && items.length > 0 && (
        <PageState kind="stale" title="Inbox may be stale" detail={listError} onRetry={() => void load()} />
      )}
      {listLoading && items.length === 0 ? (
        <SkeletonRows label="Loading inbox" rows={4} rowHeight={72} />
      ) : listError && items.length === 0 ? (
        <PageState kind="error" title="Could not load inbox" detail={listError} onRetry={() => void load()} />
      ) : visible.length === 0 ? (
        <EmptyPanel compact title="Nothing here right now." description="New decisions and suggestions show up here." />
      ) : (
        <>
          {grouped.now.length > 0 && (
            <div className="ibx-group">
              <h2 id="ibx-now">Needs you now</h2>
              <ul aria-labelledby="ibx-now">{grouped.now.map(card)}</ul>
            </div>
          )}
          {grouped.later.length > 0 && (
            <div className="ibx-group">
              <h2 id="ibx-later">Suggestions · no rush</h2>
              <ul aria-labelledby="ibx-later">{grouped.later.map(card)}</ul>
            </div>
          )}
        </>
      )}
    </section>
  );

  // ---- Detail ----

  function renderDetail() {
    if (!selectedType || !selectedId) {
      return <PageState kind="empty" title="Select an item" detail="Choose something from the list to review it." />;
    }
    if ((!selectedItem || !selectedView) && listLoading) {
      return <LoadingState label="Loading item" />;
    }
    if (!selectedItem || !selectedView) {
      return <PageState kind="empty" title="Item unavailable" detail="This item is not available for your current role." />;
    }
    const type = selectedType;
    const meta = (detail || selectedItem.meta || {}) as Record<string, unknown>;
    const waited = waitedFor(selectedView);
    const stuck = type === "stuck_step";
    const headline = stuck ? stuckHeadline(meta) : null;
    const actions = stuck ? null : renderActions(type);
    const plan = stuck ? stuckPlan(meta) : null;
    const summaryText = stuck
      ? headline?.summary
      : type === "knowledge_note"
        ? "If you use it, the coding agent reads this lesson on future tickets."
        : "";
    const actionsOnTop = !phone && type === "knowledge_note";
    const footer = phone
      ? stuck && plan
        ? stuckButtons(plan)
        : actions
      : actionsOnTop
        ? null
        : actions;
    return (
      <section className={`ibx-detail${phone ? " ibx-detail-phone" : ""}`} aria-label={`${typeLabel(type)} detail`}>
        {phone && (
          <header className="ibx-phone-head">
            <button type="button" className="ibx-back" aria-label="Back to Inbox" onClick={() => onSelect(type, "")}>
              <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M15 18l-6-6 6-6" />
              </svg>
            </button>
            <span className="ibx-key">{selectedView.key}</span>
            <Badge view={selectedView} />
          </header>
        )}
        <div className="ibx-detail-body">
          <div className="ibx-detail-card">
            {!phone && (
              <div className="ibx-detail-meta">
                <span className="ibx-key">{selectedView.key}</span>
                <Badge view={selectedView} />
                {waited && <span className="ibx-waited">{waited}</span>}
              </div>
            )}
            <h2 className="ibx-detail-title">{selectedView.title}</h2>
            <div className="ibx-what">
              <h3>{selectedView.headline}</h3>
              {summaryText && <p>{summaryText}</p>}
              {headline?.diagnosis && <p>{headline.diagnosis}</p>}
              {phone && waited && <p className="ibx-waited">{waited}</p>}
            </div>
            {actionsOnTop && actions && <div className="ibx-top-actions">{actions}</div>}
            {detailLoading ? (
              <PageState kind="loading" title="Loading item detail" />
            ) : detailError ? (
              <PageState
                kind="error"
                title="Could not load item detail"
                detail={detailError}
                onRetry={() => void loadDetail()}
              />
            ) : stuck ? (
              renderStuckBody(meta)
            ) : (
              renderOtherBody(type)
            )}
          </div>
        </div>
        {footer && (
          <footer className={`detail-actions${phone ? " ibx-pinned" : ""}`} aria-label="Item actions">
            {footer}
          </footer>
        )}
      </section>
    );
  }

  if (phone) {
    return <div className="ibx ibx-phone">{selectedId ? renderDetail() : list}</div>;
  }
  return (
    <div className="ibx">
      {list}
      <div className="ibx-detail-col" aria-label="Selected item" role="region">
        {renderDetail()}
      </div>
    </div>
  );
}

type GateReply = { kind?: string; options?: { id: string; default_branch?: string }[] };

/** The answer a gate's decision carries: Approve sends it as the reply, Reject as the feedback. */
export function GateReplyCard({
  reply,
  value,
  onChange,
}: {
  reply?: GateReply;
  value: string;
  onChange: (value: string) => void;
}) {
  const kind = reply?.kind || "";
  const options = reply?.options || [];
  if (kind === "repo") {
    return (
      <section className="detail-card">
        <label className="stuck-guidance">
          <h3>Repository</h3>
          <p className="muted">Pick the repository this is for, then Approve.</p>
          {options.length > 0 && (
            <select aria-label="Repository" value={value} onChange={(event) => onChange(event.target.value)}>
              <option value="">Choose a repository</option>
              {options.map((option) => (
                <option key={option.id} value={option.id}>
                  {option.id}
                  {option.default_branch ? ` (${option.default_branch})` : ""}
                </option>
              ))}
            </select>
          )}
          {options.length === 0 && (
            <input
              aria-label="Repository"
              value={value}
              placeholder="owner/repo"
              onChange={(event) => onChange(event.target.value)}
            />
          )}
        </label>
      </section>
    );
  }
  return (
    <section className="detail-card">
      <label className="stuck-guidance">
        <h3>{kind === "answer" ? "Your answers" : "Reply (optional)"}</h3>
        <p className="muted">
          {kind === "answer"
            ? "Answer the questions above, then Approve to start the draft."
            : "Sent with Approve as your reply, or with Reject as the feedback for the revision."}
        </p>
        <textarea
          aria-label={kind === "answer" ? "Your answers" : "Reply"}
          rows={4}
          value={value}
          onChange={(event) => onChange(event.target.value)}
        />
      </label>
    </section>
  );
}
