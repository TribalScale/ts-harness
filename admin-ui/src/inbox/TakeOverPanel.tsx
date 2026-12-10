import { useCallback, useEffect, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { Card } from "@astryxdesign/core/Card";
import { Collapsible } from "@astryxdesign/core/Collapsible";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Link } from "@astryxdesign/core/Link";
import { MetadataList, MetadataListItem } from "@astryxdesign/core/MetadataList";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { apiFetch } from "../api/client";
import type { TakeOver, TakeOverCommand } from "../api/types";
import { Button } from "../components/Button";
import { ErrorBanner } from "../components/ErrorBanner";
import { LoadingState } from "../components/LoadingState";
import { stripAnsi } from "../format/ansi";
import { SectionLabel } from "../components/SectionLabel";
import { ToneBadge, type BadgeTone } from "../components/ToneBadge";

const styles = stylex.create({
  plainList: { listStyle: "none", margin: 0, padding: 0 },
  wrap: { overflowWrap: "anywhere", minWidth: 0 },
  pre: { whiteSpace: "pre-wrap", overflowWrap: "anywhere", margin: 0 },
});

/** Finding severity: blockers and majors read red, minors orange, the rest grey. */
const SEVERITY_TONE: Record<string, BadgeTone> = { blocker: "error", major: "error", high: "error", minor: "warning", medium: "warning" };

function CopyButton({ text, label }: { text: string; label: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <Button
      variant="ghost"
      size="sm"
      type="button"
      aria-label={`Copy: ${label}`}
      onClick={async () => {
        try {
          await navigator.clipboard?.writeText(text);
          setCopied(true);
          window.setTimeout(() => setCopied(false), 1500);
        } catch {
          setCopied(false);
        }
      }}
    >
      {copied ? "Copied" : "Copy"}
    </Button>
  );
}

function CommandRow({ command }: { command: TakeOverCommand }) {
  return (
    <VStack as="li" gap={0.5}>
      <Text type="supporting">{command.label}</Text>
      <HStack gap={2} align="center" hAlign="between">
        <Text type="code" xstyle={styles.wrap}>
          {command.command}
        </Text>
        <CopyButton text={command.command} label={command.label} />
      </HStack>
    </VStack>
  );
}

