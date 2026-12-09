import { Fragment, useEffect, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { Badge } from "@astryxdesign/core/Badge";
import { Button } from "@astryxdesign/core/Button";
import { Card } from "@astryxdesign/core/Card";
import { CodeBlock } from "@astryxdesign/core/CodeBlock";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Link } from "@astryxdesign/core/Link";
import { Table, TableBody, TableCell, TableHeader, TableHeaderCell, TableRow } from "@astryxdesign/core/Table";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { VisuallyHidden } from "@astryxdesign/core/VisuallyHidden";
import { DetailCard } from "../components/DetailCard";
import { SkeletonRows } from "../components/LoadingState";
import { usePhone } from "./usePhone";
import { CHECK_BADGE, CHECK_WORDS, PROPOSAL_BADGE, PROPOSAL_WORDS, statusWords } from "./liveTabsFormat";
import { apiFetch } from "../api/client";
import type { CanarySide, ImprovementProposal, ImprovementsResponse, ReplayScore } from "../api/types";

/** Self-improvement proposals (ts_harness.improvement): the digest's proposals, their offline
 * replays, canaries with variant-vs-control numbers, and the month's improvement spend. */

const STATUS_LABELS: Record<string, string> = {
  proposed: "proposed",
  evaluating: "evaluating offline",
  canary: "canary running",
  awaiting_approval: "waiting for approval",
  promoted: "promoted",
  rolled_back: "rolled back",
  rejected: "rejected",
};

const TYPE_LABELS: Record<string, string> = {
  knowledge_note: "knowledge note",
  skill_edit: "skill edit",
  setting_change: "setting change",
  fragment_change: "workflow change",
  needs_design: "needs a person to design",
};

function percent(value: number | null | undefined): string {
  return value === null || value === undefined ? "–" : `${Math.round(value * 100)}%`;
}

function dollars(value: number | null | undefined): string {
  return value === null || value === undefined ? "–" : `$${value.toFixed(2)}`;
}

function show(value: unknown): string {
  if (value === null || value === undefined) return "(unset)";
  return typeof value === "string" ? value : JSON.stringify(value);
}

export function statusLabel(status: string): string {
  return STATUS_LABELS[status] || status.replace(/_/g, " ");
}

export function typeLabel(type: string): string {
  return TYPE_LABELS[type] || type.replace(/_/g, " ");
}

const detailStyles = stylex.create({
  plainList: { listStyle: "none", margin: 0, padding: 0 },
  bulleted: { margin: 0, paddingInlineStart: "1.25rem" },
  wrap: { overflowWrap: "anywhere" },
});

function ScoreRow({ label, score }: { label: string; score: ReplayScore }) {
  return (
    <TableRow>
      <TableCell>{label}</TableCell>
      <TableCell>
        {percent(score.catch_rate)} ({score.caught}/{score.blocks})
      </TableCell>
      <TableCell>
        {percent(score.false_block_rate)} ({score.false_blocks}/{score.passes})
      </TableCell>
      <TableCell>{percent(score.agreement)}</TableCell>
    </TableRow>
  );
}

function SideRow({ label, side }: { label: string; side: CanarySide }) {
  return (
    <TableRow>
      <TableCell>{label}</TableCell>
      <TableCell>{side.finished}</TableCell>
      <TableCell>{percent(side.autonomy_rate)}</TableCell>
      <TableCell>
        {percent(side.problem_rate)} ({side.tickets_with_problems})
      </TableCell>
      <TableCell>{dollars(side.cost_median_usd)}</TableCell>
    </TableRow>
  );
}

