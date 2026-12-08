/**
 * Shared duration wording for the console: "40 s", "5 m 50 s", "2 h 10 m", "3 d 04 h".
 * Under an hour keeps the seconds, under a day keeps the minutes, and from a day up keeps the
 * hours, so a value never reads as more precise than is useful.
 */
export function formatDuration(seconds: number | null | undefined): string {
  const s = Math.max(0, Math.round(Number(seconds) || 0));
  if (s < 60) return `${s} s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m} m ${String(s % 60).padStart(2, "0")} s`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h} h ${String(m % 60).padStart(2, "0")} m`;
  return `${Math.floor(h / 24)} d ${String(h % 24).padStart(2, "0")} h`;
}

/** Seconds from an ISO time until ``now`` (0 for a missing, unreadable or future time). */
export function secondsSince(iso: string | null | undefined, now: number = Date.now()): number {
  if (!iso) return 0;
  const at = new Date(iso).getTime();
  if (Number.isNaN(at)) return 0;
  return Math.max(0, Math.round((now - at) / 1000));
}

/** "Waiting 2 h 10 m" for a time in the past, or "" when the time is unknown. */
export function waitedText(iso: string | null | undefined, now: number = Date.now(), verb = "Waiting"): string {
  if (!iso || Number.isNaN(new Date(iso).getTime())) return "";
  return `${verb} ${formatDuration(secondsSince(iso, now))}`;
}
