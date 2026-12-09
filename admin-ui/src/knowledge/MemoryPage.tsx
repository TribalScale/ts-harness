import { useCallback, useEffect, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { Badge } from "@astryxdesign/core/Badge";
import { Banner } from "@astryxdesign/core/Banner";
import { Card } from "@astryxdesign/core/Card";
import { Collapsible } from "@astryxdesign/core/Collapsible";
import { HStack } from "@astryxdesign/core/HStack";
import { Heading } from "@astryxdesign/core/Heading";
import { Link } from "@astryxdesign/core/Link";
import { List, ListItem } from "@astryxdesign/core/List";
import { MetadataList, MetadataListItem } from "@astryxdesign/core/MetadataList";
import { Selector } from "@astryxdesign/core/Selector";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { Token } from "@astryxdesign/core/Token";
import { VStack } from "@astryxdesign/core/VStack";
import { ArrowLeft } from "lucide-react";
import { ApiError, apiFetch } from "../api/client";
import type { KnowledgeNote, MemoryDetailResponse, MemoryListResponse, MemoryNote } from "../api/types";
import { Button } from "../components/Button";
import { EmptyPanel } from "../components/EmptyPanel";
import { ErrorBanner } from "../components/ErrorBanner";
import { LoadingState, SkeletonRows } from "../components/LoadingState";
import { PageState } from "../components/PageState";
import { fullTime, relativeTime } from "../format/relativeTime";
import { useMediaQuery } from "../layout/useMediaQuery";
import {
  STATUS_OPTIONS,
  actorLabel,
  actorWords,
  draftedFromWords,
  evidenceRows,
  kindLabel,
  scopeWords,
  sourceWords,
  statusBadge,
  useCountWords,
  type NoteLink,
} from "./memoryModel";
import { NoteForm, draftFrom, payload, type NoteDraft } from "./NotesEditor";

const SEARCH_DEBOUNCE_MS = 300;
const LIST_LIMIT = 100;
const ALL = "all";

type Scope = "" | "org" | "project";
type StatusFilter = "" | KnowledgeNote["status"];
type KindFilter = "" | KnowledgeNote["kind"];

const styles = stylex.create({
  // Two filters to a row at phone width, four across on a wide list.
  filter: { flexBasis: "calc(50% - 4px)", flexGrow: 1, minWidth: 0 },
  body: { whiteSpace: "pre-wrap", overflowWrap: "anywhere" },
  plainList: { listStyle: "none", margin: 0, padding: 0 },
  wrap: { overflowWrap: "anywhere" },
});

function errorText(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

export function memoryListUrl(filters: {
  q: string;
  scope: Scope;
  projectId: string;
  status: StatusFilter;
  kind: KindFilter;
}): string {
  const params = new URLSearchParams();
  if (filters.q.trim()) params.set("q", filters.q.trim());
  if (filters.scope) params.set("scope", filters.scope);
  if (filters.projectId) params.set("project_id", filters.projectId);
  if (filters.status) params.set("status", filters.status);
  if (filters.kind) params.set("kind", filters.kind);
  params.set("limit", String(LIST_LIMIT));
  return `/admin/knowledge/notes?${params.toString()}`;
}

/** "4 days ago", with the exact local time on hover. */
function NoteTime({ iso }: { iso: string | null | undefined }) {
  return (
    <time dateTime={iso || undefined} title={fullTime(iso)}>
      {relativeTime(iso)}
    </time>
  );
}

function NoteLinkView({ link }: { link: NoteLink }) {
  return (
    <Link href={link.href} isExternalLink={link.external}>
      {link.label}
    </Link>
  );
}

function Filter({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: string;
  options: { value: string; label: string }[];
  onChange: (value: string) => void;
}) {
  return (
    <Selector
      label={label}
      aria-label={`${label} filter`}
      size="sm"
      value={value || ALL}
      options={[{ value: ALL, label: "All" }, ...options]}
      onChange={(next) => onChange(!next || next === ALL ? "" : next)}
      containerXstyle={styles.filter}
      presentation="adaptive"
    />
  );
}

export function MemoryPage({
  noteId,
  onSelect,
}: {
  noteId?: string;
  onSelect: (id: string | null) => void;
}) {
  const desktop = useMediaQuery("(min-width: 1024px)");
  const [query, setQuery] = useState("");
  const [q, setQ] = useState("");
  const [scope, setScope] = useState<Scope>("");
  const [projectId, setProjectId] = useState("");
  const [status, setStatus] = useState<StatusFilter>("");
  const [kind, setKind] = useState<KindFilter>("");
  const [list, setList] = useState<MemoryListResponse | null>(null);
  const [listError, setListError] = useState<string | null>(null);
  const [listLoading, setListLoading] = useState(true);
  const [detail, setDetail] = useState<MemoryDetailResponse | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [draft, setDraft] = useState<NoteDraft | null>(null);

  useEffect(() => {
    const timer = setTimeout(() => setQ(query), SEARCH_DEBOUNCE_MS);
    return () => clearTimeout(timer);
  }, [query]);

  const listUrl = memoryListUrl({ q, scope, projectId, status, kind });

  const loadList = useCallback(async () => {
    setListLoading(true);
    try {
      const out = await apiFetch<MemoryListResponse>(listUrl);
      setList({ ...out, notes: out.notes || [], projects: out.projects || [] });
      setListError(null);
    } catch (e: unknown) {
      setListError(errorText(e));
    } finally {
      setListLoading(false);
    }
  }, [listUrl]);

  const loadDetail = useCallback(async () => {
    if (!noteId) {
      setDetail(null);
      return;
    }
    setDetailLoading(true);
    try {
      const out = await apiFetch<MemoryDetailResponse>(`/admin/knowledge/notes/${encodeURIComponent(noteId)}`);
      setDetail(out);
      setDetailError(null);
    } catch (e: unknown) {
      setDetail(null);
      setDetailError(errorText(e));
    } finally {
      setDetailLoading(false);
    }
  }, [noteId]);

  useEffect(() => {
    void loadList();
  }, [loadList]);

  useEffect(() => {
    setDraft(null);
    setNotice(null);
    setActionError(null);
    void loadDetail();
  }, [loadDetail]);

  async function act(run: () => Promise<unknown>) {
    setBusy(true);
    setNotice(null);
    setActionError(null);
    try {
      await run();
      setDraft(null);
    } catch (e: unknown) {
      if (e instanceof ApiError && e.status === 409) {
        setDraft(null);
        setNotice("Changed by someone else. The note was reloaded; check it and try again.");
      } else {
        setActionError(errorText(e));
      }
    } finally {
      setBusy(false);
      await Promise.all([loadList(), loadDetail()]);
    }
  }

  function setNoteStatus(note: MemoryNote, next: "active" | "rejected" | "retired") {
    void act(() =>
      apiFetch(`/admin/notes/${encodeURIComponent(note.id)}/status`, {
        method: "POST",
        body: JSON.stringify({ status: next, expected_version: note.version }),
      }),
    );
  }

  function saveEdit(note: MemoryNote, value: NoteDraft) {
    const { kind: nextKind, title, body, why, applies_to } = payload(value);
    void act(() =>
      apiFetch(`/admin/notes/${encodeURIComponent(note.id)}`, {
        method: "PATCH",
        body: JSON.stringify({ expected_version: note.version, title, body, why, kind: nextKind, applies_to }),
      }),
    );
  }

  const notes = list?.notes || [];
  const projects = list?.projects || [];

  const listPane = (
    <VStack gap={3} padding={4}>
      <VStack gap={1}>
        <Heading level={2}>Memory</Heading>
        <Text type="supporting">
          Lessons and rules every run follows, for all projects or just one. Suggested lessons wait for your review.
        </Text>
      </VStack>
      <TextInput
        type="search"
        label="Search notes"
        isLabelHidden
        placeholder="Search notes"
        enterKeyHint="search"
        value={query}
        onChange={(value) => setQuery(value)}
        hasClear
      />
      <HStack gap={2} wrap="wrap">
        <Filter
          label="Status"
          value={status}
          options={STATUS_OPTIONS}
          onChange={(value) => setStatus(value as StatusFilter)}
        />
        <Filter
          label="Kind"
          value={kind}
          options={[
            { value: "avoid", label: "Avoid" },
            { value: "howto", label: "How to" },
          ]}
          onChange={(value) => setKind(value as KindFilter)}
        />
        <Filter
          label="Scope"
          value={scope}
          options={[
            { value: "org", label: "Every project" },
            { value: "project", label: "One project" },
          ]}
          onChange={(value) => setScope(value as Scope)}
        />
        <Filter
          label="Project"
          value={projectId}
          options={projects.map((project) => ({ value: project.id, label: `${project.key} · ${project.name}` }))}
          onChange={setProjectId}
        />
      </HStack>
      {list?.mode === "text" && (
        <Text type="supporting" role="note">
          Smart search is off right now, so results only match the exact words.
        </Text>
      )}
      {listError && list && (
        <PageState kind="stale" title="Notes may be out of date" detail={listError} onRetry={() => void loadList()} />
      )}
      {!list && listLoading ? (
        <SkeletonRows label="Loading notes" rows={5} rowHeight={72} />
      ) : !list && listError ? (
        <PageState kind="error" title="Could not load notes" detail={listError} onRetry={() => void loadList()} />
      ) : list && notes.length === 0 ? (
        <EmptyPanel
          compact
          title="No notes"
          description={q ? "Nothing matches this search." : "No notes match these filters."}
        />
      ) : (
        <List aria-label="Notes" hasDividers>
          {notes.map((note) => {
            const badge = statusBadge(note.status);
            const facts = [kindLabel(note.kind), scopeWords(note), note.source === "drafted" ? "Drafted from tickets" : ""]
              .filter(Boolean)
              .join(" · ");
            const usage = [
              `Used by ${note.use_count || 0} runs`,
              note.updated_at ? `Updated ${relativeTime(note.updated_at)}` : "",
            ]
              .filter(Boolean)
              .join(" · ");
            return (
              <ListItem
                key={note.id}
                itemKey={note.id}
                isSelected={noteId === note.id}
                onClick={() => onSelect(note.id)}
                align="start"
                label={
                  <Text weight="semibold" maxLines={2} hasTruncateTooltip={false}>
                    {note.title}
                  </Text>
                }
                description={
                  <VStack gap={1}>
                    <Text type="supporting" maxLines={2} hasTruncateTooltip={false}>
                      {note.body}
                    </Text>
                    <HStack gap={2} align="center" wrap="wrap">
                      <Badge variant={badge.variant} label={badge.label} />
                      <Text type="supporting">{facts}</Text>
                    </HStack>
                    <Text type="supporting">{usage}</Text>
                  </VStack>
                }
              />
            );
          })}
        </List>
      )}
    </VStack>
  );

  function renderDetail() {
    if (!noteId) {
      return (
        <EmptyPanel title="Pick a note" description="Choose a note to see the lesson, where it came from and its history." />
      );
    }
    if (detailLoading && !detail) return <LoadingState label="Loading note" size="page" />;
    if (detailError || !detail) {
      return (
        <PageState
          kind="error"
          title="Could not load note"
          detail={detailError || "Note not found."}
          onRetry={() => void loadDetail()}
        />
      );
    }
    const note = detail.note;
    const badge = statusBadge(note.status);
    const canWrite = Boolean(detail.can_write && note.can_write !== false);
    const evidence = note.evidence || [];
    const draftedFrom = (
      detail.drafted_from?.length ? detail.drafted_from : evidence.filter((item) => item.type === "drafted_from")
    ).map((item, index) => draftedFromWords(item, index));
    const rows = evidenceRows(evidence);
    const projectKey = detail.project?.key || note.project_key;
    const showActions = canWrite && (note.status === "proposed" || (note.status === "active" && !draft));
    const summaryLine = [
      kindLabel(note.kind),
      scopeWords({ scope: note.scope, project_key: projectKey }),
      note.updated_at ? `Updated ${relativeTime(note.updated_at)}` : "",
    ]
      .filter(Boolean)
      .join(" · ");

    return (
      <VStack as="section" gap={4} aria-label="Note detail">
        <VStack gap={2}>
          <Heading level={2}>{note.title}</Heading>
          <HStack gap={2} align="center" wrap="wrap">
            <Badge variant={badge.variant} label={badge.label} />
            <Text type="supporting">{summaryLine}</Text>
          </HStack>
        </VStack>
        {showActions && (
          <HStack gap={2} wrap="wrap" aria-label="Note actions" role="group">
            {note.status === "proposed" && (
              <>
                <Button variant="primary" busy={busy} onClick={() => setNoteStatus(note, "active")}>
                  Approve
                </Button>
                <Button variant="secondary" busy={busy} onClick={() => setNoteStatus(note, "rejected")}>
                  Dismiss
                </Button>
              </>
            )}
            {note.status === "active" && (
              <>
                <Button variant="secondary" busy={busy} onClick={() => setDraft(draftFrom(note))}>
                  Edit
                </Button>
                <Button variant="danger" busy={busy} onClick={() => setNoteStatus(note, "retired")}>
                  Archive
                </Button>
              </>
            )}
          </HStack>
        )}
        {notice && <Banner status="warning" role="alert" title={notice} />}
        {actionError && <ErrorBanner message={actionError} />}
        {draft && canWrite && note.status === "active" && (
          <Card role="region" aria-label="Edit note">
            <VStack gap={3}>
              <Heading level={3}>Edit note</Heading>
              <NoteForm
                draft={draft}
                busy={busy}
                allowException={false}
                onChange={setDraft}
                onSubmit={() => saveEdit(note, draft)}
                submitLabel="Save changes"
              />
              <HStack>
                <Button variant="ghost" onClick={() => setDraft(null)}>
                  Cancel
                </Button>
              </HStack>
            </VStack>
          </Card>
        )}
        <Card role="region" aria-label="The lesson">
          <VStack gap={2}>
            <Heading level={3}>{note.kind === "avoid" ? "What to avoid" : "How to do it"}</Heading>
            <Text as="p" xstyle={styles.body}>
              {note.body}
            </Text>
            {note.why && (
              <Text as="p" type="supporting">
                Why: {note.why}
              </Text>
            )}
            {(note.applies_to || []).length > 0 && (
              <VStack gap={1}>
                <Text type="label">Applies to</Text>
                <HStack as="ul" gap={1} wrap="wrap" aria-label="Applies to" xstyle={styles.plainList}>
                  {note.applies_to.map((item) => (
                    <HStack as="li" key={item}>
                      <Token size="sm" label={item} />
                    </HStack>
                  ))}
                </HStack>
              </VStack>
            )}
          </VStack>
        </Card>
        {draftedFrom.length > 0 && (
          <Card role="region" aria-label="Where it came from">
            <VStack gap={2}>
              <Heading level={3}>Where it came from</Heading>
              {draftedFrom.map((view) => (
                <VStack key={view.key} gap={0.5}>
                  <Text weight="medium">{view.headline}</Text>
                  {view.detail && <Text type="supporting">{view.detail}</Text>}
                  {view.link && <NoteLinkView link={view.link} />}
                </VStack>
              ))}
            </VStack>
          </Card>
        )}
        <Card role="region" aria-label="Evidence">
          <VStack gap={2}>
            <Heading level={3}>Evidence</Heading>
            {rows.length === 0 ? (
              <Text type="supporting">No tickets or pull requests recorded.</Text>
            ) : (
              <List density="compact" hasDividers aria-label="Evidence items">
                {rows.map((row) => (
                  <ListItem
                    key={row.key}
                    label={
                      <HStack gap={2} align="center" wrap="wrap">
                        {row.text && <Text>{row.text}</Text>}
                        {row.link && <NoteLinkView link={row.link} />}
                      </HStack>
                    }
                    description={row.note || undefined}
                  />
                ))}
              </List>
            )}
          </VStack>
        </Card>
        <Card role="region" aria-label="About this note">
          <VStack gap={2}>
            <Heading level={3}>About this note</Heading>
            <MetadataList>
              <MetadataListItem label="Scope">{scopeWords({ scope: note.scope, project_key: projectKey })}</MetadataListItem>
              {note.scope === "project" && (
                <MetadataListItem label="Project">
                  {detail.project ? `${detail.project.key} · ${detail.project.name}` : projectKey || "Not recorded"}
                </MetadataListItem>
              )}
              <MetadataListItem label="Source">{sourceWords(note.source)}</MetadataListItem>
              <MetadataListItem label="Used in">{useCountWords(note.use_count)}</MetadataListItem>
              {actorLabel(note.proposed_by) ? <MetadataListItem label="Suggested by">{actorWords(note.proposed_by)}</MetadataListItem> : null}
              {actorLabel(note.approved_by) ? <MetadataListItem label="Approved by">{actorWords(note.approved_by)}</MetadataListItem> : null}
              {relativeTime(note.created_at) ? (
                <MetadataListItem label="Created">
                  <NoteTime iso={note.created_at} />
                </MetadataListItem>
              ) : null}
              {relativeTime(note.updated_at) ? (
                <MetadataListItem label="Updated">
                  <NoteTime iso={note.updated_at} />
                </MetadataListItem>
              ) : null}
            </MetadataList>
          </VStack>
        </Card>
        <Card role="region" aria-label="Version history">
          <VStack gap={2}>
            <Heading level={3}>Version history</Heading>
            {(detail.versions || []).length === 0 ? (
              <Text type="supporting">No earlier versions.</Text>
            ) : (
              <List density="compact" hasDividers>
                {detail.versions.map((item) => (
                  <ListItem
                    key={item.version}
                    label={[`Version ${item.version}`, actorLabel(item.changed_by), item.change_reason].filter(Boolean).join(" · ")}
                    description={item.created_at ? <NoteTime iso={item.created_at} /> : undefined}
                  />
                ))}
              </List>
            )}
          </VStack>
        </Card>
        <Collapsible defaultIsOpen={false} trigger={<Text type="supporting">Technical details</Text>}>
          <MetadataList>
            <MetadataListItem label="Note id">
              <Text type="code" xstyle={styles.wrap}>{note.id}</Text>
            </MetadataListItem>
            <MetadataListItem label="Version">{String(note.version)}</MetadataListItem>
            <MetadataListItem label="Status">{note.status}</MetadataListItem>
            <MetadataListItem label="Source">{note.source || "none"}</MetadataListItem>
            {evidence.length > 0 ? (
              <MetadataListItem label="Evidence refs">
                <VStack gap={0.5}>
                  {evidence.map((item, index) => (
                    <Text key={index} type="code" xstyle={styles.wrap}>
                      {[item.type, item.ref, item.url].filter(Boolean).join(" ")}
                    </Text>
                  ))}
                </VStack>
              </MetadataListItem>
            ) : null}
          </MetadataList>
        </Collapsible>
      </VStack>
    );
  }

  const phoneDetail = !desktop && Boolean(noteId);

  return (
    <HStack className="split memory-split" gap={0}>
      {(desktop || !phoneDetail) && (
        <aside className="split-list" aria-label="Notes list">
          {listPane}
        </aside>
      )}
      {(desktop || phoneDetail) && (
        <VStack as="section" className="split-detail" gap={3} aria-label="Note">
          {phoneDetail && (
            <HStack>
              <Button
                variant="ghost"
                size="sm"
                type="button"
                icon={<ArrowLeft size={16} aria-hidden="true" />}
                onClick={() => onSelect(null)}
              >
                Back
              </Button>
            </HStack>
          )}
          {renderDetail()}
        </VStack>
      )}
    </HStack>
  );
}
