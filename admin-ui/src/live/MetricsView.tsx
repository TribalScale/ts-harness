import { Fragment, useCallback, useEffect, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { TrendingDown, TrendingUp, Minus } from "lucide-react";
import { Badge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { CheckboxInput } from "@astryxdesign/core/CheckboxInput";
import { Collapsible } from "@astryxdesign/core/Collapsible";
import { Grid } from "@astryxdesign/core/Grid";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Icon } from "@astryxdesign/core/Icon";
import { Link } from "@astryxdesign/core/Link";
import { MetadataList, MetadataListItem } from "@astryxdesign/core/MetadataList";
import { Selector } from "@astryxdesign/core/Selector";
import { Table, TableBody, TableCell, TableHeader, TableHeaderCell, TableRow } from "@astryxdesign/core/Table";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { apiFetch } from "../api/client";
import { EmptyPanel } from "../components/EmptyPanel";
import { ErrorBanner } from "../components/ErrorBanner";
import { LoadingState } from "../components/LoadingState";
import type {
  HarnessLoopStatus,
  ImprovementBudgetStatus,
  MetricsGuardSummary,
  MetricsResponse,
  MetricsSummary,
  MetricsTicket,
} from "../api/types";
import { usePhone } from "./usePhone";
import { ImprovementsPanel } from "./ImprovementsPanel";
import { TicketStory } from "./TicketStory";
import { formatDuration } from "../format/duration";
import {
  FIX_BADGE,
  FIX_WORDS,
  interventionWord,
  money,
  outcomeWords,
  percent,
  statusWords,
  steppedInWords,
  weekLabel,
  weeklyTrend,
  type Trend,
} from "./liveTabsFormat";

export const TRIGGER_LABELS: Record<string, string> = {
  code_review: "code review",
  qa: "QA",
  ci: "CI",
  guided: "guided",
  triage: "triage",
  human: "/revise",
  rerun: "re-run",
  other: "other",
};

const GUARD_LABELS: [keyof MetricsGuardSummary["signals"], string][] = [
  ["reverts", "reverts"],
  ["jira_bugs", "Jira bugs"],
  ["smoke_failures", "smoke failures"],
  ["arbiter_overruled", "arbiter overruled"],
];

/** Column widths for the tickets table (the ticket and its title take the rest). */
const columns = stylex.create({
  outcome: { width: "7.5rem" },
  rework: { width: "9rem" },
  cost: { width: "6rem" },
  stepped: { width: "12rem" },
  details: { width: "8.5rem" },
});

const ALL = "all";
const NO_GROUP = "none";
const PERIODS = [
  { value: "7", label: "Last 7 days" },
  { value: "14", label: "Last 14 days" },
  { value: "30", label: "Last 30 days" },
  { value: "90", label: "Last 90 days" },
];

function count(value: number | null | undefined): string {
  return value === null || value === undefined ? "unknown" : String(value);
}

function guardTile(guard: MetricsGuardSummary): { value: string; detail: string } {
  const signals = GUARD_LABELS.map(([key, label]) => {
    const signal = guard.signals[key];
    const partly = signal.count !== null && signal.unknown > 0 ? ` (${signal.unknown} unknown)` : "";
    return `${label} ${count(signal.count)}${partly}`;
  }).join(" · ");
  // Nothing could be checked (GitHub, Jira and the smoke record all unreadable): say so, not 0%.
  const nothingKnown = guard.merged > 0 && GUARD_LABELS.slice(0, 3).every(([key]) => guard.signals[key].count === null);
  return {
    value: nothingKnown ? "unknown" : percent(guard.problem_rate),
    detail: `${guard.tickets_with_problems} of ${guard.merged} merged within ${guard.window_days} days · ${signals}`,
  };
}

function budgetTile(budget: ImprovementBudgetStatus): { value: string; detail: string } {
  if (!budget.available || budget.spent_usd === null) {
    return { value: "unknown", detail: `cap ${money(budget.cap_usd)} for ${budget.month}` };
  }
  return {
    value: `${money(budget.spent_usd)} of ${money(budget.cap_usd)}`,
    detail: budget.paused
      ? `${budget.month} · cap reached: improvement work paused until next month`
      : `${budget.month} · ${money(budget.remaining_usd)} left · delivery budgets are separate`,
  };
}

function duration(value: number | null | undefined): string {
  return value === null || value === undefined ? "–" : formatDuration(value);
}

function TrendLine({ trend }: { trend: Trend | null }) {
  if (!trend) return null;
  const icon = trend.direction === "up" ? TrendingUp : trend.direction === "down" ? TrendingDown : Minus;
  const color = trend.better === null ? "secondary" : trend.better ? "success" : "error";
  return (
    <HStack gap={1} align="center">
      <Icon icon={icon} size="sm" color={color} />
      <Text type="supporting">{trend.text}</Text>
    </HStack>
  );
}

/** A headline number: what it is, the number, one plain line on what it means, and its trend. */
function Headline({ label, value, line, trend }: { label: string; value: string; line: string; trend?: Trend | null }) {
  return (
    <Card padding={4} role="listitem" aria-label={label}>
      <VStack gap={1}>
        <Text type="label" color="secondary">
          {label}
        </Text>
        <Text type="display-3" hasTabularNumbers>
          {value}
        </Text>
        <Text type="supporting">{line}</Text>
        <TrendLine trend={trend || null} />
      </VStack>
    </Card>
  );
}

/** One harness-internal number with the detail behind it. */
function Tile({ label, value, detail }: { label: string; value: string; detail?: string }) {
  return (
    <Card padding={3} variant="muted" role="listitem" aria-label={label}>
      <VStack gap={0.5}>
        <Text type="supporting">{label}</Text>
        <Text weight="semibold" size="lg" hasTabularNumbers>
          {value}
        </Text>
        {detail && <Text type="supporting">{detail}</Text>}
      </VStack>
    </Card>
  );
}

/** Interventions counted by kind, in words, kinds with the same words added up: "Stopped it (2)". */
function interventionCounts(byKind: Record<string, number>): string {
  const counts = new Map<string, number>();
  for (const [kind, n] of Object.entries(byKind)) {
    const word = interventionWord(kind);
    counts.set(word, (counts.get(word) || 0) + n);
  }
  return [...counts].map(([word, n]) => `${word} (${n})`).join(", ");
}

/** What the tickets table keeps behind a row's Details: times, rework by kind and the story. */
function TicketDetails({ ticket, triggers }: { ticket: MetricsTicket; triggers: string }) {
  return (
    <VStack gap={3} aria-label={`Details for ${ticket.jira_issue_key || ticket.label}`}>
      <MetadataList>
        <MetadataListItem label="Time to merge">{duration(ticket.time_to_merge_seconds)}</MetadataListItem>
        <MetadataListItem label="Waiting for you">{formatDuration(ticket.you_seconds)}</MetadataListItem>
        <MetadataListItem label="Rework">
          {`${ticket.revisions} ${ticket.revisions === 1 ? "round" : "rounds"}${triggers ? ` (${triggers})` : ""}`}
        </MetadataListItem>
        <MetadataListItem label="Person stepped in">{steppedInWords(ticket.interventions, ticket.outcome)}</MetadataListItem>
        {ticket.repo ? <MetadataListItem label="Repository">{ticket.repo}</MetadataListItem> : null}
      </MetadataList>
      {ticket.program_id && <TicketStory programId={ticket.program_id} workflowId={ticket.workflow_id} />}
    </VStack>
  );
}

function TicketRow({ ticket, phone }: { ticket: MetricsTicket; phone: boolean }) {
  const [open, setOpen] = useState(false);
  const title = ticket.jira_issue_key || ticket.label;
  const triggers = Object.entries(ticket.revisions_by_trigger)
    .map(([kind, n]) => `${n} ${TRIGGER_LABELS[kind] || kind}`)
    .join(", ");
  const toggle = (
    <Button
      size="sm"
      variant="secondary"
      label={open ? "Hide details" : "Details"}
      aria-label={`${open ? "Hide details" : "Details"} for ${title}`}
      aria-expanded={open}
      onClick={() => setOpen(!open)}
    />
  );
  const outcome = ticket.outcome === "running" ? "Running" : outcomeWords(ticket.outcome);
  const stepped = steppedInWords(ticket.interventions, ticket.outcome);
  if (phone) {
    return (
      <Card padding={4} role="listitem" aria-label={title}>
        <VStack gap={1.5}>
          <HStack gap={2} align="center" hAlign="between">
            <Text weight="semibold">{title}</Text>
            <Text type="supporting">{outcome}</Text>
          </HStack>
          {ticket.title && <Text>{ticket.title}</Text>}
          <Text type="supporting">
            {[
              money(ticket.cost_usd),
              `${ticket.revisions} rework ${ticket.revisions === 1 ? "round" : "rounds"}`,
              `Person stepped in: ${stepped}`,
            ].join(" · ")}
          </Text>
          <HStack>{toggle}</HStack>
          {open && <TicketDetails ticket={ticket} triggers={triggers} />}
        </VStack>
      </Card>
    );
  }
  return (
    <Fragment>
      <TableRow>
        <TableCell>
          <VStack gap={0.5}>
            <Text weight="semibold">{title}</Text>
            {ticket.title && <Text maxLines={2}>{ticket.title}</Text>}
            {ticket.repo && <Text type="supporting">{ticket.repo}</Text>}
          </VStack>
        </TableCell>
        <TableCell>{outcome}</TableCell>
        <TableCell>
          <VStack gap={0.5}>
            <Text hasTabularNumbers>{ticket.revisions}</Text>
            {triggers && <Text type="supporting">{triggers}</Text>}
          </VStack>
        </TableCell>
        <TableCell>{money(ticket.cost_usd)}</TableCell>
        <TableCell>{stepped}</TableCell>
        <TableCell>{toggle}</TableCell>
      </TableRow>
      {open && (
        <TableRow>
          <TableCell colSpan={6}>
            <TicketDetails ticket={ticket} triggers={triggers} />
          </TableCell>
        </TableRow>
      )}
    </Fragment>
  );
}

function GroupsTable({ groupBy, groups }: { groupBy: string; groups: { value: string; tickets: number; summary: MetricsSummary }[] }) {
  return (
    <VStack gap={2} as="section" aria-label="By version">
      <Heading level={4}>By {groupBy}</Heading>
      <VStack isScrollable>
        <Table density="compact">
          <TableHeader>
            <TableRow>
              <TableHeaderCell>Value</TableHeaderCell>
              <TableHeaderCell>Tickets</TableHeaderCell>
              <TableHeaderCell>Merged without a person</TableHeaderCell>
              <TableHeaderCell>First-try pass</TableHeaderCell>
              <TableHeaderCell>Problems after merge</TableHeaderCell>
              <TableHeaderCell>Cost per ticket</TableHeaderCell>
              <TableHeaderCell>Time to merge</TableHeaderCell>
            </TableRow>
          </TableHeader>
          <TableBody>
            {groups.map((g) => (
              <TableRow key={g.value}>
                <TableCell>{g.value}</TableCell>
                <TableCell>{g.tickets}</TableCell>
                <TableCell>{percent(g.summary.autonomy?.rate)}</TableCell>
                <TableCell>{percent(g.summary.first_try_rate)}</TableCell>
                <TableCell>{g.summary.guard ? guardTile(g.summary.guard).value : "–"}</TableCell>
                <TableCell>{money(g.summary.cost_usd.median)}</TableCell>
                <TableCell>{duration(g.summary.time_to_merge_seconds.median)}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </VStack>
    </VStack>
  );
}

/** Bugs the harness filed against its own repository, and its self-fix PRs (a person always merges). */
export function HarnessLoopSection({ loop }: { loop: HarnessLoopStatus }) {
  const { settings } = loop;
  if (!settings.repo) {
    return (
      <VStack gap={1} as="section" aria-label="Harness issues">
        <Heading level={4}>Harness issues</Heading>
        <Text type="supporting">Not set up.</Text>
        {loop.problems.map((p) => (
          <Text key={p} type="supporting">
            {p}
          </Text>
        ))}
      </VStack>
    );
  }
  const limits = loop.limits;
  return (
    <VStack gap={2} as="section" aria-label="Harness issues">
      <Heading level={4}>Harness issues</Heading>
      <Text type="supporting">
        {settings.repo} · filing {settings.file_issues ? "on" : "off"} · self-fix {settings.self_fix ? "on" : "off"} into{" "}
        {settings.branch}
        {limits ? ` · ${limits.open_fixes} of ${limits.max_open} self-fix PRs open · ${limits.fixes_last_7_days} of ${limits.max_per_week} this week` : ""}
      </Text>
      {!loop.available && <Text type="supporting">The harness issue list could not be read.</Text>}
      {loop.problems.length > 0 && (
        <VStack gap={1} role="list" aria-label="Harness loop setup">
          {loop.problems.map((p) => (
            <Text key={p} role="listitem">
              {p}
            </Text>
          ))}
        </VStack>
      )}
      {loop.issues.length === 0 ? (
        <Text type="supporting">No harness issues filed.</Text>
      ) : (
        <VStack isScrollable>
          <Table density="compact">
            <TableHeader>
              <TableRow>
                <TableHeaderCell>Issue</TableHeaderCell>
                <TableHeaderCell>Component</TableHeaderCell>
                <TableHeaderCell>Seen</TableHeaderCell>
                <TableHeaderCell>Self-fix</TableHeaderCell>
                <TableHeaderCell>PR</TableHeaderCell>
              </TableRow>
            </TableHeader>
            <TableBody>
              {loop.issues.map((issue) => (
                <TableRow key={issue.id}>
                  <TableCell>
                    <HStack gap={1.5} align="center" wrap="wrap">
                      {issue.issue_url ? (
                        <Link href={issue.issue_url} target="_blank">
                          #{issue.issue_number}
                        </Link>
                      ) : (
                        <Text>not filed yet</Text>
                      )}
                      <Badge variant="purple" label="Harness issue" />
                      <Text>
                        {issue.issue_state === "closed" ? "(closed) " : ""}
                        {issue.title}
                      </Text>
                    </HStack>
                  </TableCell>
                  <TableCell>
                    <Text type="code">{issue.component}</Text>
                  </TableCell>
                  <TableCell>{issue.occurrences}×</TableCell>
                  <TableCell>
                    <Badge variant={FIX_BADGE[issue.fix_status] || "neutral"} label={statusWords(FIX_WORDS, issue.fix_status)} />
                    {issue.fix_reason && <Text type="supporting"> {issue.fix_reason}</Text>}
                  </TableCell>
                  <TableCell>
                    {issue.fix_pr_url ? (
                      <Link href={issue.fix_pr_url} target="_blank">
                        PR
                      </Link>
                    ) : (
                      "–"
                    )}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </VStack>
      )}
    </VStack>
  );
}

/** The harness's own numbers: who stepped in, post-merge checks, review internals, spend. */
function InternalTiles({ data }: { data: MetricsResponse }) {
  const s = data.summary;
  const triggers = Object.entries(s.revisions.by_trigger)
    .map(([kind, n]) => `${n} ${TRIGGER_LABELS[kind] || kind}`)
    .join(", ");
  return (
    <Grid columns={{ minWidth: 160, max: 3 }} gap={2} role="list" aria-label="Harness numbers">
      {s.autonomy && (
        <Tile
          label="Merged without a person"
          value={percent(s.autonomy.rate)}
          detail={`${s.autonomy.autonomous} of ${s.finished} finished · ${s.autonomy.intervened} needed a person${
            Object.keys(s.autonomy.by_kind).length ? `: ${interventionCounts(s.autonomy.by_kind)}` : ""
          }`}
        />
      )}
      {s.guard && <Tile label="Problems after merge" {...guardTile(s.guard)} />}
      <Tile
        label="Revisions per ticket"
        value={s.revisions.median === null ? "–" : String(s.revisions.median)}
        detail={`median · mean ${s.revisions.mean ?? "–"} · max ${s.revisions.max ?? "–"}${triggers ? ` · ${triggers}` : ""}`}
      />
      <Tile label="Waiting for a person" value={percent(s.you_share)} detail="of the time to merge" />
      {s.reviewed_runs > 0 && (
        <Tile
          label="Pre-push review catch rate"
          value={percent(s.review_catch_rate)}
          detail={`${s.review_fixed} blocking issues fixed over ${s.reviewed_runs} reviewed runs`}
        />
      )}
      {s.gate_compared > 0 && (
        <Tile
          label="Gate disagreement"
          value={percent(s.gate_disagreement_rate)}
          detail={`code review blocked ${s.gate_disagreed} of ${s.gate_compared} runs the pre-push review passed`}
        />
      )}
      <Tile
        label="Spent on the stronger model"
        value={percent(s.strong_cost_share)}
        detail={`of ${money(s.cost_usd.total)} in coding cost`}
      />
      <Tile label="Lost coding jobs" value={String(s.lost_jobs)} detail={`of ${s.coding_runs} coding runs`} />
      {data.improvement_budget && <Tile label="Improvement budget" {...budgetTile(data.improvement_budget)} />}
    </Grid>
  );
}

/** Delivery quality: headline numbers first, the harness's own numbers tucked away below. */
export function MetricsView() {
  const [days, setDays] = useState("14");
  const [project, setProject] = useState(ALL);
  const [repo, setRepo] = useState(ALL);
  const [running, setRunning] = useState(false);
  const [groupBy, setGroupBy] = useState(NO_GROUP);
  const [data, setData] = useState<MetricsResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const phone = usePhone();

  const load = useCallback(async () => {
    const params = new URLSearchParams({ days });
    if (project !== ALL) params.set("project", project);
    if (repo !== ALL) params.set("repo", repo);
    if (running) params.set("running", "1");
    if (groupBy !== NO_GROUP) params.set("group_by", groupBy);
    try {
      setData(await apiFetch<MetricsResponse>(`/admin/metrics?${params.toString()}`));
      setError(null);
    } catch (e: any) {
      setError(String(e?.message || e));
    }
  }, [days, project, repo, running, groupBy]);

  useEffect(() => {
    void load();
  }, [load]);

  const facets = data?.facets || { projects: [], repos: [] };
  const groupKeys = facets.group_keys || [];
  const s = data?.summary;
  const weeks = data?.weekly || [];
  const tickets = data?.tickets || [];
  return (
    <VStack as="section" gap={5} aria-label="Metrics">
      <HStack gap={3} wrap="wrap" align="end">
        <Selector label="Period" options={PERIODS} value={days} onChange={setDays} width={170} />
        <Selector
          label="Project"
          options={[{ value: ALL, label: "All" }, ...(facets.projects || []).map((p) => ({ value: p, label: p }))]}
          value={project}
          onChange={setProject}
          width={170}
        />
        <Selector
          label="Repository"
          options={[{ value: ALL, label: "All" }, ...(facets.repos || []).map((r) => ({ value: r, label: r }))]}
          value={repo}
          onChange={setRepo}
          width={190}
        />
        <CheckboxInput label="Include running tickets" value={running} onChange={(checked) => setRunning(checked)} />
      </HStack>
      {error && <ErrorBanner message={error} onRetry={() => void load()} />}
      {!data && !error && <LoadingState label="Loading metrics" size="page" />}
      {s && (
        <Grid columns={{ minWidth: 160, max: 3 }} gap={3} role="list" aria-label="Headline numbers">
          {s.autonomy && (
            <Headline
              label="Merged without help"
              value={percent(s.autonomy.rate)}
              line={`${s.autonomy.autonomous} of ${s.finished} finished tickets merged without anyone stepping in.`}
              trend={weeklyTrend(weeks, "autonomy_rate")}
            />
          )}
          <Headline
            label="Passed first time"
            value={percent(s.first_try_rate)}
            line={`${s.first_try} of ${s.finished} finished tickets merged with no rework.`}
            trend={weeklyTrend(weeks, "first_try_rate")}
          />
          <Headline
            label="Time to merge"
            value={duration(s.time_to_merge_seconds.median)}
            line={`Typical time from first code to merged, over ${s.merged} merged ${s.merged === 1 ? "ticket" : "tickets"}.`}
          />
          <Headline
            label="Cost per ticket"
            value={money(s.cost_usd.median)}
            line={`Typical coding cost per ticket; ${money(s.cost_usd.total)} in total.`}
          />
          {s.guard && (
            <Headline
              label="Problems after merge"
              value={guardTile(s.guard).value}
              line={`${s.guard.tickets_with_problems} of ${s.guard.merged} merged tickets had a problem within ${s.guard.window_days} days.`}
            />
          )}
          <Headline
            label="Rework per ticket"
            value={s.revisions.median === null ? "–" : String(s.revisions.median)}
            line="Typical number of fix-up rounds before a ticket was done."
            trend={weeklyTrend(weeks, "revisions_mean", false)}
          />
        </Grid>
      )}
      {weeks.length > 1 && (
        <VStack gap={2} as="section" aria-label="Weekly trend">
          <Heading level={3}>By week</Heading>
          <VStack isScrollable>
            <Table density="compact">
              <TableHeader>
                <TableRow>
                  <TableHeaderCell>Week</TableHeaderCell>
                  <TableHeaderCell>Tickets</TableHeaderCell>
                  <TableHeaderCell>Passed first time</TableHeaderCell>
                  <TableHeaderCell>Rework per ticket</TableHeaderCell>
                  <TableHeaderCell>Merged without help</TableHeaderCell>
                </TableRow>
              </TableHeader>
              <TableBody>
                {weeks.map((w) => (
                  <TableRow key={w.week}>
                    <TableCell>{weekLabel(w.week)}</TableCell>
                    <TableCell>{w.tickets}</TableCell>
                    <TableCell>{percent(w.first_try_rate)}</TableCell>
                    <TableCell>{w.revisions_mean}</TableCell>
                    <TableCell>{percent(w.autonomy_rate)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </VStack>
        </VStack>
      )}
      {data && (
        <VStack gap={2} as="section" aria-label="Tickets">
          <Heading level={3}>Tickets, most expensive first</Heading>
          {!tickets.length && (
            <EmptyPanel
              compact
              title="No tickets finished in this period."
              description="Numbers appear here once tickets finish. Try a longer period."
            />
          )}
          {tickets.length > 0 &&
            (phone ? (
              <VStack gap={2} role="list" aria-label="Tickets by cost">
                {tickets.map((ticket) => (
                  <TicketRow key={ticket.workflow_id} ticket={ticket} phone />
                ))}
              </VStack>
            ) : (
              <Table aria-label="Tickets by cost" density="compact">
                <colgroup>
                  <col />
                  <col {...stylex.props(columns.outcome)} />
                  <col {...stylex.props(columns.rework)} />
                  <col {...stylex.props(columns.cost)} />
                  <col {...stylex.props(columns.stepped)} />
                  <col {...stylex.props(columns.details)} />
                </colgroup>
                <TableHeader>
                  <TableRow>
                    <TableHeaderCell>Ticket</TableHeaderCell>
                    <TableHeaderCell>Outcome</TableHeaderCell>
                    <TableHeaderCell>Rework</TableHeaderCell>
                    <TableHeaderCell>Cost</TableHeaderCell>
                    <TableHeaderCell>Stepped in</TableHeaderCell>
                    <TableHeaderCell>
                      <Text type="inherit">Details</Text>
                    </TableHeaderCell>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {tickets.map((ticket) => (
                    <TicketRow key={ticket.workflow_id} ticket={ticket} phone={false} />
                  ))}
                </TableBody>
              </Table>
            ))}
        </VStack>
      )}
      {data && (
        <Card padding={4}>
          <Collapsible
            defaultIsOpen={false}
            trigger={
              <VStack gap={0.5}>
                <Text weight="semibold">How the harness is doing</Text>
                <Text type="supporting">Review internals, post-merge checks, self-improvement and spend.</Text>
              </VStack>
            }
          >
            <VStack gap={5} paddingBlockStart={3} aria-label="How the harness is doing">
              {s && <InternalTiles data={data} />}
              {data.harness_loop && <HarnessLoopSection loop={data.harness_loop} />}
              <VStack gap={2}>
                <Selector
                  label="Group by"
                  options={[{ value: NO_GROUP, label: "Nothing" }, ...groupKeys.map((key) => ({ value: key, label: key }))]}
                  value={groupBy}
                  onChange={setGroupBy}
                  width={phone ? "100%" : 260}
                />
                {data.groups && data.groups.length > 0 && <GroupsTable groupBy={data.group_by || groupBy} groups={data.groups} />}
              </VStack>
              <ImprovementsPanel />
            </VStack>
          </Collapsible>
        </Card>
      )}
    </VStack>
  );
}
