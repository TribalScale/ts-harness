import * as stylex from "@stylexjs/stylex";
import { HStack } from "@astryxdesign/core/HStack";
import { colorVars, radiusVars } from "@astryxdesign/core/theme/tokens.stylex";

/**
 * Colours for kinds of work, shared by the Now tab's time split, the ticket story's totals, the
 * program board's totals and the timeline bars. Theme tokens only, so they follow the theme.
 */
const tones = stylex.create({
  accent: { backgroundColor: colorVars["--color-accent"] },
  warning: { backgroundColor: colorVars["--color-warning"] },
  success: { backgroundColor: colorVars["--color-success"] },
  error: { backgroundColor: colorVars["--color-error"] },
  purple: { backgroundColor: colorVars["--color-icon-purple"] },
  orange: { backgroundColor: colorVars["--color-icon-orange"] },
  gray: { backgroundColor: colorVars["--color-icon-secondary"] },
});

export type Tone = keyof typeof tones;

/** Kind of work -> colour. Unknown kinds read grey. */
const CATEGORY_TONE: Record<string, Tone> = {
  // Now tab time split
  setup: "gray",
  code: "accent",
  testing: "warning",
  waiting: "error",
  // Ticket story totals and board/timeline categories
  coding: "accent",
  queue: "gray",
  ci: "warning",
  review: "purple",
  qa: "success",
  you: "orange",
  merge: "error",
  decision: "orange",
  paused: "warning",
  other: "gray",
};

export function categoryTone(category: string): Tone {
  return CATEGORY_TONE[category] || "gray";
}

export function toneStyle(tone: Tone) {
  return tones[tone];
}

const styles = stylex.create({
  bar: {
    width: "100%",
    overflow: "hidden",
    borderRadius: radiusVars["--radius-full"],
    backgroundColor: colorVars["--color-background-muted"],
  },
  sm: { height: "0.5rem" },
  md: { height: "0.75rem" },
  part: (share: number) => ({ width: `${Math.max(1, share * 100)}%`, height: "100%", flexShrink: 0 }),
  swatch: {
    display: "inline-block",
    width: "0.7rem",
    height: "0.7rem",
    borderRadius: radiusVars["--radius-inner"],
    flexShrink: 0,
  },
});

export type BarPart = { key: string; share: number; category: string; title?: string };

/** A horizontal bar split by share (0..1) per kind of work; decorative unless a part has a title. */
export function SegmentBar({ parts, size = "md" }: { parts: BarPart[]; size?: "sm" | "md" }) {
  return (
    <HStack gap={0} aria-hidden="true" xstyle={[styles.bar, styles[size]]}>
      {parts.map((part) => (
        <span
          key={part.key}
          title={part.title}
          data-category={part.category}
          {...stylex.props(styles.part(part.share), tones[categoryTone(part.category)])}
        />
      ))}
    </HStack>
  );
}

/** The small colour square in a legend. */
export function Swatch({ category }: { category: string }) {
  return <span aria-hidden="true" {...stylex.props(styles.swatch, tones[categoryTone(category)])} />;
}