/** Everything a person needs to continue by hand. Read-only: nothing here changes the ticket. */
export function TakeOverDetails({ data }: { data: TakeOver }) {
  const commands = data.commands || [];
  const all = commands.map((c) => c.command).join("\n");
  return (
    <VStack gap={4}>
      <MetadataList>
        {data.repo_url ? (
          <MetadataListItem label="Repository">
            <Text type="code" xstyle={styles.wrap}>
              {data.repo || data.repo_url}
            </Text>
          </MetadataListItem>
        ) : null}
        <MetadataListItem label="Branch">
          {data.branch ? (
            <Text type="code" xstyle={styles.wrap}>
              {data.branch}
            </Text>
          ) : (
            <Text type="supporting">No PR branch recorded yet.</Text>
          )}
          {data.base_branch && <Text type="supporting"> (into {data.base_branch})</Text>}
        </MetadataListItem>
        {data.pr_url ? (
          <MetadataListItem label="Pull request">
            <Link href={data.pr_url} target="_blank" xstyle={styles.wrap}>
              {data.pr_url}
            </Link>
          </MetadataListItem>
        ) : null}
      </MetadataList>
      {commands.length > 0 && (
        <VStack as="section" gap={2} aria-label="Commands">
          <HStack gap={2} align="center" hAlign="between">
            <Heading level={4}>Commands</Heading>
            <CopyButton text={all} label="all commands" />
          </HStack>
          <VStack as="ol" gap={2} xstyle={styles.plainList}>
            {commands.map((command, index) => (
              <CommandRow key={`${command.command}-${index}`} command={command} />
            ))}
          </VStack>
          {!data.install_commands_known && (
            <Text as="p" type="supporting">
              The last run did not record how dependencies install; use the repo's usual install step.
            </Text>
          )}
          <Text as="p" type="supporting">
            The checks are the ones the harness ran on the last coding run.
          </Text>
        </VStack>
      )}
      {data.findings?.length > 0 && (
        <VStack as="section" gap={2} aria-label="Blocking findings">
          <Heading level={4}>Blocking findings{data.findings_source ? ` (${data.findings_source})` : ""}</Heading>
          <VStack as="ul" gap={1.5} xstyle={styles.plainList}>
            {data.findings.map((finding, index) => {
              const where = finding.file ? `${finding.file}${finding.line ? `:${finding.line}` : ""}` : "";
              return (
                <HStack as="li" key={index} gap={2} align="center" wrap="wrap">
                  {finding.severity && (
                    <ToneBadge tone={SEVERITY_TONE[finding.severity] || "neutral"} label={finding.severity} />
                  )}
                  {where && (
                    <Text type="code" xstyle={styles.wrap}>
                      {where}
                    </Text>
                  )}
                  <Text xstyle={styles.wrap}>{stripAnsi(finding.message)}</Text>
                </HStack>
              );
            })}
          </VStack>
        </VStack>
      )}
      {data.work_order?.text && (
        <Collapsible
          defaultIsOpen={false}
          chevronPosition="start"
          trigger={<Text weight="medium">Work order{data.work_order.id ? ` ${data.work_order.id}` : ""}</Text>}
        >
          <VStack gap={1}>
            <Text as="div" type="code" xstyle={styles.pre}>
              {data.work_order.text}
            </Text>
            {data.work_order.truncated && <Text type="supporting">Shortened; the full text is on the ticket.</Text>}
          </VStack>
        </Collapsible>
      )}
      {data.next_step && (
        <VStack as="section" gap={1} aria-label="After you push">
          <Heading level={4}>After you push a fix</Heading>
          <Text as="p">{data.next_step}</Text>
        </VStack>
      )}
    </VStack>
  );
}

/** "Take over locally": loads the details on demand for a workflow (and its stuck step). The Inbox
 * names it "Work on this locally" and says it needs repository access; Live keeps the defaults. */
export function TakeOverPanel({
  workflowId,
  taskId,
  title = "Take over locally",
  hint = "The branch, commands and findings to continue this by hand.",
  note,
}: {
  workflowId: string;
  taskId?: string;
  title?: string;
  hint?: string;
  /** Shown under the button whatever the state, e.g. "You need access to this repository". */
  note?: string;
}) {
  const [open, setOpen] = useState(false);
  const [data, setData] = useState<TakeOver | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      const query = taskId ? `?task_id=${encodeURIComponent(taskId)}` : "";
      setData(await apiFetch<TakeOver>(`/admin/workflows/${encodeURIComponent(workflowId)}/take-over${query}`));
    } catch (e: any) {
      setError(String(e?.message || e));
    }
  }, [workflowId, taskId]);

  useEffect(() => {
    setData(null);
    setOpen(false);
  }, [workflowId, taskId]);

  return (
    <Card padding={4} role="region" aria-label={title}>
      <VStack gap={2}>
        <HStack gap={2} align="center" hAlign="between" wrap="wrap">
          <SectionLabel level={3}>{title}</SectionLabel>
          <Button
            variant="secondary"
            size="sm"
            type="button"
            aria-expanded={open}
            onClick={() => {
              const next = !open;
              setOpen(next);
              if (next && !data) void load();
            }}
          >
            {open ? "Hide" : title}
          </Button>
        </HStack>
        {note && <Text type="supporting">{note}</Text>}
        {!open && <Text type="supporting">{hint}</Text>}
        {open && error && <ErrorBanner message={error} />}
        {open && !error && !data && <LoadingState label="Loading the take-over details" size="inline" />}
        {open && data && <TakeOverDetails data={data} />}
      </VStack>
    </Card>
  );
}
