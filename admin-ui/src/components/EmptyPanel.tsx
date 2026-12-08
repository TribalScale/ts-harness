import type { ReactNode } from "react";
import { EmptyState } from "@astryxdesign/core/EmptyState";

/**
 * Shared empty state (Astryx EmptyState): a title saying what is empty, one line on why or what
 * to do, and an optional action (one Button). `compact` for side panels and narrow lists.
 *
 *   <EmptyPanel title="No delivery programs" description="Start one from Chat." />
 */
export function EmptyPanel({
  title,
  description,
  action,
  compact = false,
  headingLevel = 3,
}: {
  title: string;
  description?: string;
  action?: ReactNode;
  compact?: boolean;
  headingLevel?: 2 | 3 | 4;
}) {
  return <EmptyState title={title} description={description} actions={action} isCompact={compact} headingLevel={headingLevel} />;
}
