import * as stylex from "@stylexjs/stylex";
import { useEffect, useRef } from "react";
import { Badge } from "@astryxdesign/core/Badge";
import { ChatMessage, ChatMessageBubble, ChatMessageList } from "@astryxdesign/core/Chat";
import { Collapsible } from "@astryxdesign/core/Collapsible";
import { HStack } from "@astryxdesign/core/HStack";
import { Link } from "@astryxdesign/core/Link";
import { Spinner } from "@astryxdesign/core/Spinner";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { colorVars } from "@astryxdesign/core/theme/tokens.stylex";
import { Wrench } from "lucide-react";
import { linkifyText, pullRequestName } from "../format/links";
import { activitySummary, type ChatActivity, type TranscriptEntry } from "./chatModel";

const styles = stylex.create({
  // Messages keep the line breaks people typed; long links and ids wrap instead of overflowing.
  messageText: { whiteSpace: "pre-wrap", overflowWrap: "anywhere" },
  activityIcon: { color: colorVars["--color-text-secondary"], flexShrink: 0 },
});

/** Activity runs longer than this collapse to one summary line. */
const OPEN_ACTIVITY_LIMIT = 2;

function MessageText({ text }: { text: string }) {
  return (
    <Text as="div" xstyle={styles.messageText}>
      {linkifyText(text).map((part, index) =>
        "href" in part ? (
          <Link key={index} href={part.href} isExternalLink>
            {pullRequestName(part.href) || part.text}
          </Link>
        ) : (
          <Text key={index} type="inherit">
            {part.text}
          </Text>
        ),
      )}
    </Text>
  );
}

function ActivityLine({ item }: { item: ChatActivity }) {
  return (
    <HStack gap={2} align="center" wrap="wrap">
      <HStack gap={1.5} align="center">
        <Wrench size={14} aria-hidden="true" {...stylex.props(styles.activityIcon)} />
        <Text type="supporting">{item.detail ? `${item.label} · ${item.detail}` : item.label}</Text>
      </HStack>
      {item.failed && <Badge variant="red" label="Did not work" />}
      {item.links.map((link) => (
        <Link key={link.href} href={link.href} type="supporting" isExternalLink={link.external}>
          {link.label}
        </Link>
      ))}
    </HStack>
  );
}

function Activity({ items }: { items: ChatActivity[] }) {
  const lines = (
    <VStack gap={1}>
      {items.map((item) => (
        <ActivityLine key={item.key} item={item} />
      ))}
    </VStack>
  );
  return (
    <ChatMessage sender="assistant" className="chat-activity" aria-label="What the assistant did">
      <ChatMessageBubble variant="ghost">
        {items.length > OPEN_ACTIVITY_LIMIT ? (
          <Collapsible defaultIsOpen={false} trigger={<Text type="supporting">{activitySummary(items)}</Text>}>
            {lines}
          </Collapsible>
        ) : (
          lines
        )}
      </ChatMessageBubble>
    </ChatMessage>
  );
}

/**
 * The conversation as a clean chat: your messages and the assistant's replies as bubbles, and
 * what it did in between (tools it used, programs it started) as compact lines with their links.
 */
export function TranscriptView({ entries, working }: { entries: TranscriptEntry[]; working: boolean }) {
  const listRef = useRef<HTMLDivElement>(null);
  const last = entries[entries.length - 1];
  // Follow the conversation: a new message or the working line scrolls into view.
  useEffect(() => {
    const list = listRef.current;
    if (list && typeof list.scrollTo === "function") list.scrollTo({ top: list.scrollHeight });
  }, [entries.length, last?.id, working]);
  return (
    <ChatMessageList ref={listRef} className="chat-thread" align="top" aria-relevant="additions text">
      {entries.map((entry) =>
        entry.kind === "activity" ? (
          <Activity key={entry.id} items={entry.items} />
        ) : (
          <ChatMessage
            key={entry.id}
            sender={entry.role}
            className={`chat-msg chat-msg-${entry.role}${entry.failed ? " chat-msg-failed" : ""}`}
            aria-label={entry.failed ? "Failed message" : undefined}
          >
            <ChatMessageBubble metadata={entry.failed ? <Badge variant="red" label="Not sent" /> : undefined}>
              <MessageText text={entry.text} />
            </ChatMessageBubble>
          </ChatMessage>
        ),
      )}
      {working && (
        <HStack role="status" gap={2} align="center" className="chat-working">
          <Spinner size="sm" label="Working" />
        </HStack>
      )}
    </ChatMessageList>
  );
}
