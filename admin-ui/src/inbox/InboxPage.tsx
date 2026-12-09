import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import * as stylex from "@stylexjs/stylex";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { Collapsible } from "@astryxdesign/core/Collapsible";
import { Divider } from "@astryxdesign/core/Divider";
import { Field } from "@astryxdesign/core/Field";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { IconButton } from "@astryxdesign/core/IconButton";
import { Link } from "@astryxdesign/core/Link";
import { MetadataList, MetadataListItem } from "@astryxdesign/core/MetadataList";
import { Text } from "@astryxdesign/core/Text";
import { TextArea } from "@astryxdesign/core/TextArea";
import { TextInput } from "@astryxdesign/core/TextInput";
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
import { ChevronDown, ChevronLeft, ChevronUp, Lightbulb, RotateCw } from "lucide-react";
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
import { ChipButton, FilterChip } from "../components/FilterChip";
import { DetailCard } from "../components/DetailCard";
import { EmptyPanel } from "../components/EmptyPanel";
import { LoadingState, SkeletonRows } from "../components/LoadingState";
import { PageState } from "../components/PageState";
import { SectionLabel } from "../components/SectionLabel";
import { ToneBadge as SoftBadge, type BadgeTone } from "../components/ToneBadge";
import { useMediaQuery } from "../layout/useMediaQuery";
import { publishInboxCount } from "../layout/inboxCount";
import { GateReview } from "../programs/GateReview";
import { ProposalDetail } from "../live/ImprovementsPanel";
import { PauseButton } from "../live/PauseControls";
import { AmendWorkOrder } from "../live/AmendWorkOrder";
import { stripAnsi } from "../format/ansi";
import { TakeOverPanel } from "./TakeOverPanel";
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
  type Tone,
} from "./inboxModel";

export { stuckSummary } from "./inboxModel";

