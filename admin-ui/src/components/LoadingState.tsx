import { Skeleton } from "@astryxdesign/core/Skeleton";
import { Spinner } from "@astryxdesign/core/Spinner";
import { Stack } from "@astryxdesign/core/Stack";
import { Text } from "@astryxdesign/core/Text";

/**
 * Shared loading states (Astryx, no page CSS). Use them wherever a page or panel waits for data,
 * instead of rendering nothing:
 *
 * - `<LoadingState label="Loading programs" />` for a page body or a panel whose shape is unknown
 *   (`size="page"` gives it room in an empty page body, `size="inline"` sits in a line of text).
 * - `<SkeletonRows label="Loading sessions" rows={4} />` for a list whose rows will appear in place.
 *
 * Both are a polite live region (`role="status"`, `aria-busy`), so screen readers hear the label
 * once without being interrupted. Astryx's Spinner and Skeleton slow or stop their animation
 * under prefers-reduced-motion.
 */
export type LoadingSize = "page" | "panel" | "inline";

const MIN_HEIGHT: Record<LoadingSize, number | undefined> = {
  page: 240,
  panel: 96,
  inline: undefined,
};

export function LoadingState({ label, size = "panel" }: { label: string; size?: LoadingSize }) {
  if (size === "inline") {
    return (
      <Stack as="span" direction="horizontal" gap={2} align="center" role="status" aria-live="polite" aria-busy="true">
        <Spinner size="sm" label={label} />
      </Stack>
    );
  }
  return (
    <Stack
      role="status"
      aria-live="polite"
      aria-busy="true"
      align="center"
      vAlign="center"
      padding={4}
      minHeight={MIN_HEIGHT[size]}
      data-loading-state={size}
    >
      <Spinner size={size === "page" ? "lg" : "md"} label={label} />
    </Stack>
  );
}

/**
 * Placeholder rows for a list that is loading, under a small visible label (the rows are hidden
 * from assistive tech, and under reduced motion their pulse holds at its faintest step).
 */
export function SkeletonRows({ label, rows = 3, rowHeight = 44 }: { label: string; rows?: number; rowHeight?: number }) {
  return (
    <Stack role="status" aria-live="polite" aria-busy="true" gap={2} paddingBlock={2} data-loading-state="rows">
      <Text type="supporting">{label}</Text>
      {Array.from({ length: rows }, (_, index) => (
        <Skeleton key={index} index={index} height={rowHeight} radius={2} />
      ))}
    </Stack>
  );
}
