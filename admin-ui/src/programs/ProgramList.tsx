import { useEffect, useState } from "react";
import { Collapsible } from "@astryxdesign/core/Collapsible";
import { Heading } from "@astryxdesign/core/Heading";
import { List, ListItem } from "@astryxdesign/core/List";
import { Selector } from "@astryxdesign/core/Selector";
import { HStack, Stack } from "@astryxdesign/core/Stack";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import type { PortfolioFilters, ProgramSummary } from "../api/types";
import { Button } from "../components/Button";
import { EmptyPanel } from "../components/EmptyPanel";
import { SkeletonRows } from "../components/LoadingState";
import { PageState } from "../components/PageState";
import { StatusPill } from "../components/StatusPill";
import { useMediaQuery } from "../layout/useMediaQuery";
import {
  ownerLabel,
  phaseLabel,
  programStatusLabel,
  programStatusTone,
  programTitle,
  relativeTime,
  waitingLabel,
} from "./programFormat";

export const STATUS_OPTIONS: Array<{ value: string; label: string }> = [
  { value: "", label: "Any status" },
  { value: "running", label: "Running" },
  { value: "blocked", label: "Blocked" },
  { value: "failed", label: "Failed" },
  { value: "succeeded", label: "Done" },
  { value: "cancelled", label: "Cancelled" },
];

function humanize(value?: string): string {
  return String(value || "").replace(/_/g, " ");
}

function activeFilterCount(filters: PortfolioFilters): number {
  return [filters.status, filters.phase.trim(), filters.owner.trim(), Number(filters.waitingHours) > 0 ? "x" : ""].filter(
    Boolean,
  ).length;
}

/** The one-line facts under a program's title: phase, who started it, when, and what it waits on. */
export function programMeta(program: ProgramSummary, now: number = Date.now()): string[] {
  const parts: string[] = [];
  if (program.current_phase) parts.push(phaseLabel(program.current_phase));
  parts.push(ownerLabel(program.owner));
  const updated = relativeTime(program.updated_at, now);
  if (updated) parts.push(`Updated ${updated}`);
  if (program.project_id) parts.push(`Project ${program.project_id}`);
  if (program.child_count) parts.push(`${program.child_count} child programs`);
  return parts;
}

function FilterForm({
  filters,
  onApply,
}: {
  filters: PortfolioFilters;
  onApply: (filters: PortfolioFilters) => void;
}) {
  const [draft, setDraft] = useState<PortfolioFilters>(filters);
  useEffect(() => setDraft(filters), [filters]);

  return (
    <form
      aria-label="Portfolio filters"
      onSubmit={(event) => {
        event.preventDefault();
        onApply(draft);
      }}
    >
      <Stack gap={3} paddingBlock={2}>
        <HStack gap={3} wrap="wrap" align="end">
          <Selector
            label="Status"
            options={STATUS_OPTIONS.map((option) => ({ value: option.value || "any", label: option.label }))}
            value={draft.status || "any"}
            onChange={(value) => setDraft((prev) => ({ ...prev, status: value === "any" ? "" : value }))}
            presentation="adaptive"
            width={150}
          />
          <TextInput
            label="Phase"
            placeholder="e.g. implement"
            value={draft.phase}
            onChange={(value) => setDraft((prev) => ({ ...prev, phase: value }))}
            width={150}
          />
          <TextInput
            label="Started by"
            placeholder="Name or email"
            value={draft.owner}
            onChange={(value) => setDraft((prev) => ({ ...prev, owner: value }))}
            width={150}
          />
          <TextInput
            label="Waiting over (hours)"
            inputMode="numeric"
            placeholder="e.g. 24"
            value={draft.waitingHours}
            onChange={(value) => setDraft((prev) => ({ ...prev, waitingHours: value.replace(/[^0-9.]/g, "") }))}
            width={150}
          />
        </HStack>
        <HStack gap={2} wrap="wrap">
          <Button variant="primary" size="sm" type="submit">
            Apply filters
          </Button>
          {activeFilterCount(filters) > 0 && (
            <Button
              variant="ghost"
              size="sm"
              type="button"
              onClick={() => onApply({ status: "", phase: "", owner: "", waitingHours: "" })}
            >
              Clear filters
            </Button>
          )}
        </HStack>
      </Stack>
    </form>
  );
}

export function ProgramList({
  programs,
  selectedId,
  loading,
  error,
  filters,
  onFilters,
  onRefresh,
  onSelect,
}: {
  programs: ProgramSummary[];
  selectedId?: string;
  loading: boolean;
  error: string | null;
  filters: PortfolioFilters;
  onFilters: (filters: PortfolioFilters) => void;
  onRefresh: () => void;
  onSelect: (id: string) => void;
}) {
  const desktop = useMediaQuery("(min-width: 1024px)");
  const count = activeFilterCount(filters);
  const now = Date.now();

  return (
    <Stack gap={3} padding={4}>
      <HStack justify="between" align="center" gap={2}>
        <Heading level={2}>Programs</Heading>
        <Button variant="ghost" size="sm" type="button" busy={loading && programs.length > 0} onClick={onRefresh}>
          Refresh
        </Button>
      </HStack>
      <Collapsible
        key={desktop ? "desktop" : "phone"}
        defaultIsOpen={desktop || count > 0}
        trigger={<Text weight="medium">{count ? `Filters (${count} on)` : "Filters"}</Text>}
      >
        <FilterForm filters={filters} onApply={onFilters} />
      </Collapsible>
      {loading && !programs.length && <SkeletonRows label="Loading programs" rows={4} rowHeight={64} />}
      {!loading && error && !programs.length && (
        <PageState kind="error" title="Unable to load programs" detail={error} onRetry={onRefresh} />
      )}
      {programs.length > 0 && (
        <List hasDividers density="balanced" edge="flush" header={<Text type="supporting">{programs.length === 1 ? "1 program" : `${programs.length} programs`}</Text>}>
          {programs.map((program) => {
            const title = programTitle(program);
            const waiting = waitingLabel(program.waiting_on_kind, program.wait_age_seconds);
            return (
              <ListItem
                key={program.id}
                itemKey={program.id}
                isSelected={selectedId === program.id}
                onClick={() => onSelect(program.id)}
                align="start"
                label={
                  <Text weight="semibold" maxLines={2} hasTruncateTooltip>
                    {title}
                  </Text>
                }
                description={
                  <Stack gap={1} paddingBlockStart={1}>
                    <HStack gap={1} wrap="wrap" align="center">
                      <StatusPill status={programStatusTone(program.status)} label={programStatusLabel(program)} />
                      {program.visibility === "public" && <StatusPill status="neutral" label="Public" />}
                      {program.visibility === "private" && <StatusPill status="muted" label="Private" />}
                      {program.escalated && <StatusPill status="warning" label="Escalated" />}
                    </HStack>
                    <Text type="supporting">{programMeta(program, now).join(" · ")}</Text>
                    {waiting && <Text type="supporting">{waiting}</Text>}
                    {program.recommended_action && program.recommended_action !== "none" && (
                      <Text type="supporting">Next: {humanize(program.recommended_action)}</Text>
                    )}
                  </Stack>
                }
              />
            );
          })}
        </List>
      )}
      {!loading && !error && !programs.length && (
        <EmptyPanel
          compact
          title={count ? "No programs match these filters" : "No delivery programs"}
          description={count ? "Clear the filters to see every program." : "Programs started from Chat or Workflows show up here."}
        />
      )}
    </Stack>
  );
}