const styles = stylex.create({
  // The page: the list beside the selected item; they stack when the window is narrow.
  page: {
    boxSizing: "border-box",
    minHeight: "100%",
    paddingBlock: spacingVars["--spacing-6"],
    paddingInline: spacingVars["--spacing-7"],
    backgroundColor: colorVars["--color-background-body"],
  },
  phonePage: { minHeight: "100%", backgroundColor: colorVars["--color-background-body"] },
  list: { flexGrow: 1, flexShrink: 1, flexBasis: "20rem", maxWidth: "25rem", minWidth: 0 },
  phoneList: { padding: spacingVars["--spacing-4"], minWidth: 0 },
  detailColumn: { flexGrow: 999, flexShrink: 1, flexBasis: "35rem", minWidth: 0 },
  // The chips scroll sideways on a phone instead of wrapping into several rows.
  chipsScroll: { flexWrap: "nowrap", overflowX: "auto", paddingBlockEnd: spacingVars["--spacing-0-5"] },
  plainList: { listStyle: "none", margin: 0, padding: 0 },
  // One Inbox item in the list: a whole-card button (the title shows on hover).
  card: {
    boxSizing: "border-box",
    display: "flex",
    flexDirection: "column",
    alignItems: "stretch",
    gap: spacingVars["--spacing-1"],
    width: "100%",
    paddingBlock: spacingVars["--spacing-3"],
    paddingInline: spacingVars["--spacing-4"],
    borderWidth: `calc(2 * ${borderVars["--border-width"]})`,
    borderStyle: "solid",
    borderColor: {
      default: colorVars["--color-border"],
      ":hover": colorVars["--color-border-emphasized"],
    },
    borderRadius: radiusVars["--radius-container"],
    backgroundColor: colorVars["--color-background-card"],
    color: colorVars["--color-text-primary"],
    font: "inherit",
    textAlign: "start",
    cursor: "pointer",
    outlineColor: focusVars["--focus-outline-color"],
    outlineStyle: { default: "none", ":focus-visible": focusVars["--focus-outline-style"] },
    outlineWidth: focusVars["--focus-outline-width"],
    outlineOffset: focusVars["--focus-outline-offset"],
  },
  cardSelected: {
    borderColor: { default: colorVars["--color-accent"], ":hover": colorVars["--color-accent"] },
  },
  wrap: { overflowWrap: "anywhere", minWidth: 0 },
  preWrap: { whiteSpace: "pre-wrap", overflowWrap: "anywhere" },
  pushEnd: { marginInlineStart: "auto" },
  // The selected item on a phone: its own screen, the decision pinned at the bottom.
  phoneDetail: { minHeight: "calc(100vh - 3.5rem)" },
  phoneHead: {
    position: "sticky",
    top: 0,
    zIndex: 2,
    paddingBlock: spacingVars["--spacing-1-5"],
    paddingInlineStart: spacingVars["--spacing-1"],
    paddingInlineEnd: spacingVars["--spacing-2"],
    borderBottomWidth: borderVars["--border-width"],
    borderBottomStyle: "solid",
    borderBottomColor: colorVars["--color-border"],
    backgroundColor: colorVars["--color-background-card"],
  },
  phoneBody: { flexGrow: 1 },
  title: { fontSize: textSizeVars["--font-size-2xl"], lineHeight: 1.3, fontWeight: fontWeightVars["--font-weight-bold"] },
  phoneTitle: { fontSize: textSizeVars["--font-size-xl"] },
  listTitle: { fontSize: textSizeVars["--font-size-2xl"], lineHeight: 1.25, fontWeight: fontWeightVars["--font-weight-bold"] },
  subHeading: { fontSize: textSizeVars["--font-size-base"], fontWeight: fontWeightVars["--font-weight-semibold"] },
  // "What would you like to do?" / "Our recommendation": the decision box.
  decide: {
    padding: spacingVars["--spacing-4"],
    borderWidth: borderVars["--border-width"],
    borderStyle: "solid",
    borderColor: colorVars["--color-border"],
    borderRadius: radiusVars["--radius-element"],
    backgroundColor: colorVars["--color-background-body"],
  },
  decideRec: { borderColor: "transparent", backgroundColor: colorVars["--color-accent-muted"] },
  decideTitle: { color: colorVars["--color-on-info-muted"], fontSize: textSizeVars["--font-size-base"] },
  recTitle: { color: colorVars["--color-on-info-muted"] },
  accentButton: { color: colorVars["--color-text-accent"] },
  lesson: {
    padding: spacingVars["--spacing-4"],
    borderRadius: radiusVars["--radius-element"],
    backgroundColor: colorVars["--color-background-body"],
  },
  // The desktop decision row stays in view at the bottom of the window.
  footer: {
    position: "sticky",
    bottom: 0,
    paddingBlock: spacingVars["--spacing-3"],
    backgroundImage: `linear-gradient(color-mix(in srgb, ${colorVars["--color-background-body"]} 72%, transparent), ${colorVars["--color-background-body"]} 38%)`,
  },
  pinned: {
    position: "sticky",
    bottom: 0,
    zIndex: 2,
    paddingBlockStart: spacingVars["--spacing-3"],
    paddingBlockEnd: spacingVars["--spacing-5"],
    paddingInline: spacingVars["--spacing-4"],
    borderTopWidth: borderVars["--border-width"],
    borderTopStyle: "solid",
    borderTopColor: colorVars["--color-border"],
    backgroundColor: colorVars["--color-background-card"],
  },
  // Phone decision bar: the main choice spans the row, the other two share the next.
  pinnedGrid: {
    display: "grid",
    gridTemplateColumns: "repeat(2, minmax(0, 1fr))",
    gap: spacingVars["--spacing-2"],
  },
  spanRow: { gridColumn: "1 / -1" },
  select: {
    boxSizing: "border-box",
    width: "100%",
    minHeight: "2.25rem",
    paddingInline: spacingVars["--spacing-3"],
    borderWidth: borderVars["--border-width"],
    borderStyle: "solid",
    borderColor: colorVars["--color-border-control"],
    borderRadius: radiusVars["--radius-element"],
    backgroundColor: colorVars["--color-background-card"],
    color: colorVars["--color-text-primary"],
    font: "inherit",
    outlineColor: focusVars["--focus-outline-color"],
    outlineStyle: { default: "none", ":focus-visible": focusVars["--focus-outline-style"] },
    outlineWidth: focusVars["--focus-outline-width"],
  },
});

const TONE_BADGE: Record<Tone, BadgeTone> = { red: "error", orange: "warning", green: "success", grey: "neutral" };

