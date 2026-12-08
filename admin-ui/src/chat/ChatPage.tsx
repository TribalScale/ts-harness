import { useCallback, useEffect, useMemo, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { HStack } from "@astryxdesign/core/HStack";
import { Heading } from "@astryxdesign/core/Heading";
import { List, ListItem } from "@astryxdesign/core/List";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { VStack } from "@astryxdesign/core/VStack";
import { spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { ArrowLeft, Plus } from "lucide-react";
import { apiFetch } from "../api/client";
import type { SessionSummary, TranscriptHit } from "../api/types";
import { Button } from "../components/Button";
import { EmptyPanel } from "../components/EmptyPanel";
import { SkeletonRows } from "../components/LoadingState";
import { relativeTime } from "../format/relativeTime";
import { useMediaQuery } from "../layout/useMediaQuery";
import { ChatThread } from "./ChatThread";
import { conversationMeta, conversationTitle, UNTITLED_CONVERSATION } from "./chatModel";

const SEARCH_DEBOUNCE_MS = 300;
const MIN_SEARCH_CHARS = 2;

const styles = stylex.create({
  threadHeader: {
    paddingBlockEnd: spacingVars["--spacing-3"],
    marginBlockEnd: spacingVars["--spacing-3"],
    minWidth: 0,
  },
});

function createWebBinding(): string {
  const id =
    typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
      ? crypto.randomUUID()
      : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
  return `web:${id}`;
}

function matches(session: SessionSummary, query: string): boolean {
  const needle = query.trim().toLowerCase();
  if (!needle) return true;
  return conversationTitle(session).toLowerCase().includes(needle);
}

/** Two lines at most, so a long first message never pushes the row wider than the list. */
function RowTitle({ text }: { text: string }) {
  return (
    <Text weight="medium" maxLines={2} hasTruncateTooltip={false}>
      {text}
    </Text>
  );
}

export function ChatPage({
  sessionId,
  prefill,
  onSelectSession,
}: {
  sessionId?: string;
  prefill?: string;
  onSelectSession: (id: string) => void;
}) {
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [sessionsLoaded, setSessionsLoaded] = useState(false);
  const desktop = useMediaQuery("(min-width: 1024px)");
  // On a phone the list comes first; opening a conversation (or starting one) shows it with Back.
  const [phoneView, setPhoneView] = useState<"list" | "thread">(sessionId || prefill ? "thread" : "list");
  const [query, setQuery] = useState("");
  const [hits, setHits] = useState<TranscriptHit[]>([]);
  const [searching, setSearching] = useState(false);
  const [bindingKey, setBindingKey] = useState(() => {
    const existing = sessionStorage.getItem("ec_web_binding");
    if (existing) return existing;
    const key = createWebBinding();
    sessionStorage.setItem("ec_web_binding", key);
    return key;
  });

  const loadSessions = useCallback(async () => {
    try {
      const data = await apiFetch<{ sessions: SessionSummary[] }>("/admin/sessions?channel=web");
      setSessions(data.sessions || []);
    } catch (e: any) {
      setError(String(e.message || e));
    } finally {
      setSessionsLoaded(true);
    }
  }, []);

  useEffect(() => {
    void loadSessions();
  }, [loadSessions]);

  useEffect(() => {
    if (sessionId || prefill) setPhoneView("thread");
  }, [sessionId, prefill]);

  // Searching the list also searches inside past messages, after a pause in typing.
  useEffect(() => {
    const q = query.trim();
    if (q.length < MIN_SEARCH_CHARS) {
      setHits([]);
      setSearching(false);
      return;
    }
    let cancelled = false;
    setSearching(true);
    const timer = setTimeout(() => {
      apiFetch<{ hits?: TranscriptHit[] }>(`/admin/sessions/search?q=${encodeURIComponent(q)}`)
        .then((data) => {
          if (!cancelled) setHits(data.hits || []);
        })
        .catch((e: any) => {
          if (!cancelled) setError(String(e.message || e));
        })
        .finally(() => {
          if (!cancelled) setSearching(false);
        });
    }, SEARCH_DEBOUNCE_MS);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [query]);

  function startNewConversation() {
    const key = createWebBinding();
    sessionStorage.setItem("ec_web_binding", key);
    setBindingKey(key);
    setPhoneView("thread");
    onSelectSession("");
  }

  function openSession(id: string) {
    const session = sessions.find((item) => item.session_id === id);
    const key = String(session?.binding_key || "").trim();
    if (key) {
      sessionStorage.setItem("ec_web_binding", key);
      setBindingKey(key);
    }
    setPhoneView("thread");
    onSelectSession(id);
  }

  const visible = useMemo(() => sessions.filter((session) => matches(session, query)), [sessions, query]);
  const byId = useMemo(() => new Map(sessions.map((session) => [session.session_id, session])), [sessions]);
  const current = sessionId ? byId.get(sessionId) : undefined;
  const currentTitle = sessionId ? (current ? conversationTitle(current) : "Conversation") : UNTITLED_CONVERSATION;
  const searchingText = query.trim().length >= MIN_SEARCH_CHARS;

  const list = (
    <VStack gap={3} padding={4}>
      <HStack gap={2} align="center" justify="between">
        <Heading level={2}>Chat</Heading>
        <Button variant="primary" size="sm" type="button" icon={<Plus size={16} aria-hidden="true" />} onClick={startNewConversation}>
          New chat
        </Button>
      </HStack>
      <Text type="supporting">Ask about your tickets, approvals and delivery. Slack works too.</Text>
      <TextInput
        type="search"
        label="Search conversations"
        isLabelHidden
        placeholder="Search conversations"
        enterKeyHint="search"
        value={query}
        onChange={(value) => setQuery(value)}
        isLoading={searching}
        hasClear
      />
      {searchingText && hits.length > 0 && <Text type="label">Found in messages</Text>}
      {searchingText && hits.length > 0 && (
        <List aria-label="Matches in messages" density="compact" hasDividers>
          {hits.map((hit) => {
            const session = byId.get(hit.session_id);
            const where = session ? conversationTitle(session) : "";
            const when = relativeTime(hit.created_at);
            return (
              <ListItem
                key={`${hit.session_id}-${hit.seq}`}
                label={<RowTitle text={hit.snippet} />}
                description={[where, when].filter(Boolean).join(" · ") || undefined}
                onClick={() => openSession(hit.session_id)}
                isSelected={sessionId === hit.session_id}
              />
            );
          })}
        </List>
      )}
      {!sessionsLoaded ? (
        <SkeletonRows label="Loading conversations" rows={4} rowHeight={56} />
      ) : !sessions.length ? (
        <EmptyPanel
          compact
          title="No conversations yet"
          description="Your conversations show up here after the first message."
        />
      ) : !visible.length ? (
        searchingText && (searching || hits.length > 0) ? null : (
          <EmptyPanel compact title="No matching conversations" description="Try other words, or start a new chat." />
        )
      ) : (
        <List aria-label="Recent conversations" hasDividers>
          {visible.map((session) => (
            <ListItem
              key={session.session_id}
              itemKey={session.session_id}
              label={<RowTitle text={conversationTitle(session)} />}
              description={conversationMeta(session)}
              onClick={() => openSession(session.session_id)}
              isSelected={sessionId === session.session_id}
            />
          ))}
        </List>
      )}
    </VStack>
  );

  const showList = desktop || phoneView === "list";
  const showThread = desktop || phoneView === "thread";

  return (
    <HStack className="split chat-layout" gap={0}>
      <aside
        className="split-list"
        aria-label="Conversations"
        hidden={!showList}
        style={showList ? undefined : { display: "none" }}
      >
        {list}
      </aside>
      <section
        className="split-detail"
        aria-label="Conversation"
        hidden={!showThread}
        style={showThread ? undefined : { display: "none" }}
      >
        <HStack gap={2} align="center" xstyle={styles.threadHeader}>
          {!desktop && (
            <Button
              variant="ghost"
              size="sm"
              type="button"
              isIconOnly
              aria-label="Back"
              icon={<ArrowLeft size={18} aria-hidden="true" />}
              onClick={() => setPhoneView("list")}
            >
              Back
            </Button>
          )}
          <Heading level={3} maxLines={1}>
            {currentTitle}
          </Heading>
        </HStack>
        <ChatThread
          sessionId={sessionId}
          prefill={prefill}
          sessions={sessions}
          bindingKey={bindingKey}
          error={error}
          onSelectSession={onSelectSession}
          onSessionsChanged={loadSessions}
          onDetailHeld={() => undefined}
          onError={setError}
        />
      </section>
    </HStack>
  );
}
