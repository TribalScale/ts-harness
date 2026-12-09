import { Fragment, useCallback, useEffect, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { Badge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { HStack } from "@astryxdesign/core/HStack";
import { Link } from "@astryxdesign/core/Link";
import { MetadataList, MetadataListItem } from "@astryxdesign/core/MetadataList";
import { Selector } from "@astryxdesign/core/Selector";
import { Table, TableBody, TableCell, TableHeader, TableHeaderCell, TableRow } from "@astryxdesign/core/Table";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { VStack } from "@astryxdesign/core/VStack";
import { apiFetch } from "../api/client";
import type { HistoryItem, HistoryResponse } from "../api/types";
import type { SemanticStatus } from "../components/StatusPill";
import { EmptyPanel } from "../components/EmptyPanel";
import { ErrorBanner } from "../components/ErrorBanner";
import { SkeletonRows } from "../components/LoadingState";
import { usePhone } from "./usePhone";
import { formatDuration } from "../format/duration";
import { ticketTitle } from "./liveFormat";
import { OUTCOME_BADGE, OUTCOME_WORDS, attempts, money, outcomeWords, relativeTime } from "./liveTabsFormat";
import { Timeline } from "./Timeline";

/** Outcome words for older callers (the program board's earlier attempts). */
export const OUTCOME_LABELS: Record<string, string> = {
  merged: "Merged",
  accepted: "Accepted",
  stopped: "Stopped",
  cancelled: "Cancelled",
  failed: "Failed",
  replaced: "Replaced by a later run",
  done: "Done",
};

export const OUTCOME_STATUS: Record<string, SemanticStatus> = {
  merged: "success",
  accepted: "success",
  done: "success",
  stopped: "danger",
  failed: "danger",
  cancelled: "muted",
  replaced: "muted",
};

/** Column widths for the desktop table (the title takes the rest). */
const columns = stylex.create({
  ticket: { width: "7rem" },
  outcome: { width: "7rem" },
  finished: { width: "6.5rem" },
  took: { width: "6.5rem" },
  attempts: { width: "6.5rem" },
  cost: { width: "5rem" },
  details: { width: "15.5rem" },
});

const ALL = "all";
const PERIODS = [
  { value: "7", label: "Last 7 days" },
  { value: "14", label: "Last 14 days" },
  { value: "30", label: "Last 30 days" },
  { value: "90", label: "Last 90 days" },
];
const OUTCOME_FILTERS = ["merged", "accepted", "stopped", "cancelled", "failed", "replaced", "done"];

function choices(values: string[], allLabel = "All"): { value: string; label: string }[] {
  return [{ value: ALL, label: allLabel }, ...values.map((value) => ({ value, label: value }))];
}

function finishedOn(iso?: string): string {
  if (!iso) return "";
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? "" : date.toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
}

function OutcomeBadge({ item }: { item: HistoryItem }) {
  const outcome = item.outcome || "done";
  return <Badge variant={OUTCOME_BADGE[outcome] || "neutral"} label={outcomeWords(outcome)} />;
}

/** The pull request, program and timeline toggle for one run. */
function RowActions({ item, open, onToggle }: { item: HistoryItem; open: boolean; onToggle: () => void }) {
  const name = item.jira_issue_key || ticketTitle(item) || "run";
  return (
    <HStack gap={3} align="center" wrap="wrap">
      <Button
        size="sm"
        variant="secondary"
        label={open ? "Hide timeline" : "Timeline"}
        aria-label={open ? `Hide timeline for ${name}` : `Timeline for ${name}`}
        aria-expanded={open}
        onClick={onToggle}
      />
      {item.pr_url && (
        <Link href={item.pr_url} target="_blank" type="supporting">
          Pull request
        </Link>
      )}
      {item.program_id && (
        <Link href={`#/programs/${item.program_id}`} type="supporting">
          Program
        </Link>
      )}
    </HStack>
  );
}

/** Timeline and the run's details (repository, program, who decided, when exactly). */
function RunDetail({ item }: { item: HistoryItem }) {
  const name = item.jira_issue_key || item.label;
  return (
    <VStack gap={3} paddingBlock={2}>
      <MetadataList columns="multi">
        {item.program_label ? <MetadataListItem label="Program">{item.program_label}</MetadataListItem> : null}
        {item.repo ? <MetadataListItem label="Repository">{item.repo}</MetadataListItem> : null}
        {item.project ? <MetadataListItem label="Project">{item.project}</MetadataListItem> : null}
        {item.finished_at ? <MetadataListItem label="Finished">{finishedOn(item.finished_at)}</MetadataListItem> : null}
        {item.decided_by ? <MetadataListItem label="Decided by">{item.decided_by}</MetadataListItem> : null}
      </MetadataList>
      <Timeline bars={item.timeline || []} label={`${name} timeline`} />
    </VStack>
  );
}

function facts(item: HistoryItem, now: number): string[] {
  return [
    item.finished_at ? `Finished ${relativeTime(item.finished_at, now)}` : "",
    `took ${formatDuration(item.elapsed_seconds)}`,
    attempts(item.attempt || item.revisions + 1),
    item.cost_usd !== undefined && item.cost_usd !== null ? money(item.cost_usd) : "",
  ].filter(Boolean);
}

/** Phone: one stacked card per run. */
function RunCard({ item, now }: { item: HistoryItem; now: number }) {
  const [open, setOpen] = useState(false);
  const title = ticketTitle(item);
  return (
    <Card padding={4} role="listitem" aria-label={item.jira_issue_key || title}>
      <VStack gap={2}>
        <HStack gap={2} align="center" hAlign="between">
          <Text type="supporting" weight="semibold">
            {item.jira_issue_key || "Work order"}
          </Text>
          <OutcomeBadge item={item} />
        </HStack>
        <Text weight="semibold">{title || item.label}</Text>
        <Text type="supporting">{facts(item, now).join(" · ")}</Text>
        <RowActions item={item} open={open} onToggle={() => setOpen(!open)} />
        {open && <RunDetail item={item} />}
      </VStack>
    </Card>
  );
}

/** Desktop: one compact table row per run, the timeline opening underneath. */
function RunRow({ item, now }: { item: HistoryItem; now: number }) {
  const [open, setOpen] = useState(false);
  const title = ticketTitle(item);
  return (
    <Fragment>
      <TableRow>
        <TableCell>
          <Text weight="semibold" textWrap="nowrap">
            {item.jira_issue_key || "Work order"}
          </Text>
        </TableCell>
        <TableCell>
          <Text maxLines={2}>{title || item.label}</Text>
        </TableCell>
        <TableCell>
          <OutcomeBadge item={item} />
        </TableCell>
        <TableCell>
          <Text type="supporting" textWrap="nowrap">
            {relativeTime(item.finished_at, now) || "–"}
          </Text>
        </TableCell>
        <TableCell>
          <Text hasTabularNumbers textWrap="nowrap">
            {formatDuration(item.elapsed_seconds)}
          </Text>
        </TableCell>
        <TableCell>
          <Text hasTabularNumbers>{item.attempt || item.revisions + 1}</Text>
        </TableCell>
        <TableCell>
          <Text hasTabularNumbers>{money(item.cost_usd)}</Text>
        </TableCell>
        <TableCell>
          <RowActions item={item} open={open} onToggle={() => setOpen(!open)} />
        </TableCell>
      </TableRow>
      {open && (
        <TableRow>
          <TableCell colSpan={8}>
            <RunDetail item={item} />
          </TableCell>
        </TableRow>
      )}
    </Fragment>
  );
}

/** Finished tickets and work orders across programs, filterable and searchable. */
export function HistoryView() {
  const [days, setDays] = useState("14");
  const [project, setProject] = useState(ALL);
  const [repo, setRepo] = useState(ALL);
  const [outcome, setOutcome] = useState(ALL);
  const [query, setQuery] = useState("");
  const [search, setSearch] = useState("");
  const [data, setData] = useState<HistoryResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const phone = usePhone();
  const now = data ? Date.parse(data.generated_at) || Date.now() : Date.now();

  useEffect(() => {
    const timer = window.setTimeout(() => setSearch(query.trim()), 300);
    return () => window.clearTimeout(timer);
  }, [query]);

  const load = useCallback(async () => {
    const params = new URLSearchParams({ days });
    if (project !== ALL) params.set("project", project);
    if (repo !== ALL) params.set("repo", repo);
    if (outcome !== ALL) params.set("outcome", outcome);
    if (search) params.set("q", search);
    try {
      setData(await apiFetch<HistoryResponse>(`/admin/history?${params.toString()}`));
      setError(null);
    } catch (e: any) {
      setError(String(e?.message || e));
    }
  }, [days, project, repo, outcome, search]);

  useEffect(() => {
    void load();
  }, [load]);

  const facets = data?.facets || { projects: [], repos: [], outcomes: [] };
  const items = data?.items || [];
  return (
    <VStack as="section" gap={4} aria-label="History">
      <HStack gap={3} wrap="wrap" align="end">
        <Selector label="Finished in" options={PERIODS} value={days} onChange={setDays} width={170} />
        <Selector label="Project" options={choices(facets.projects || [])} value={project} onChange={setProject} width={170} />
        <Selector label="Repository" options={choices(facets.repos || [])} value={repo} onChange={setRepo} width={170} />
        <Selector
          label="Outcome"
          options={[{ value: ALL, label: "All" }, ...OUTCOME_FILTERS.map((o) => ({ value: o, label: OUTCOME_WORDS[o] }))]}
          value={outcome}
          onChange={setOutcome}
          width={170}
        />
        <TextInput
          label="Search"
          aria-label="Search history"
          type="search"
          placeholder="Ticket, title, program or repository"
          value={query}
          onChange={(value) => setQuery(value)}
          hasClear
          width={phone ? "100%" : 300}
        />
      </HStack>
      {error && <ErrorBanner message={error} onRetry={() => void load()} />}
      {data && (
        <Text type="supporting">
          {data.total} finished {data.total === 1 ? "run" : "runs"}
          {data.total > items.length ? `, showing the newest ${items.length}` : ""}.
        </Text>
      )}
      {!data && !error && <SkeletonRows label="Loading history" rows={5} />}
      {data && !items.length && (
        <EmptyPanel
          title="No finished runs"
          description="Nothing finished in this period, or nothing matches these filters. Try a longer period or clear the search."
        />
      )}
      {items.length > 0 &&
        (phone ? (
          <VStack gap={3} role="list" aria-label="Finished runs">
            {items.map((item) => (
              <RunCard key={item.workflow_id} item={item} now={now} />
            ))}
          </VStack>
        ) : (
          <Table aria-label="Finished runs" density="compact" verticalAlign="middle">
            <colgroup>
              <col {...stylex.props(columns.ticket)} />
              <col />
              <col {...stylex.props(columns.outcome)} />
              <col {...stylex.props(columns.finished)} />
              <col {...stylex.props(columns.took)} />
              <col {...stylex.props(columns.attempts)} />
              <col {...stylex.props(columns.cost)} />
              <col {...stylex.props(columns.details)} />
            </colgroup>
            <TableHeader>
              <TableRow>
                <TableHeaderCell>Ticket</TableHeaderCell>
                <TableHeaderCell>Title</TableHeaderCell>
                <TableHeaderCell>Outcome</TableHeaderCell>
                <TableHeaderCell>Finished</TableHeaderCell>
                <TableHeaderCell>Took</TableHeaderCell>
                <TableHeaderCell>Attempts</TableHeaderCell>
                <TableHeaderCell>Cost</TableHeaderCell>
                <TableHeaderCell>
                  <Text type="inherit">Details</Text>
                </TableHeaderCell>
              </TableRow>
            </TableHeader>
            <TableBody>
              {items.map((item) => (
                <RunRow key={item.workflow_id} item={item} now={now} />
              ))}
            </TableBody>
          </Table>
        ))}
    </VStack>
  );
}
