import * as stylex from "@stylexjs/stylex";
import { useEffect, useRef, useState } from "react";
import { Badge } from "@astryxdesign/core/Badge";
import { ChatMessage, ChatMessageBubble, ChatMessageList } from "@astryxdesign/core/Chat";
import { Collapsible } from "@astryxdesign/core/Collapsible";
import { HStack } from "@astryxdesign/core/HStack";
import { Link } from "@astryxdesign/core/Link";
import { Text } from "@astryxdesign/core/Text";
import { VisuallyHidden } from "@astryxdesign/core/VisuallyHidden";
import { VStack } from "@astryxdesign/core/VStack";
import { colorVars, radiusVars, spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { Wrench } from "lucide-react";
import { linkifyText, pullRequestName } from "../format/links";
import { activitySummary, type ChatActivity, type TranscriptEntry } from "./chatModel";
import { DEFAULT_THINKING, thinkingLabel } from "./working";

const typing = stylex.keyframes({
  "0%, 80%, 100%": { opacity: 0.3, transform: "translateY(0)" },
  "40%": { opacity: 1, transform: "translateY(-25%)" },
});

const styles = stylex.create({
  // Messages keep the line breaks people typed; long links and ids wrap instead of overflowing.
  messageText: { whiteSpace: "pre-wrap", overflowWrap: "anywhere" },
  activityIcon: { color: colorVars["--color-text-secondary"], flexShrink: 0 },
  dot: {
    display: "inline-block",
    width: spacingVars["--spacing-1-5"],
    height: spacingVars["--spacing-1-5"],
    borderRadius: radiusVars["--radius-full"],
    backgroundColor: colorVars["--color-text-secondary"],
    // Under reduced motion the dots hold still at a steady, visible strength.
    opacity: { default: 0.3, "@media (prefers-reduced-motion: reduce)": 0.6 },
    animationName: { default: typing, "@media (prefers-reduced-motion: reduce)": "none" },
    animationDuration: "1.2s",
    animationTimingFunction: "ease-in-out",
    animationIterationCount: "infinite",
  },
  dot2: { animationDelay: "0.15s" },
  dot3: { animationDelay: "0.3s" },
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

/** Three bouncing dots, the familiar "typing" cue. Decorative: the words next to them carry it. */
function TypingDots() {
  return (
    <HStack as="span" gap={1} align="center" aria-hidden="true" data-typing-dots="">
      <span {...stylex.props(styles.dot)} />
      <span {...stylex.props(styles.dot, styles.dot2)} />
      <span {...stylex.props(styles.dot, styles.dot3)} />
    </HStack>
  );
}

/** Whole seconds since the row appeared, ticking once a second. */
function useElapsedSeconds(): number {
  const [startedAt] = useState(() => Date.now());
  const [now, setNow] = useState(startedAt);
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  return Math.max(0, Math.floor((now - startedAt) / 1000));
}

/**
 * The assistant's side while it works: dots and what it is doing ("Thinking…", "Searching
 * memory…"), with the time taken once it passes 15 seconds. A polite status region: screen
 * readers hear each new phrase, while the ticking seconds stay visual so they do not speak up
 * every second.
 */
function ThinkingRow({ words }: { words: string }) {
  const elapsed = useElapsedSeconds();
  return (
    <ChatMessage sender="assistant" className="chat-thinking">
      <ChatMessageBubble>
        <HStack gap={2} align="center">
          <TypingDots />
          <Text type="supporting" aria-hidden="true" data-thinking-label="">
            {thinkingLabel(words, elapsed)}
          </Text>
          <VisuallyHidden as="div" role="status" aria-live="polite">
            {thinkingLabel(words, 0)}
          </VisuallyHidden>
        </HStack>
      </ChatMessageBubble>
    </ChatMessage>
  );
}

/**
 * The conversation as a clean chat: your messages and the assistant's replies as bubbles, and
 * what it did in between (tools it used, programs it started) as compact lines with their links.
 * While it works, a thinking row on the assistant's side says what it is doing.
 */
export function TranscriptView({
  entries,
  working,
  workingWords = DEFAULT_THINKING,
}: {
  entries: TranscriptEntry[];
  working: boolean;
  /** What the thinking row says, without the ellipsis ("Searching memory"). */
  workingWords?: string;
}) {
  const listRef = useRef<HTMLDivElement>(null);
  const last = entries[entries.length - 1];
  // Follow the conversation: a new message or the thinking row scrolls into view.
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
      {working && <ThinkingRow words={workingWords} />}
    </ChatMessageList>
  );
}
