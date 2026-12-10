import * as stylex from "@stylexjs/stylex";
import { Badge } from "@astryxdesign/core/Badge";
import { colorVars, fontWeightVars } from "@astryxdesign/core/theme/tokens.stylex";

export type BadgeTone = "error" | "warning" | "success" | "neutral";

/** The soft status look of the Inbox and Live → Now: a tinted fill with dark text (>= 4.5:1). */
const styles = stylex.create({
  base: { fontWeight: fontWeightVars["--font-weight-semibold"], whiteSpace: "nowrap" },
  error: { backgroundColor: colorVars["--color-error-muted"], color: colorVars["--color-on-error-muted"] },
  warning: { backgroundColor: colorVars["--color-warning-muted"], color: colorVars["--color-on-warning-muted"] },
  success: { backgroundColor: colorVars["--color-success-muted"], color: colorVars["--color-on-success-muted"] },
  neutral: { backgroundColor: colorVars["--color-background-muted"], color: colorVars["--color-text-secondary"] },
});

/** A status badge in the soft tone: the semantic variant (data-variant) with a tinted fill. */
export function ToneBadge({ tone, label }: { tone: BadgeTone; label: string }) {
  return <Badge variant={tone} label={label} xstyle={[styles.base, styles[tone]]} />;
}
