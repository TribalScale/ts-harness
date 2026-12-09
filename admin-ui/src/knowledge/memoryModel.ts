/**
 * Presentation logic for the Memory page: note statuses as badges, where a note came from in
 * plain words, and its evidence as readable links (ticket keys, "PR #34 in org/web", programs)
 * instead of raw workflow ids and bare URLs. The wording matches how the Inbox shows lessons.
 */
import type { BadgeVariant } from "@astryxdesign/core/Badge";
import type { KnowledgeEvidence, KnowledgeNote } from "../api/types";
import { isTicketKey, linkName, pullRequestName, shortId } from "../format/links";

export type NoteStatus = KnowledgeNote["status"];

export const NOTE_STATUS: Record<NoteStatus, { label: string; variant: BadgeVariant }> = {
  proposed: { label: "Suggested", variant: "orange" },
  active: { label: "In use", variant: "green" },
  retired: { label: "Archived", variant: "neutral" },
  rejected: { label: "Dismissed", variant: "red" },
};

/** Filter options, in the order people look for them. */
export const STATUS_OPTIONS: { value: NoteStatus; label: string }[] = [
  { value: "proposed", label: NOTE_STATUS.proposed.label },
  { value: "active", label: NOTE_STATUS.active.label },
  { value: "retired", label: NOTE_STATUS.retired.label },
  { value: "rejected", label: NOTE_STATUS.rejected.label },
];

export const KIND_LABEL: Record<KnowledgeNote["kind"], string> = { avoid: "Avoid", howto: "How to" };

export function statusBadge(status: string): { label: string; variant: BadgeVariant } {
  return NOTE_STATUS[status as NoteStatus] || { label: humanize(status) || "Unknown", variant: "neutral" };
}

export function kindLabel(kind: string): string {
  return KIND_LABEL[kind as KnowledgeNote["kind"]] || humanize(kind);
}

/** "Every project" for an org-wide note, "Project PROJ" for one project's note. */
export function scopeWords(note: { scope: string; project_key?: string | null }): string {
  if (note.scope === "org") return "Every project";
  return note.project_key ? `Project ${note.project_key}` : "One project";
}

const SOURCE_WORDS: Record<string, string> = {
  manual: "Written by a person",
  drafted: "Drafted from recent tickets",
  review: "Added from a review",
  agent: "Suggested by the harness",
};

/** The note's `source` field in words. */
export function sourceWords(source: string | null | undefined): string {
  const key = String(source || "").trim();
  if (!key) return "Not recorded";
  return SOURCE_WORDS[key] || humanize(key);
}

/** Actor ids the harness itself writes (agents, the improver, the workflow runner, reviews). */
const INTERNAL_ACTORS = new Set(["agent", "harness", "system", "review", "reviewer", "workflow-runner", "harness-improver"]);
const INTERNAL_ACTOR_PATTERN = /(^|[-_:])(agent|improver|runner|bot|harness|reviewer|worker)([-_:]|$)|\[bot\]$/i;

/**
 * Who suggested, approved or changed a note, in words: a person's name or email as written,
 * "the harness" for an internal agent id (`harness-improver`, `coding-agent`, ...), "an admin"
 * for the console's anonymous `admin` default, "" when nothing is recorded.
 */
export function actorWords(actor: string | null | undefined): string {
  const value = String(actor || "").trim();
  if (!value) return "";
  if (value.includes("@") || /\s/.test(value)) return value;
  const key = value.toLowerCase();
  if (key === "admin") return "an admin";
  if (INTERNAL_ACTORS.has(key) || INTERNAL_ACTOR_PATTERN.test(key)) return "the harness";
  return value;
}

/** Same as actorWords, capitalised for the start of a line ("The harness", "An admin"). */
export function actorLabel(actor: string | null | undefined): string {
  const words = actorWords(actor);
  return words === "the harness" || words === "an admin" ? words.charAt(0).toUpperCase() + words.slice(1) : words;
}

/** How many runs used the note, after "Used in": "1 run", "3 runs", or "No runs yet". */
export function useCountWords(count: number | null | undefined): string {
  const runs = Number(count) || 0;
  if (runs <= 0) return "No runs yet";
  return `${runs} ${runs === 1 ? "run" : "runs"}`;
}

/** What each kind of weekly-review pattern is about (the `digest:<kind>:<detail>` refs). */
const DIGEST_TOPIC: Record<string, string> = {
  arbiter: "stuck tickets",
  stuck: "tickets that waited for a person",
  review: "code review findings",
  qa: "QA failures",
  repeated: "findings that came back after a revision",
  ci: "failed CI checks",
  readiness: "tickets that were not ready to build",
  intervention: "tickets where a person had to step in",
  post_merge: "problems found after a merge",
};

/** What a failed episode was, for `kind: problem` excerpts (same words as the Inbox). */
const EPISODE_KIND: Record<string, string> = {
  failed_run: "a coding run that failed",
  revision_limit: "a ticket that used all its revisions",
  run_limit: "a ticket that reached the limit of coding runs",
  conflicting_feedback: "a reviewer and tests that disagreed",
  disputed_upheld: "a reviewer and tests that disagreed",
  run: "a coding run",
};

export interface NoteLink {
  label: string;
  href: string;
  external: boolean;
}

export interface DraftedFromView {
  key: string;
  headline: string;
  detail: string;
  link: NoteLink | null;
}

function humanize(value: string): string {
  const text = String(value || "").replace(/[-_:]+/g, " ").trim();
  return text ? text[0].toUpperCase() + text.slice(1) : "";
}