/** The full proposal: evidence, the change (diff, setting, note), evaluation and canary numbers. */
export function ProposalDetail({ proposal }: { proposal: ImprovementProposal }) {
  const change = proposal.change || {};
  const evidence = proposal.evidence || {};
  const evaluation = proposal.evaluation;
  const latest = proposal.canary?.latest;
  return (
    <VStack gap={3} aria-label="Improvement proposal" role="group">
      <DetailCard
        title={
          <>
            {typeLabel(proposal.type)} · {statusLabel(proposal.status)}
          </>
        }
      >
        {proposal.summary && <Text as="p">{proposal.summary}</Text>}
        <Text as="p" type="supporting">
          Target: <Text type="code">{proposal.target || "–"}</Text> · metric: {proposal.metric || "–"} · cost so far{" "}
          {dollars(proposal.cost_usd)}
        </Text>
        {proposal.expected_effect && <Text as="p">Expected effect: {proposal.expected_effect}</Text>}
        {proposal.risk && <Text as="p">Risk: {proposal.risk}</Text>}
      </DetailCard>
      <DetailCard title="Evidence">
        <Text as="p">
          {evidence.tickets ?? 0} tickets show <Text type="code">{evidence.pattern || proposal.pattern_key}</Text>
          {evidence.digest_id ? ` (${evidence.digest_id})` : ""}
        </Text>
        {evidence.examples && evidence.examples.length > 0 && (
          <VStack as="ul" gap={1} xstyle={detailStyles.bulleted}>
            {evidence.examples.map((text, index) => (
              <li key={index}>
                <Text>{text}</Text>
              </li>
            ))}
          </VStack>
        )}
        {evidence.refs && evidence.refs.length > 0 && (
          <VStack as="ul" gap={1} aria-label="Tickets" xstyle={detailStyles.plainList}>
            {evidence.refs.map((ref, index) => (
              <HStack as="li" key={index} gap={2} align="center">
                <Text type="code">{ref.jira_issue_key || ref.workflow_id}</Text>
                {ref.pr_url ? (
                  <Link href={ref.pr_url} target="_blank">
                    PR
                  </Link>
                ) : null}
              </HStack>
            ))}
          </VStack>
        )}
      </DetailCard>
      {proposal.type === "needs_design" && (
        <DetailCard title="Off limits for the loop">
          <Text as="p">{change.idea || proposal.summary}</Text>
          <Text as="p" type="supporting">
            It touches {change.off_limits?.match}
            {change.off_limits?.section ? ` (${change.off_limits.section})` : ""}: {change.off_limits?.why}. A person has to
            design this change; the loop will not act on it.
          </Text>
        </DetailCard>
      )}
      {change.diff && (
        <DetailCard title="Change">
          <VStack role="group" aria-label="Diff">
            <CodeBlock code={change.diff} isDiff isWrapped hasLanguageLabel={false} width="100%" size="sm" />
          </VStack>
        </DetailCard>
      )}
      {change.setting && (
        <DetailCard title="Setting">
          <Text as="p" type="code" xstyle={detailStyles.wrap}>
            {change.setting.name}: {show(change.setting.old)} → {show(change.setting.new)}
          </Text>
        </DetailCard>
      )}
      {change.note && (
        <DetailCard title="Knowledge note">
          <Text as="p" weight="semibold">
            {change.note.title}
          </Text>
          <Text as="p">{change.note.body}</Text>
        </DetailCard>
      )}
      {evaluation && (
        <DetailCard title="Offline check">
          <Text as="p">
            {evaluation.status === "unavailable" ? "No offline check available" : evaluation.status}
            {evaluation.reason && evaluation.status !== "unavailable" ? `: ${evaluation.reason}` : ""}
            {evaluation.cost_usd ? ` · ${dollars(evaluation.cost_usd)}` : ""}
          </Text>
          {evaluation.scores && (
            <Table aria-label="Replay scores" density="compact">
              <TableHeader>
                <TableRow>
                  <TableHeaderCell>Reviewer</TableHeaderCell>
                  <TableHeaderCell>Catch rate</TableHeaderCell>
                  <TableHeaderCell>False blocks</TableHeaderCell>
                  <TableHeaderCell>Agreement</TableHeaderCell>
                </TableRow>
              </TableHeader>
              <TableBody>
                <ScoreRow label="current" score={evaluation.scores.current} />
                <ScoreRow label="candidate" score={evaluation.scores.candidate} />
              </TableBody>
            </Table>
          )}
        </DetailCard>
      )}
      {latest && (
        <DetailCard title="Canary">
          <Text as="p" type="supporting">
            {proposal.canary?.variant} since {proposal.canary?.started_at} · {percent(proposal.canary?.share)} of new
            tickets · checked {latest.checked_at}
          </Text>
          <Table aria-label="Variant against control" density="compact">
            <TableHeader>
              <TableRow>
                <TableHeaderCell>
                  <VisuallyHidden>Side</VisuallyHidden>
                </TableHeaderCell>
                <TableHeaderCell>Finished</TableHeaderCell>
                <TableHeaderCell>Merged without a person</TableHeaderCell>
                <TableHeaderCell>Problems after merge</TableHeaderCell>
                <TableHeaderCell>Cost per ticket</TableHeaderCell>
              </TableRow>
            </TableHeader>
            <TableBody>
              <SideRow label="candidate" side={latest.candidate} />
              <SideRow label="control" side={latest.control} />
            </TableBody>
          </Table>
          {latest.decision && <Text as="p">{latest.decision.reason}</Text>}
        </DetailCard>
      )}
      {proposal.promotion && (
        <DetailCard title="Promotion">
          {proposal.promotion.pr_url ? (
            <Text as="p">
              <Link href={proposal.promotion.pr_url} target="_blank">
                Pull request
              </Link>{" "}
              opened by the harness (not merged).
            </Text>
          ) : (
            <Text as="p">Apply it by hand: {proposal.promotion.reason}</Text>
          )}
        </DetailCard>
      )}
    </VStack>
  );
}


/** The offline check's result in plain words ("not_needed" reads "Not needed"). */
export function checkWords(proposal: ImprovementProposal): string {
  if (!proposal.evaluation) return "–";
  return statusWords(CHECK_WORDS, proposal.evaluation.status);
}

function canaryNumbers(proposal: ImprovementProposal): string {
  const latest = proposal.canary?.latest;
  return latest
    ? `${percent(latest.candidate.autonomy_rate)} vs ${percent(latest.control.autonomy_rate)} (${latest.candidate.finished}/${latest.control.finished})`
    : "–";
}

