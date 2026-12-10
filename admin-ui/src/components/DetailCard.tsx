import type { ReactNode } from "react";
import { Card } from "@astryxdesign/core/Card";
import { VStack } from "@astryxdesign/core/VStack";
import { SectionLabel } from "./SectionLabel";

/**
 * One part of an item's detail (Inbox, improvement proposals): a bordered card under a small
 * upper-case heading. `label` names it as a region for assistive tech and tests.
 */
export function DetailCard({
  title,
  label,
  children,
}: {
  title?: ReactNode;
  label?: string;
  children: ReactNode;
}) {
  return (
    <Card padding={4} role={label ? "region" : undefined} aria-label={label}>
      <VStack as="section" gap={1.5}>
        {title !== undefined && <SectionLabel level={3}>{title}</SectionLabel>}
        {children}
      </VStack>
    </Card>
  );
}
