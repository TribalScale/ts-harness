/** Statuses that still mean the system is working, not waiting or finished. */
export const WORKING_ACTIVITY = ["running", "pending", "revising"] as const;

export function isWorkingActivity(status: string | null | undefined): boolean {
  return (WORKING_ACTIVITY as readonly string[]).includes(String(status || "").trim().toLowerCase());
}

/** What a working program status means, in words, for the thinking row. */
const ACTIVITY_WORDS: Record<(typeof WORKING_ACTIVITY)[number], string> = {
  pending: "Starting a program",
  running: "Working on the program",
  revising: "Revising the program",
};

export const DEFAULT_THINKING = "Thinking";

/**
 * The thinking row's words, without the trailing ellipsis. While a message is on its way the
 * assistant's current step wins ("Searching memory"), else plain "Thinking"; when no message is
 * pending but the conversation's program is still working, the program status says what is
 * happening.
 */
export function thinkingWords({
  sending,
  step,
  activity,
}: {
  sending: boolean;
  step: string;
  activity: string;
}): string {
  if (sending) return step || DEFAULT_THINKING;
  const status = String(activity || "").trim().toLowerCase() as keyof typeof ACTIVITY_WORDS;
  return ACTIVITY_WORDS[status] || DEFAULT_THINKING;
}

/** Long waits show how long they have taken, so a slow answer does not look frozen. */
export const ELAPSED_AFTER_SECONDS = 15;

/** "Thinking…" or, past 15 seconds, "Thinking… 20 s". */
export function thinkingLabel(words: string, elapsedSeconds: number): string {
  const base = `${words}…`;
  return elapsedSeconds >= ELAPSED_AFTER_SECONDS ? `${base} ${Math.floor(elapsedSeconds)} s` : base;
}
