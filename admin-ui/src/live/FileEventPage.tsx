import { useEffect, useState } from "react";
import { Badge } from "@astryxdesign/core/Badge";
import { Card } from "@astryxdesign/core/Card";
import { CodeBlock } from "@astryxdesign/core/CodeBlock";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack } from "@astryxdesign/core/HStack";
import { Link } from "@astryxdesign/core/Link";
import { List, ListItem } from "@astryxdesign/core/List";
import { MetadataList, MetadataListItem } from "@astryxdesign/core/MetadataList";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { apiFetch } from "../api/client";
import type { FileEventDetail } from "../api/types";
import { ErrorBanner } from "../components/ErrorBanner";
import { LoadingState } from "../components/LoadingState";
import { LineCounts, eventSummary, eventTime } from "./FileFeed";
import { FILE_CHANGE_BADGE, FILE_CHANGE_WORDS, relativeTime } from "./liveTabsFormat";

/** One file change: the diff, where it happened, the file's history in the run, checks that failed on it. */
export function FileEventPage({ eventId }: { eventId: string }) {
  const [detail, setDetail] = useState<FileEventDetail | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setDetail(null);
    setError(null);
    apiFetch<FileEventDetail>(`/admin/live/files/${encodeURIComponent(eventId)}`)
      .then(setDetail)
      .catch((e: any) => setError(String(e.message || e)));
  }, [eventId]);

  const back = (
    <Link href="#/live/files" type="supporting">
      ← All file changes
    </Link>
  );
  if (error)
    return (
      <VStack gap={3}>
        {back}
        <ErrorBanner message={error} />
      </VStack>
    );
  if (!detail) return <LoadingState label="Loading file change" />;
  const { event, history, failed_checks: failed } = detail;
  const when = relativeTime(event.at);
  return (
    <VStack as="article" gap={4} aria-label="File change">
      {back}
      <VStack gap={2}>
        <HStack gap={2} align="center" wrap="wrap">
          <Badge variant={FILE_CHANGE_BADGE[event.kind]} label={FILE_CHANGE_WORDS[event.kind]} />
          <LineCounts additions={event.additions} deletions={event.deletions} />
        </HStack>
        <Heading level={3} wordBreak="break-all">
          {eventSummary(event)}
        </Heading>
      </VStack>
      <Card padding={4}>
        <MetadataList columns="multi">
          <MetadataListItem label="When">
            {when ? `${when} (${eventTime(event.at)})` : "—"}
          </MetadataListItem>
          {event.work_order_id ? (
            <MetadataListItem label="Ticket">
              {event.program_id ? <Link href={`#/programs/${event.program_id}`}>{event.work_order_id}</Link> : event.work_order_id}
            </MetadataListItem>
          ) : null}
          <MetadataListItem label="Step">{event.step || "—"}</MetadataListItem>
          <MetadataListItem label="By">
            {event.actor === "harness" ? "The harness (a revert or a base merge)" : "The coding agent"}
          </MetadataListItem>
          {detail.pr_url ? (
            <MetadataListItem label="Pull request">
              <Link href={detail.pr_url} isExternalLink>
                {detail.pr_url}
              </Link>
            </MetadataListItem>
          ) : null}
        </MetadataList>
      </Card>

      {event.kind === "bulk" && event.paths && event.paths.length > 0 && (
        <Card padding={4}>
          <VStack gap={2}>
            <Heading level={4}>Files ({event.file_count})</Heading>
            <List density="compact" edge="flush">
              {event.paths.map((path) => (
                <ListItem key={path} label={<Text type="code">{path}</Text>} />
              ))}
            </List>
            {event.file_count > event.paths.length && (
              <Text type="supporting">and {event.file_count - event.paths.length} more</Text>
            )}
          </VStack>
        </Card>
      )}

      {event.kind !== "bulk" && (
        <VStack gap={2} as="section" aria-label="Change">
          <Heading level={4}>Change</Heading>
          {event.binary ? (
            <Text type="supporting">A binary or very large file: no excerpt.</Text>
          ) : event.excerpt ? (
            <CodeBlock code={event.excerpt.replace(/\n$/, "")} isDiff width="100%" isWrapped size="sm" />
          ) : (
            <Text type="supporting">No line changes{event.kind === "renamed" ? " (renamed only)" : ""}.</Text>
          )}
          {event.truncated && <Text type="supporting">The excerpt shows the first 200 lines of the change.</Text>}
          {event.masked && <Text type="supporting">Values that looked like secrets are shown as ***.</Text>}
        </VStack>
      )}

      {failed.length > 0 && (
        <VStack gap={2} as="section" aria-label="Checks that failed on this file">
          <Heading level={4}>Checks that failed on this file</Heading>
          {failed.map((check, index) => (
            <VStack key={index} gap={1}>
              <HStack gap={2} wrap="wrap" align="center">
                <Text weight="semibold">{check.check}</Text>
                <Text type="code" color="secondary">
                  {check.command}
                </Text>
              </HStack>
              <CodeBlock code={check.output_tail || ""} width="100%" isWrapped size="sm" />
            </VStack>
          ))}
        </VStack>
      )}

      <VStack gap={2} as="section" aria-label="This file in the run">
        <Heading level={4}>This file in the run</Heading>
        <List hasDividers density="compact" edge="flush">
          {history.map((item) => (
            <ListItem
              key={item.id}
              isSelected={item.id === event.id}
              startContent={<Badge variant={FILE_CHANGE_BADGE[item.kind]} label={FILE_CHANGE_WORDS[item.kind]} />}
              label={
                <Link href={`#/live/files/${item.id}`}>
                  {eventTime(item.at) || "Change"}
                  {item.id === event.id ? " (this change)" : ""}
                </Link>
              }
              description={
                <HStack gap={2} wrap="wrap" align="center">
                  <LineCounts additions={item.additions} deletions={item.deletions} />
                  {item.step && <Text type="supporting">{item.step}</Text>}
                </HStack>
              }
            />
          ))}
        </List>
      </VStack>
    </VStack>
  );
}
