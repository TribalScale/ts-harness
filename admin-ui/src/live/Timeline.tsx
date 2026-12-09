import * as stylex from "@stylexjs/stylex";
import { HStack } from "@astryxdesign/core/HStack";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { colorVars, radiusVars, spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import type { TimelineBar } from "../api/types";
import { categoryTone, toneStyle } from "./TimeBar";

export const CATEGORY_LABELS: Record<TimelineBar["category"], string> = {
  coding: "Coding",
  ci: "CI checks",
  review: "Code review",
  qa: "QA",
  merge: "Waiting for merge",
  decision: "Waiting for a decision",
  paused: "Paused",
  other: "Other",
};

/** "3h 05m", "12m", "40s". */
export function formatDuration(seconds: number): string {
  const s = Math.max(0, Math.round(seconds || 0));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m`;
  const h = Math.floor(m / 60);
  if (h < 48) return `${h}h ${String(m % 60).padStart(2, "0")}m`;
  return `${Math.floor(h / 24)}d ${h % 24}h`;
}

const pulse = stylex.keyframes({ "50%": { opacity: 0.55 } });

const styles = stylex.create({
  list: { listStyle: "none", margin: 0, padding: 0 },
  row: {
    display: "grid",
    gap: spacingVars["--spacing-2"],
    gridTemplateColumns: {
      default: "9rem minmax(0, 1fr) 4.5rem",
      "@media (max-width: 640px)": "6rem minmax(0, 1fr) 3.5rem",
    },
    alignItems: "center",
  },
  track: {
    position: "relative",
    height: "0.7rem",
    borderRadius: radiusVars["--radius-inner"],
    backgroundColor: colorVars["--color-background-muted"],
  },
  bar: (left: number, width: number) => ({
    position: "absolute",
    top: 0,
    bottom: 0,
    left: `${left}%`,
    width: `${width}%`,
    borderRadius: radiusVars["--radius-inner"],
  }),
  open: {
    animationName: { default: pulse, "@media (prefers-reduced-motion: reduce)": "none" },
    animationDuration: "1.6s",
    animationTimingFunction: "ease-in-out",
    animationIterationCount: "infinite",
  },
});

/** One horizontal bar per step run, scaled to the ticket's whole span; revisions show as repeat runs. */
export function Timeline({ bars, label }: { bars: TimelineBar[]; label: string }) {
  if (!bars.length) return <Text type="supporting">Nothing has run yet.</Text>;
  const starts = bars.map((b) => Date.parse(b.start)).filter((n) => !Number.isNaN(n));
  const ends = bars.map((b) => Date.parse(b.end)).filter((n) => !Number.isNaN(n));
  const min = Math.min(...starts);
  const span = Math.max(1, Math.max(...ends) - min);
  return (
    <VStack as="ol" gap={0.5} aria-label={label} xstyle={styles.list}>
      {bars.map((bar) => {
        const left = ((Date.parse(bar.start) - min) / span) * 100;
        const width = Math.max(0.8, ((Date.parse(bar.end) - Date.parse(bar.start)) / span) * 100);
        return (
          <li key={bar.task_id} {...stylex.props(styles.row)}>
            <Text type="supporting" maxLines={1}>
              {bar.label}
              {bar.run > 1 ? ` (run ${bar.run})` : ""}
            </Text>
            <HStack xstyle={styles.track}>
              <span
                data-category={bar.category}
                title={`${CATEGORY_LABELS[bar.category]}: ${formatDuration(bar.seconds)}`}
                {...stylex.props(styles.bar(left, Math.min(100 - left, width)), toneStyle(categoryTone(bar.category)), bar.open && styles.open)}
              />
            </HStack>
            <Text type="supporting" hasTabularNumbers justify="end">
              {formatDuration(bar.seconds)}
            </Text>
          </li>
        );
      })}
    </VStack>
  );
}