/** A section heading inside the details (14px, semibold). */
function SubHeading({ children, level = 3 }: { children: ReactNode; level?: 3 | 4 }) {
  return (
    <Heading level={level} xstyle={styles.subHeading}>
      {children}
    </Heading>
  );
}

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
    <VStack gap={3}>
      <DetailCard title="Paused">
        <Text as="p">
          {item.title}. Paused by {meta.by || "someone"}
          {meta.at ? ` at ${new Date(meta.at).toLocaleString()}` : ""}.
        </Text>
        {meta.reason && (
          <Text as="p" type="supporting">
            Reason: {meta.reason}
          </Text>
        )}
        <Text as="p" type="supporting">
          Steps that were already running finish. The next coding run or revision waits here, with its feedback kept,
          and starts where it stopped when you resume.
        </Text>
      </DetailCard>
      <DetailCard title="Waiting for the resume">
        {held.length ? (
          <VStack as="ul" gap={1} xstyle={styles.plainList}>
            {held.map((task) => (
              <li key={task.task_id}>
                <Text>
                  {HELD_KIND_TEXT[task.hold.kind || ""] || "Paused"} · <Text type="code">{task.step_name}</Text>
                </Text>
              </li>
            ))}
          </VStack>
        ) : (
          <Text as="p" type="supporting">
            Nothing is held yet: the next coding run will wait here.
          </Text>
        )}
      </DetailCard>
      {meta.scope === "program" && meta.target_id && (
        <Text as="p">
          <Link href={`#/programs/${meta.target_id}`}>Open program</Link>
        </Text>
      )}
      {meta.can_resume && meta.scope ? (
        <HStack gap={2} wrap="wrap" align="center">
          <PauseButton
            scope={meta.scope}
            targetId={meta.target_id || ""}
            paused
            label={meta.scope === "global" ? "all coding" : meta.label || "it"}
            onChanged={onChanged}
          />
        </HStack>
      ) : (
        <Text as="p" type="supporting">
          Only an admin can resume all coding (System page).
        </Text>
      )}
    </VStack>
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
      lines.push(
        <li key={`d${index}`}>
          <Text>{evidenceExcerpt(String(entry.excerpt))}</Text>
        </li>,
      );
    }
    const url = String(entry.url || "");
    if (url && /\/pull\/\d+/.test(url) && !seen.has(url)) {
      seen.add(url);
      lines.push(
        <li key={`p${index}`}>
          <Link href={url} target="_blank">
            {pullRequestLabel(url)}
          </Link>
        </li>,
      );
    }
    if (type === "program" && entry.ref && !seen.has(`program:${entry.ref}`)) {
      seen.add(`program:${entry.ref}`);
      lines.push(
        <li key={`g${index}`}>
          <Link href={`#/programs/${encodeURIComponent(String(entry.ref))}`}>Program</Link>
        </li>,
      );
    }
    if (type === "workflow" && entry.excerpt && /^[A-Z][A-Z0-9]+-\d+$/.test(String(entry.excerpt))) {
      const key = String(entry.excerpt);
      if (!seen.has(key)) {
        seen.add(key);
        lines.push(
          <li key={`t${index}`}>
            <Text>Ticket {key}</Text>
          </li>,
        );
      }
    }
  }
  if (!lines.length) return null;
  return (
    <VStack as="section" gap={2} aria-label="Where it came from">
      <SubHeading>Where it came from</SubHeading>
      <VStack as="ul" gap={1.5} xstyle={styles.plainList}>
        {lines}
      </VStack>
    </VStack>
  );
}

