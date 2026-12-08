// ESC-prefixed control sequences (colours, cursor moves, OSC titles), and the bare "[0m" /
// "[1;31m" left behind when a log was copied without its ESC byte.
// eslint-disable-next-line no-control-regex
const ESCAPED = /\u001b(?:\[[0-?]*[ -/]*[@-~]|\][^\u0007\u001b]*(?:\u0007|\u001b\\)|[@-Z\\-_])/g;
const BARE_SGR = /\[(?:\d{1,3}(?:;\d{1,3})*)?m/g;

/** Raw run output without terminal escape codes, safe to show as text. */
export function stripAnsi(text: string | null | undefined): string {
  return String(text ?? "").replace(ESCAPED, "").replace(BARE_SGR, "");
}