function webLink(url: string | undefined): NoteLink | null {
  const value = String(url || "").trim();
  if (!/^https?:\/\//.test(value)) return null;
  return { label: linkName(value), href: value, external: true };
}

/** "failed_run: the build broke" -> "From a coding run that failed: the build broke". */
export function episodeWords(excerpt: string): string {
  const match = /^([a-z_]+):\s*(.*)$/s.exec(String(excerpt || "").trim());
  if (!match) return String(excerpt || "").trim();
  const kind = EPISODE_KIND[match[1]] || match[1].replace(/_/g, " ");
  return match[2] ? `From ${kind}: ${match[2]}` : `From ${kind}`;
}

/**
 * Where a drafted note came from, in words.
 *
 *   digest:arbiter:agent-off-track  ->  "Drafted from the weekly review of stuck tickets",
 *                                       "5 tickets showed “agent off track”"
 *   <workflow id> + "failed_run: …" ->  "Drafted from a ticket's coding run",
 *                                       "From a coding run that failed: …"
 */
export function draftedFromWords(item: KnowledgeEvidence, index = 0): DraftedFromView {
  const ref = String(item.ref || "").trim();
  const excerpt = String(item.excerpt || "").trim();
  const link = webLink(item.url);
  const key = `${ref}-${index}`;
  if (ref.startsWith("digest:")) {
    const [, kind = "", ...rest] = ref.split(":");
    const topic = DIGEST_TOPIC[kind] || "recent tickets";
    const pattern = rest.join(" ").replace(/[-_]+/g, " ").trim();
    const count = /^(\d+)\s+tickets?\b/.exec(excerpt)?.[1];
    let detail = "";
    if (pattern && count) detail = `${count} ticket${count === "1" ? "" : "s"} showed “${pattern}”`;
    else if (pattern) detail = `Pattern: ${pattern}`;
    else if (count) detail = `${count} ticket${count === "1" ? "" : "s"}`;
    return { key, headline: `Drafted from the weekly review of ${topic}`, detail, link };
  }
  if (!ref || /^[0-9a-f]{8}-[0-9a-f-]{20,}$/i.test(ref) || /^wf[-_]/i.test(ref) || /^run\b/i.test(ref)) {
    return { key, headline: "Drafted from a ticket's coding run", detail: episodeWords(excerpt), link };
  }
  return { key, headline: `Drafted from ${ref}`, detail: episodeWords(excerpt), link };
}

export interface EvidenceView {
  key: string;
  /** What it is, in words: "Ticket PROJ-12", "Review comment on PR #7 in org/api". */
  text: string;
  link: NoteLink | null;
  /** A quoted excerpt or short extra fact, when there is one. */
  note: string;
}

function prCommentText(ref: string): string {
  const match = /^([^\s#]+\/[^\s#]+)#(\d+)$/.exec(ref);
  return match ? `Review comment on PR #${match[2]} in ${match[1]}` : "Review comment";
}

/**
 * Evidence rows people can read and follow. A workflow row carries its ticket key and takes the
 * pull request listed right after it (that is how the weekly review records a ticket), the
 * drafted-from row is left to its own section, and ids only appear when nothing better exists.
 */
export function evidenceRows(evidence: KnowledgeEvidence[]): EvidenceView[] {
  const rows: EvidenceView[] = [];
  const seen = new Set<string>();
  const push = (row: EvidenceView) => {
    const id = `${row.text}|${row.link?.href || ""}|${row.note}`;
    if (seen.has(id)) return;
    seen.add(id);
    rows.push(row);
  };
  for (let index = 0; index < evidence.length; index += 1) {
    const item = evidence[index] || {};
    const type = String(item.type || "").trim();
    const ref = String(item.ref || "").trim();
    const excerpt = String(item.excerpt || "").trim();
    const key = `${type}-${ref}-${index}`;
    if (type === "drafted_from") continue;
    if (type === "workflow") {
      const next = evidence[index + 1];
      let link = webLink(item.url);
      if (!link && next?.type === "pr" && webLink(next.url)) {
        link = webLink(next.url);
        index += 1;
      }
      const text = isTicketKey(excerpt) ? `Ticket ${excerpt}` : "A ticket's work";
      push({ key, text, link, note: isTicketKey(excerpt) || !excerpt ? "" : excerpt });
      continue;
    }
    if (type === "pr") {
      const link = webLink(item.url);
      push({ key, text: link && pullRequestName(link.href) ? "" : "Pull request", link, note: excerpt });
      continue;
    }
    if (type === "program" && ref) {
      push({
        key,
        text: "Program",
        link: { label: "Open program", href: `#/programs/${encodeURIComponent(ref)}`, external: false },
        note: excerpt,
      });
      continue;
    }
    if (type === "task") {
      const kind = EPISODE_KIND[excerpt] || (excerpt ? excerpt.replace(/_/g, " ") : "");
      push({ key, text: kind ? `A step: ${kind}` : "A step", link: webLink(item.url), note: "" });
      continue;
    }
    const link = webLink(item.url);
    const rawUrl = !link && item.url ? String(item.url).trim() : "";
    let text: string;
    if (type === "pr_comment") text = prCommentText(ref);
    else text = [humanize(type) || "Evidence", ref ? shortId(ref) : ""].filter(Boolean).join(" ");
    if (rawUrl) text = `${text} (${rawUrl})`;
    push({ key, text, link, note: excerpt });
  }
  return rows;
}