function KnowledgeNoteReview({ meta }: { meta: Record<string, unknown> | null | undefined }) {
  const note = (meta?.note || {}) as Record<string, unknown>;
  const target = (meta?.target || null) as Record<string, unknown> | null;
  const evidence = (Array.isArray(meta?.evidence) ? meta.evidence : []) as Evidence[];
  return (
    <VStack gap={3} role="group" aria-label="Knowledge note proposal">
      <VStack as="section" gap={1.5} xstyle={styles.lesson}>
        <SectionLabel level={3}>The lesson</SectionLabel>
        <Text as="p" xstyle={styles.preWrap}>
          {String(note.body || note.title || "")}
        </Text>
      </VStack>
      {note.why ? (
        <Text as="p" type="supporting">
          {String(note.why)}
        </Text>
      ) : null}
      {target && (
        <VStack as="section" gap={2}>
          <SubHeading>It replaces this note</SubHeading>
          <Text as="p" type="supporting">
            {String(target.title || "")}: {String(target.body || "")}
          </Text>
        </VStack>
      )}
      <NoteSources evidence={evidence} />
    </VStack>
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
    <DetailCard title="Draft checks" label="Draft checks">
      {findings.length === 0 ? (
        <Text as="p">The automatic PRD checks found no issues.</Text>
      ) : (
        <>
          <Text as="p">
            The automatic PRD checks found {findings.length} {findings.length === 1 ? "issue" : "issues"}. They do not
            block approval.
          </Text>
          <VStack as="ul" gap={1} xstyle={styles.plainList}>
            {findings.map((finding) => (
              <li key={finding}>
                <Text>{finding}</Text>
              </li>
            ))}
          </VStack>
        </>
      )}
    </DetailCard>
  );
}

function ToneBadge({ view }: { view: CardView }) {
  return <SoftBadge tone={TONE_BADGE[view.tone]} label={view.badge} />;
}

function TechFacts({ rows }: { rows: [string, ReactNode][] }) {
  const shown = rows.filter(([, value]) => value !== "" && value !== null && value !== undefined);
  if (!shown.length) return null;
  return (
    <MetadataList>
      {shown.map(([label, value]) => (
        <MetadataListItem key={label} label={label}>
          {typeof value === "string" ? <Text xstyle={styles.wrap}>{value}</Text> : value}
        </MetadataListItem>
      ))}
    </MetadataList>
  );
}

/** "Show details" / "Hide details": opens the facts, the raw data and (for a stuck step) the evidence. */
function DetailsToggle({ open, onToggle }: { open: boolean; onToggle: () => void }) {
  const Chevron = open ? ChevronUp : ChevronDown;
  return (
    <Button
      variant="ghost"
      label={open ? "Hide details" : "Show details"}
      icon={<Chevron size={16} aria-hidden="true" />}
      aria-expanded={open}
      aria-controls="ibx-details"
      onClick={onToggle}
      xstyle={styles.accentButton}
    />
  );
}

/** The item's stored data as JSON, folded away. */
function RawMetadata({ value }: { value: unknown }) {
  return (
    <Card padding={3}>
      <Collapsible defaultIsOpen={false} chevronPosition="start" trigger={<Text weight="semibold">Raw metadata</Text>}>
        <Text as="div" type="code" xstyle={styles.preWrap}>
          {JSON.stringify(value, null, 2)}
        </Text>
      </Collapsible>
    </Card>
  );
}

