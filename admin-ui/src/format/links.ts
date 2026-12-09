/**
 * Short, readable names for the links the console shows: "PR #34 in org/web" instead of a bare
 * GitHub URL, "PROJ-12" instead of a Jira browse URL, and a host-and-path short form for the rest.
 */

const TICKET_KEY = /^[A-Z][A-Z0-9]+-\d+$/;

export function isTicketKey(value: unknown): value is string {
  return typeof value === "string" && TICKET_KEY.test(value.trim());
}

/** "PR #34 in org/web" for a GitHub (or GitHub-like) pull request URL, else "". */
export function pullRequestName(url: string): string {
  const match = /^https?:\/\/[^/]+\/([^/\s]+\/[^/\s]+)\/pulls?\/(\d+)/.exec(url.trim());
  return match ? `PR #${match[2]} in ${match[1]}` : "";
}

/** "PROJ-12" for a Jira browse URL, else "". */
export function ticketFromUrl(url: string): string {
  const match = /\/browse\/([A-Z][A-Z0-9]+-\d+)/.exec(url);
  return match ? match[1] : "";
}

/** "github.com/org/web/actions/runs/1" style short form, at most *max* characters. */
export function shortUrl(url: string, max = 48): string {
  let text = url.trim();
  try {
    const parsed = new URL(text);
    text = `${parsed.host}${parsed.pathname === "/" ? "" : parsed.pathname}`.replace(/\/$/, "");
  } catch {
    // not a full URL: shorten as it is
  }
  return text.length > max ? `${text.slice(0, max - 1)}…` : text;
}

/** The best plain name for a URL. */
export function linkName(url: string): string {
  return pullRequestName(url) || ticketFromUrl(url) || shortUrl(url);
}

/** A long id cut to its first 8 characters, the way people quote them. */
export function shortId(id: string): string {
  const text = String(id || "").trim();
  return /^[0-9a-f]{8}-[0-9a-f-]{20,}$/i.test(text) || text.length > 24 ? text.slice(0, 8) : text;
}

export type TextPart = { text: string } | { text: string; href: string };

/** Splits text into plain runs and web links, so links stay clickable in a message. */
export function linkifyText(text: string): TextPart[] {
  const parts: TextPart[] = [];
  const pattern = /https?:\/\/[^\s<>()"']+/g;
  let last = 0;
  for (const match of text.matchAll(pattern)) {
    let url = match[0];
    // Sentence punctuation right after a link is not part of it.
    const trailing = /[.,;:!?]+$/.exec(url)?.[0] || "";
    if (trailing) url = url.slice(0, -trailing.length);
    const start = match.index ?? 0;
    if (start > last) parts.push({ text: text.slice(last, start) });
    parts.push({ text: url, href: url });
    last = start + url.length;
  }
  if (last < text.length) parts.push({ text: text.slice(last) });
  return parts;
}