function StatusBadge({ proposal }: { proposal: ImprovementProposal }) {
  return <Badge variant={PROPOSAL_BADGE[proposal.status] || "neutral"} label={statusWords(PROPOSAL_WORDS, proposal.status)} />;
}

function CheckBadge({ proposal }: { proposal: ImprovementProposal }) {
  if (!proposal.evaluation) return <Text type="supporting">–</Text>;
  return <Badge variant={CHECK_BADGE[proposal.evaluation.status] || "neutral"} label={checkWords(proposal)} />;
}

/** The Metrics tab's "Improvements" section (inside "How the harness is doing"). */
export function ImprovementsPanel() {
  const [data, setData] = useState<ImprovementsResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState<number | null>(null);
  const phone = usePhone();

  useEffect(() => {
    let live = true;
    apiFetch<ImprovementsResponse>("/admin/improvements")
      .then((body) => {
        if (!live) return;
        if (body && Array.isArray(body.proposals)) setData(body);
        else setError("no answer from the server");
      })
      .catch((e: unknown) => {
        if (live) setError(e instanceof Error ? e.message : String(e));
      });
    return () => {
      live = false;
    };
  }, []);

  if (error)
    return (
      <VStack gap={1} as="section" aria-label="Improvements">
        <Heading level={4}>Improvements</Heading>
        <Text type="supporting">Improvements unavailable: {error}</Text>
      </VStack>
    );
  if (!data) return <SkeletonRows label="Loading improvements" rows={2} />;
  const spent = data.budget?.spent_usd;
  const trying = data.proposals.filter((p) => p.status === "canary" || p.status === "awaiting_approval");
  const toggle = (p: ImprovementProposal) => (
    <Button
      size="sm"
      variant="secondary"
      label={open === p.id ? "Hide" : "Details"}
      aria-expanded={open === p.id}
      onClick={() => setOpen(open === p.id ? null : p.id)}
    />
  );
  return (
    <VStack gap={2} as="section" aria-label="Improvements">
      <Heading level={4}>Improvements</Heading>
      <Text type="supporting">
        This month {dollars(spent)} of {dollars(data.budget?.cap_usd)} improvement budget
        {data.budget?.paused ? " (paused until next month)" : ""} · {trying.length} being tried
        {data.rules ? ` · each try goes to ${percent(data.rules.canary.share)} of new tickets, ${data.rules.canary.min_tickets} per side` : ""}
        {data.rules && !data.rules.canary.enabled ? " · tries are off" : ""}
      </Text>
      {data.proposals.length === 0 ? (
        <Text type="supporting">No suggestions yet. The weekly digest suggests changes for problems that recur on 3 or more tickets.</Text>
      ) : phone ? (
        <VStack gap={2} role="list" aria-label="Improvement proposals">
          {data.proposals.map((p) => (
            <Card key={p.id} padding={3} variant="muted" role="listitem" aria-label={p.title}>
              <VStack gap={1.5}>
                <HStack gap={2} align="center" wrap="wrap">
                  <StatusBadge proposal={p} />
                  <Text type="supporting">{typeLabel(p.type)}</Text>
                </HStack>
                <Text weight="semibold">
                  #{p.id} {p.title}
                </Text>
                <HStack gap={2} align="center" wrap="wrap">
                  <Text type="supporting">Offline check</Text>
                  <CheckBadge proposal={p} />
                  <Text type="supporting">· {dollars(p.cost_usd)}</Text>
                </HStack>
                {toggle(p)}
                {open === p.id && <ProposalDetail proposal={p} />}
              </VStack>
            </Card>
          ))}
        </VStack>
      ) : (
        <Table aria-label="Improvement proposals" density="compact">
          <TableHeader>
            <TableRow>
              <TableHeaderCell>Suggestion</TableHeaderCell>
              <TableHeaderCell>Type</TableHeaderCell>
              <TableHeaderCell>Status</TableHeaderCell>
              <TableHeaderCell>Offline check</TableHeaderCell>
              <TableHeaderCell>Tried vs not tried</TableHeaderCell>
              <TableHeaderCell>Cost</TableHeaderCell>
              <TableHeaderCell>
                <Text type="inherit">Details</Text>
              </TableHeaderCell>
            </TableRow>
          </TableHeader>
          <TableBody>
            {data.proposals.map((p) => (
              <Fragment key={p.id}>
                <TableRow>
                  <TableCell>
                    #{p.id} {p.title}
                  </TableCell>
                  <TableCell>{typeLabel(p.type)}</TableCell>
                  <TableCell>
                    <StatusBadge proposal={p} />
                  </TableCell>
                  <TableCell>
                    <CheckBadge proposal={p} />
                  </TableCell>
                  <TableCell>{canaryNumbers(p)}</TableCell>
                  <TableCell>{dollars(p.cost_usd)}</TableCell>
                  <TableCell>{toggle(p)}</TableCell>
                </TableRow>
                {open === p.id && (
                  <TableRow>
                    <TableCell colSpan={7}>
                      <ProposalDetail proposal={p} />
                    </TableCell>
                  </TableRow>
                )}
              </Fragment>
            ))}
          </TableBody>
        </Table>
      )}
    </VStack>
  );
}