function Mono({ children }: { children: ReactNode }) {
  return (
    <Text type="code" xstyle={styles.wrap}>
      {children}
    </Text>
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

  function stuckButtons(plan: ReturnType<typeof stuckPlan>, pinned = false) {
    const buttons = [
      plan.primary && (
        <ActionButton key="primary" variant="primary" busy={busy} wide={pinned} onClick={() => applyPrimary(plan)}>
          {plan.recAction ? RECOMMENDED_LABEL[plan.primary] : DECISION_LABEL[plan.primary]}
        </ActionButton>
      ),
      plan.secondary && (
        <ActionButton
          key="secondary"
          variant="secondary"
          busy={busy}
          wide={pinned}
          onClick={() => void actStuck(plan.secondary as StuckDecision)}
        >
          {DECISION_LABEL[plan.secondary]}
        </ActionButton>
      ),
      plan.destructive && (
        <ActionButton
          key="stop"
          variant="danger"
          busy={busy}
          wide={pinned}
          onClick={() => void actStuck("stop")}
        >
          {DECISION_LABEL.stop}
        </ActionButton>
      ),
    ].filter(Boolean);
    if (pinned) {
      return (
        <HStack xstyle={styles.pinnedGrid}>
          {buttons.map((button, index) => (
            <HStack key={index} xstyle={index === 0 ? styles.spanRow : undefined}>
              {button}
            </HStack>
          ))}
        </HStack>
      );
    }
    return (
      <HStack gap={2} wrap="wrap">
        {buttons}
      </HStack>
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
        <VStack
          as="section"
          gap={3}
          xstyle={[styles.decide, plan.rec && styles.decideRec]}
          aria-label={plan.rec ? "Our recommendation" : "Your decision"}
        >
          <HStack gap={2} align="center" xstyle={plan.rec && styles.recTitle}>
            {plan.rec && <Lightbulb size={18} aria-hidden="true" />}
            <Heading level={3} xstyle={plan.rec ? styles.decideTitle : styles.subHeading}>
              {plan.rec ? "Our recommendation" : "What would you like to do?"}
            </Heading>
          </HStack>
          {recText && (
            <Text as="p" xstyle={styles.preWrap}>
              {recText}
            </Text>
          )}
          {arbiter?.question && (
            <Text as="p">
              <Text weight="semibold">Question:</Text> {arbiter.question}
            </Text>
          )}
          {canNote && (
            <TextArea
              label="Add a note for the next attempt (optional)"
              rows={2}
              value={guidance}
              onChange={(value) => setGuidance(value)}
              placeholder="What should the next attempt do differently?"
            />
          )}
          {!phone && stuckButtons(plan)}
        </VStack>

        <VStack gap={3}>
          <Divider />
          <HStack gap={3} align="center" wrap="wrap">
            <DetailsToggle open={detailsOpen} onToggle={() => setDetailsOpen((open) => !open)} />
            {prUrl && (
              <Link href={prUrl} target="_blank">
                Pull request
              </Link>
            )}
            {ticketUrl && (
              <Link href={ticketUrl} target="_blank">
                Open ticket
              </Link>
            )}
            {programId && <Link href={`#/programs/${programId}`}>Program</Link>}
          </HStack>
        </VStack>

        <HStack gap={2} align="center" wrap="wrap" role="group" aria-label="Other actions">
          <Text type="supporting">Other actions:</Text>
          {plan.others.map((decision) => (
            <ActionButton key={decision} variant="secondary" size="sm" busy={busy} onClick={() => void actStuck(decision)}>
              {DECISION_LABEL[decision]}
            </ActionButton>
          ))}
          {workflowId && codingRun && (
            <AmendWorkOrder workflowId={workflowId} label={ticketKey || String(meta.work_order || "this ticket")} onDone={() => void load()} />
          )}
          {workflowId && <PauseButton scope="ticket" targetId={workflowId} paused={false} label="this ticket" onChanged={() => void load()} />}
        </HStack>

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
          <VStack gap={4} id="ibx-details">
            <VStack as="section" gap={2}>
              <SubHeading>Why it is stuck</SubHeading>
              <Text as="p" color="secondary" xstyle={styles.preWrap}>
                {reason}
              </Text>
            </VStack>
            {error && feedback && feedback !== error && (
              <VStack as="section" gap={2}>
                <SubHeading>Last attempt</SubHeading>
                <Text as="p" color="secondary" xstyle={styles.preWrap}>
                  {feedback}
                </Text>
              </VStack>
            )}
            {arbiter && (
              <VStack as="section" gap={2} aria-label="Automatic review of the stop">
                <SubHeading>What the automatic review found</SubHeading>
                {(arbiter.why || arbiter.reason) && (
                  <Text as="p" color="secondary">
                    {stripAnsi(String(arbiter.why || arbiter.reason))}
                  </Text>
                )}
                {arbiter.why && arbiter.reason && arbiter.why !== arbiter.reason && (
                  <Text as="p" type="supporting">
                    {stripAnsi(String(arbiter.reason))}
                  </Text>
                )}
                {actionsTried.length > 0 && (
                  <>
                    <SubHeading level={4}>Attempts</SubHeading>
                    <VStack as="ol" gap={1.5} xstyle={styles.plainList}>
                      {actionsTried.map((a, index) => (
                        <HStack as="li" key={index} gap={3} align="center" wrap="wrap">
                          {a.at && <Text type="supporting">{new Date(a.at).toLocaleString()}</Text>}
                          <Text>
                            {DECISION_LABEL[a.action as StuckDecision] || humanStep(a.action)}
                            {a.reason ? `: ${a.reason}` : ""}
                          </Text>
                        </HStack>
                      ))}
                    </VStack>
                  </>
                )}
              </VStack>
            )}
            <VStack as="section" gap={2}>
              <SubHeading>Technical details</SubHeading>
              <TechFacts
                rows={[
                  ["Work order", String(meta.work_order || "")],
                  ["Step", String(meta.step_name || "")],
                  [
                    "Pull request",
                    prUrl ? (
                      <Link href={prUrl} target="_blank">
                        {pullRequestLabel(prUrl, ticketKey)}
                      </Link>
                    ) : (
                      ""
                    ),
                  ],
                  ["Stop reason", String(meta.reason || "")],
                  ["Workflow", workflowId ? <Mono>{workflowId}</Mono> : ""],
                  ["Task", meta.task_id ? <Mono>{String(meta.task_id)}</Mono> : ""],
                ]}
              />
            </VStack>
            <RawMetadata value={meta} />
          </VStack>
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
      <VStack gap={3}>
        {type !== "knowledge_note" && summary && summary !== selectedItem?.title && (
          <DetailCard title="Summary">
            <Text as="p" xstyle={styles.preWrap}>
              {summary}
            </Text>
          </DetailCard>
        )}
        {type !== "knowledge_note" && actor && (
          <DetailCard title="Asked by">
            <Text as="p">{actor}</Text>
          </DetailCard>
        )}
        {command && (
          <DetailCard title="Command">
            <Text as="p" type="code" xstyle={styles.preWrap}>
              {command}
            </Text>
          </DetailCard>
        )}
        {type === "tool_approval" && detail?.workflow_id ? (
          <DetailCard title="Workflow">
            <Text as="p">When you decide, the waiting workflow step carries on.</Text>
          </DetailCard>
        ) : null}
        {type === "workflow_gate" && gateTaskId && (
          <DetailCard>
            <GateReview taskId={gateTaskId} />
          </DetailCard>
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
          <Text as="p">
            <Link href={`#/programs/${programId}`}>Open program</Link>
          </Text>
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
          <Text as="p">
            This offer is waiting for a yes or no in {String(selectedItem?.meta?.source || "chat")}. Cancel it so a later
            yes there cannot start it, or answer it in the conversation. In the chat, <Text type="code">/cancel</Text> does
            the same.
          </Text>
        )}
        <VStack gap={3}>
          <Divider />
          <HStack gap={3} align="center" wrap="wrap">
            <DetailsToggle open={detailsOpen} onToggle={() => setDetailsOpen((open) => !open)} />
          </HStack>
        </VStack>
        {detailsOpen && (
          <VStack gap={4} id="ibx-details">
            <TechFacts
              rows={[
                ["Kind", typeLabel(type)],
                [
                  "Note",
                  note ? [note.scope, note.proposal_action, note.kind].filter(Boolean).map(String).join(" · ") : "",
                ],
                ["Step", type === "workflow_gate" ? present(detail, ["step_name"]) : ""],
                ["Received", when],
                ["Workflow", detail?.workflow_id ? <Mono>{String(detail.workflow_id)}</Mono> : ""],
                ["Id", selectedId ? <Mono>{selectedId}</Mono> : ""],
              ]}
            />
            {type === "knowledge_note" && Array.isArray((detail || selectedItem?.meta)?.evidence) && (
              <VStack as="section" gap={2}>
                <SubHeading>Evidence</SubHeading>
                <VStack as="ul" gap={1.5} xstyle={styles.plainList}>
                  {(((detail || selectedItem?.meta)?.evidence || []) as Evidence[]).map((entry, index) => (
                    <li key={index}>
                      <Text>
                        {String(entry.type || "evidence")}
                        {entry.ref ? <Mono> {String(entry.ref)}</Mono> : null}
                        {entry.url ? (
                          <>
                            {" "}
                            <Link href={String(entry.url)} target="_blank">
                              {pullRequestLabel(String(entry.url))}
                            </Link>
                          </>
                        ) : null}
                        {entry.excerpt ? ` ${String(entry.excerpt)}` : ""}
                      </Text>
                    </li>
                  ))}
                </VStack>
              </VStack>
            )}
            <RawMetadata value={raw} />
          </VStack>
        )}
      </VStack>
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
        <ActionButton variant="secondary" href={`#/memory/${encodeURIComponent(id)}`}>
          Edit first
        </ActionButton>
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
      <FilterChip
        key={f.key}
        label={f.label}
        count={counts[f.key]}
        isPressed={filter === f.key}
        isEmpty={empty}
        size={phone ? "lg" : "md"}
        onPress={() => setFilter(f.key)}
      />
    );
  }

  function card(item: InboxItem) {
    const view = cardView(item);
    const selected = selectedType === item.type && selectedId === item.id;
    const waited = waitedFor(view);
    return (
      <li key={`${item.type}:${item.id}`}>
        {/* A native button: the whole card is one target, and its title is the hover text. */}
        <button
          type="button"
          data-testid="inbox-card"
          {...stylex.props(styles.card, selected && styles.cardSelected)}
          aria-current={selected ? "true" : undefined}
          title={view.title}
          onClick={() => onSelect(item.type, item.id)}
        >
          <HStack gap={2} align="center" hAlign="between">
            <Text type="supporting" weight="semibold" xstyle={styles.wrap}>
              {view.key}
            </Text>
            <ToneBadge view={view} />
          </HStack>
          <Text weight="semibold" display="block">
            {view.title}
          </Text>
          {view.group === "now" && (
            <Text type="supporting" display="block">
              {view.headline}
            </Text>
          )}
          {waited && (
            <Text type="supporting" size="sm" display="block">
              {waited}
            </Text>
          )}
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
    <VStack as="section" gap={4} aria-label="Inbox items" xstyle={phone ? styles.phoneList : styles.list}>
      <VStack gap={1}>
        <Heading level={1} xstyle={styles.listTitle}>
          Inbox
        </Heading>
        {summaryLine && <Text type="supporting">{summaryLine}</Text>}
      </VStack>
      <HStack
        gap={2}
        align="center"
        wrap="wrap"
        role="group"
        aria-label="Filter by type"
        xstyle={phone ? styles.chipsScroll : undefined}
      >
        {shownChips.map(chip)}
        {moreChips.length > 0 && (
          <ChipButton
            label={moreOpen ? "Fewer" : `More (${moreChips.length})`}
            size={phone ? "lg" : "md"}
            aria-expanded={moreOpen}
            aria-controls="ibx-more-chips"
            onClick={() => setMoreOpen((open) => !open)}
          />
        )}
        <IconButton
          label="Refresh"
          tooltip="Refresh"
          variant="secondary"
          size={phone ? "lg" : "md"}
          icon={<RotateCw size={16} aria-hidden="true" />}
          isDisabled={listLoading && items.length > 0}
          onClick={() => void load()}
        />
      </HStack>
      {moreOpen && moreChips.length > 0 && (
        <HStack gap={2} align="center" wrap="wrap" id="ibx-more-chips" role="group" aria-label="More types">
          {moreChips.map(chip)}
        </HStack>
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
            <VStack gap={2}>
              <SectionLabel id="ibx-now">Needs you now</SectionLabel>
              <VStack as="ul" gap={2} aria-labelledby="ibx-now" xstyle={styles.plainList}>
                {grouped.now.map(card)}
              </VStack>
            </VStack>
          )}
          {grouped.later.length > 0 && (
            <VStack gap={2}>
              <SectionLabel id="ibx-later">Suggestions · no rush</SectionLabel>
              <VStack as="ul" gap={2} aria-labelledby="ibx-later" xstyle={styles.plainList}>
                {grouped.later.map(card)}
              </VStack>
            </VStack>
          )}
        </>
      )}
    </VStack>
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
        ? stuckButtons(plan, true)
        : actions
      : actionsOnTop
        ? null
        : actions;
    const content = (
      <VStack gap={4}>
        {!phone && (
          <HStack gap={2} align="center" wrap="wrap">
            <Text type="supporting" weight="semibold">
              {selectedView.key}
            </Text>
            <ToneBadge view={selectedView} />
            {waited && (
              <Text type="supporting" xstyle={styles.pushEnd}>
                {waited}
              </Text>
            )}
          </HStack>
        )}
        <Heading level={2} xstyle={[styles.title, phone && styles.phoneTitle]}>
          {selectedView.title}
        </Heading>
        <VStack gap={1.5}>
          <Heading level={3}>{selectedView.headline}</Heading>
          {summaryText && (
            <Text as="p" color="secondary">
              {summaryText}
            </Text>
          )}
          {headline?.diagnosis && (
            <Text as="p" color="secondary">
              {headline.diagnosis}
            </Text>
          )}
          {phone && waited && (
            <Text as="p" type="supporting" size="sm">
              {waited}
            </Text>
          )}
        </VStack>
        {actionsOnTop && actions && (
          <HStack gap={2} wrap="wrap">
            {actions}
          </HStack>
        )}
        {detailLoading ? (
          <PageState kind="loading" title="Loading item detail" />
        ) : detailError ? (
          <PageState kind="error" title="Could not load item detail" detail={detailError} onRetry={() => void loadDetail()} />
        ) : stuck ? (
          renderStuckBody(meta)
        ) : (
          renderOtherBody(type)
        )}
      </VStack>
    );
    return (
      <VStack
        as="section"
        gap={phone ? 0 : 4}
        aria-label={`${typeLabel(type)} detail`}
        xstyle={phone ? styles.phoneDetail : undefined}
      >
        {phone && (
          <HStack as="header" gap={1.5} align="center" xstyle={styles.phoneHead}>
            <IconButton
              label="Back to Inbox"
              variant="ghost"
              size="lg"
              icon={<ChevronLeft size={22} aria-hidden="true" />}
              onClick={() => onSelect(type, "")}
            />
            <Text type="supporting" weight="semibold">
              {selectedView.key}
            </Text>
            <ToneBadge view={selectedView} />
          </HStack>
        )}
        {phone ? (
          <VStack padding={4} xstyle={styles.phoneBody}>
            {content}
          </VStack>
        ) : (
          <Card padding={6}>{content}</Card>
        )}
        {footer &&
          (phone ? (
            <VStack as="footer" gap={2} aria-label="Item actions" data-pinned="true" xstyle={styles.pinned}>
              {footer}
            </VStack>
          ) : (
            <HStack as="footer" gap={2} wrap="wrap" aria-label="Item actions" xstyle={styles.footer}>
              {footer}
            </HStack>
          ))}
      </VStack>
    );
  }

  if (phone) {
    return <VStack xstyle={styles.phonePage}>{selectedId ? renderDetail() : list}</VStack>;
  }
  return (
    <HStack gap={6} wrap="wrap" align="start" xstyle={styles.page}>
      {list}
      <VStack role="region" aria-label="Selected item" xstyle={styles.detailColumn}>
        {renderDetail()}
      </VStack>
    </HStack>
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
      <DetailCard title="Repository">
        <Text as="p" type="supporting">
          Pick the repository this is for, then Approve.
        </Text>
        {options.length > 0 && (
          <Field label="Repository" inputID="gate-reply-repo" isLabelHidden>
            {/* A native select: the list of allowlisted repositories is short and works with every keyboard. */}
            <select
              id="gate-reply-repo"
              aria-label="Repository"
              value={value}
              onChange={(event) => onChange(event.target.value)}
              {...stylex.props(styles.select)}
            >
              <option value="">Choose a repository</option>
              {options.map((option) => (
                <option key={option.id} value={option.id}>
                  {option.id}
                  {option.default_branch ? ` (${option.default_branch})` : ""}
                </option>
              ))}
            </select>
          </Field>
        )}
        {options.length === 0 && (
          <TextInput label="Repository" isLabelHidden value={value} placeholder="owner/repo" onChange={(next) => onChange(next)} />
        )}
      </DetailCard>
    );
  }
  const label = kind === "answer" ? "Your answers" : "Reply";
  return (
    <DetailCard title={kind === "answer" ? "Your answers" : "Reply (optional)"}>
      <Text as="p" type="supporting">
        {kind === "answer"
          ? "Answer the questions above, then Approve to start the draft."
          : "Sent with Approve as your reply, or with Reject as the feedback for the revision."}
      </Text>
      <TextArea label={label} isLabelHidden rows={4} value={value} onChange={(next) => onChange(next)} />
    </DetailCard>
  );
}
