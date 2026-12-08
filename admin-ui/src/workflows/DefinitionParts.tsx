/**
 * Shared presentation for the Workflows page (program definitions, workflow definitions and
 * fragments): the library rows, the read-only note for built-in definitions, a readable list of
 * the graph's steps, and a read-only view of a definition's fields instead of greyed-out forms.
 */
import { useEffect, useRef, useState, type ReactNode } from "react";
import * as stylex from "@stylexjs/stylex";
import { colorVars, radiusVars, spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { Banner } from "@astryxdesign/core/Banner";
import { Code } from "@astryxdesign/core/Code";
import { Collapsible } from "@astryxdesign/core/Collapsible";
import { Heading } from "@astryxdesign/core/Heading";
import { List, ListItem } from "@astryxdesign/core/List";
import { MetadataList, MetadataListItem } from "@astryxdesign/core/MetadataList";
import { HStack, Stack } from "@astryxdesign/core/Stack";
import { Text } from "@astryxdesign/core/Text";
import { Button } from "../components/Button";

const WIDE = "(min-width: 1024px)";

/** True on a wide screen (the split view's desktop breakpoint); true where matchMedia is missing. */
export function useWideScreen(): boolean {
  const supported = typeof window !== "undefined" && typeof window.matchMedia === "function";
  const [wide, setWide] = useState(() => (supported ? window.matchMedia(WIDE).matches : true));
  useEffect(() => {
    if (!supported) return;
    const media = window.matchMedia(WIDE);
    const update = () => setWide(media.matches);
    update();
    media.addEventListener?.("change", update);
    return () => media.removeEventListener?.("change", update);
  }, [supported]);
  return wide;
}

/** "built_in" -> "Built-in", "active" -> "Active", "draft" -> "Draft". */
export function definitionStatusLabel(status?: string | null): string {
  switch (String(status || "").toLowerCase()) {
    case "built_in":
      return "Built-in";
    case "active":
      return "Active";
    case "draft":
      return "Draft";
    default:
      return status ? status[0].toUpperCase() + status.slice(1).replace(/_/g, " ") : "Draft";
  }
}

/** The note shown on a definition that cannot be edited in place. */
export function readOnlyNoteText(status: string | null | undefined, canDuplicate: boolean): { title: string; description: string } {
  const what = String(status || "").toLowerCase() === "built_in" ? "Built-in, read only." : "Read only.";
  return {
    title: what,
    description: canDuplicate
      ? "Duplicate it to change it. Programs and workflows that use it now are not affected."
      : "It ships with the harness and cannot be changed here.",
  };
}

export function ReadOnlyNote({
  status,
  onDuplicate,
  busy = false,
  extra,
  description,
}: {
  status?: string | null;
  onDuplicate?: () => void;
  busy?: boolean;
  extra?: ReactNode;
  description?: string;
}) {
  const note = readOnlyNoteText(status, Boolean(onDuplicate));
  if (description) note.description = description;
  return (
    <Banner
      xstyle={builderStyles.noShrink}
      status="info"
      title={note.title}
      description={note.description}
      endContent={
        onDuplicate || extra ? (
          <HStack gap={2}>
            {extra}
            {onDuplicate && (
              <Button variant="secondary" size="sm" type="button" busy={busy} onClick={onDuplicate}>
                Duplicate
              </Button>
            )}
          </HStack>
        ) : undefined
      }
    />
  );
}

export interface DefinitionRowItem {
  key: string;
  name: string;
  /** The definition's id (program_type, workflow_type, fragment id): on hover only. */
  id: string;
  version?: string;
  detail?: string;
  selected: boolean;
  openLabel: string;
  onOpen: () => void;
  duplicateLabel?: string;
  onDuplicate?: () => void;
}

function DefinitionRow({ item }: { item: DefinitionRowItem }) {
  const openRef = useRef<HTMLButtonElement>(null);
  const facts = [item.version ? `Version ${item.version}` : "Not activated yet", item.detail].filter(Boolean).join(" · ");
  return (
    <ListItem
      itemKey={item.key}
      isSelected={item.selected}
      interactiveRef={openRef}
      align="center"
      label={
        <Text weight="semibold" maxLines={2}>
          <span title={item.id}>{item.name}</span>
        </Text>
      }
      description={facts}
      endContent={
        <HStack gap={1}>
          <Button ref={openRef} variant="secondary" size="sm" type="button" onClick={item.onOpen}>
            {item.openLabel}
          </Button>
          {item.onDuplicate && (
            <Button
              variant="ghost"
              size="sm"
              type="button"
              aria-label={item.duplicateLabel || `Duplicate ${item.id}`}
              onClick={item.onDuplicate}
            >
              Duplicate
            </Button>
          )}
        </HStack>
      }
    />
  );
}

/** A library of definitions as Astryx list rows: name (2 lines), version, open and duplicate. */
export function DefinitionList({ items, label }: { items: DefinitionRowItem[]; label: string }) {
  return (
    <List hasDividers edge="flush" header={<Text type="supporting">{label}</Text>}>
      {items.map((item) => (
        <DefinitionRow key={item.key} item={item} />
      ))}
    </List>
  );
}

/** The library header: title, one line of what it is, and its actions. */
export function LibraryHeader({ title, description, actions }: { title: string; description: string; actions?: ReactNode }) {
  return (
    <Stack gap={2}>
      <HStack justify="between" align="start" gap={2} wrap="wrap">
        <Heading level={2}>{title}</Heading>
        {actions && (
          <HStack gap={2} wrap="wrap">
            {actions}
          </HStack>
        )}
      </HStack>
      <Text type="supporting">{description}</Text>
    </Stack>
  );
}

export interface OutlineItem {
  id: string;
  name: string;
  detail?: string;
}

/** "deliver_work_order" -> "Deliver work order". */
export function readableId(value: string): string {
  const text = String(value || "").replace(/_/g, " ").trim();
  return text ? text[0].toUpperCase() + text.slice(1) : "";
}

/**
 * The graph's nodes as a readable list next to the canvas (and in place of it on a phone):
 * each step's name in words, what kind it is, and its id on hover.
 */
export function StepOutline({
  title,
  items,
  selectedId,
  onSelect,
}: {
  title: string;
  items: OutlineItem[];
  selectedId?: string;
  onSelect: (id: string) => void;
}) {
  return (
    <List
      hasDividers
      density="compact"
      edge="flush"
      listStyle="decimal"
      header={<Text type="label">{title}</Text>}
    >
      {items.map((item) => (
        <ListItem
          key={item.id}
          itemKey={item.id}
          isSelected={item.id === selectedId}
          onClick={() => onSelect(item.id)}
          align="first-line"
          label={
            <Text weight="medium">
              <span title={item.id}>{item.name}</span>
            </Text>
          }
          description={item.detail}
        />
      ))}
    </List>
  );
}

type Value = unknown;

function isEmpty(value: Value): boolean {
  if (value == null || value === "") return true;
  if (Array.isArray(value)) return value.length === 0;
  if (typeof value === "object") return Object.keys(value as object).length === 0;
  return false;
}

function renderValue(value: Value): ReactNode {
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "number") return String(value);
  if (typeof value === "string") return value;
  if (Array.isArray(value) && value.every((item) => typeof item !== "object" || item === null)) {
    return value.map(String).join(", ");
  }
  return <Code>{JSON.stringify(value)}</Code>;
}

/**
 * A definition object's fields as label/value rows, skipping empty ones, in place of a form
 * with every input disabled.
 */
export function ReadOnlyFields({
  title,
  value,
  labels = {},
  hide = [],
  emptyText = "Nothing set.",
}: {
  title: string;
  value: Record<string, Value> | null | undefined;
  labels?: Record<string, string>;
  hide?: string[];
  emptyText?: string;
}) {
  const entries = Object.entries(value || {}).filter(([key, item]) => !hide.includes(key) && !isEmpty(item));
  return (
    <Stack gap={2} as="section" aria-label={title}>
      <Heading level={3}>{title}</Heading>
      {entries.length ? (
        <MetadataList columns="single">
          {entries.map(([key, item]) => (
            <MetadataListItem key={key} label={labels[key] || readableId(key)}>
              {renderValue(item)}
            </MetadataListItem>
          ))}
        </MetadataList>
      ) : (
        <Text type="supporting">{emptyText}</Text>
      )}
    </Stack>
  );
}

/** The definition as JSON, folded away. */
export function JsonPreview({ label, value }: { label: string; value: unknown }) {
  return (
    <Collapsible trigger={<Text weight="medium">Definition as JSON</Text>}>
      <textarea aria-label={label} readOnly rows={14} value={JSON.stringify(value, null, 2)} />
    </Collapsible>
  );
}

/** "← Back to the list" on a phone, where the detail covers the list. */
export function BackToList({ label, onBack }: { label: string; onBack: () => void }) {
  const desktop = useWideScreen();
  if (desktop) return null;
  return (
    <HStack xstyle={builderStyles.noShrink}>
      <Button variant="ghost" size="sm" type="button" onClick={onBack}>
        {`← ${label}`}
      </Button>
    </HStack>
  );
}

/** The canvas beside the inspector on a wide screen; stacked (list, map, fields) on a phone. */
export function BuilderGrid({ children }: { children: ReactNode }) {
  const desktop = useWideScreen();
  if (desktop) return <div className="workflow-builder-grid">{children}</div>;
  return <Stack gap={3}>{children}</Stack>;
}

/** Fit the whole graph but never shrink nodes below a readable size (pan for the rest). */
export const READABLE_FIT = { padding: 0.15, minZoom: 0.75, maxZoom: 1.2 } as const;

export const nodeStyles = stylex.create({
  card: {
    display: "flex",
    flexDirection: "column",
    gap: spacingVars["--spacing-1"],
    minWidth: 200,
    maxWidth: 260,
    paddingBlock: spacingVars["--spacing-3"],
    paddingInline: spacingVars["--spacing-4"],
    borderWidth: 1,
    borderStyle: "solid",
    borderColor: colorVars["--color-border-emphasized"],
    borderRadius: radiusVars["--radius-container"],
    backgroundColor: colorVars["--color-background-card"],
    color: colorVars["--color-text-primary"],
    fontSize: 15,
    lineHeight: 1.35,
  },
  accent: {
    borderColor: colorVars["--color-accent"],
    backgroundColor: colorVars["--color-accent-muted"],
  },
  warn: {
    borderColor: colorVars["--color-border-warning"],
    backgroundColor: colorVars["--color-warning-muted"],
  },
  title: {
    fontWeight: 600,
    fontSize: 16,
  },
  meta: {
    color: colorVars["--color-text-secondary"],
    fontSize: 13,
  },
  id: {
    color: colorVars["--color-text-secondary"],
    fontSize: 12,
    fontFamily: "var(--font-family-code)",
  },
});

const outlineStyles = stylex.create({
  panel: {
    paddingBlock: spacingVars["--spacing-3"],
    paddingInline: spacingVars["--spacing-4"],
    borderTopWidth: 1,
    borderTopStyle: "solid",
    borderTopColor: colorVars["--color-border"],
    maxHeight: 260,
    overflowY: "auto",
  },
  phone: {
    order: -1,
    maxHeight: "none",
    borderTopWidth: 0,
    borderBottomWidth: 1,
    borderBottomStyle: "solid",
    borderBottomColor: colorVars["--color-border"],
  },
});

/** Holds the step list under the map on a wide screen, and above it (list first) on a phone. */
export function OutlinePanel({ children }: { children: ReactNode }) {
  const desktop = useWideScreen();
  return <aside {...stylex.props(outlineStyles.panel, !desktop && outlineStyles.phone)}>{children}</aside>;
}

/** Keeps the builder's header and notes at full height in the column layout. */
export const builderStyles = stylex.create({
  noShrink: { flexShrink: 0, minHeight: "min-content" },
  header: {
    display: "flex",
    flexWrap: "wrap",
    alignItems: "flex-start",
    justifyContent: "space-between",
    gap: spacingVars["--spacing-3"],
    flexShrink: 0,
    minHeight: "min-content",
  },
});

/** The builder header's class: title on the left, actions on the right, wrapping on a phone. */
export function builderHeaderClass(): string {
  return stylex.props(builderStyles.header).className || "";
}

/**
 * The detail column of a builder: the legacy full-height layout on a wide screen; on a phone a
 * plain stack that grows with its content (header, note, list, map, fields) and scrolls.
 */
export function BuilderFrame({ children }: { children: ReactNode }) {
  const desktop = useWideScreen();
  if (desktop) return <div className="workflow-builder">{children}</div>;
  return <Stack gap={3}>{children}</Stack>;
}

const canvasStyles = stylex.create({
  phoneFlow: { height: 360, minHeight: 360 },
});

/**
 * The map and its step list. A wide screen keeps the legacy grid (map, list under it); a phone
 * stacks the list first and gives the map a fixed, readable height.
 */
export function CanvasGrid({ legacyClass, children }: { legacyClass: string; children: ReactNode }) {
  const desktop = useWideScreen();
  if (desktop) return <div className={legacyClass}>{children}</div>;
  return <Stack gap={0}>{children}</Stack>;
}

/** The React Flow container: legacy sizing on a wide screen, a fixed height on a phone. */
export function FlowBox({ label, children }: { label: string; children: ReactNode }) {
  const desktop = useWideScreen();
  const phone = stylex.props(canvasStyles.phoneFlow);
  return (
    <div
      aria-label={label}
      className={desktop ? "workflow-flow" : `workflow-flow ${phone.className || ""}`}
      style={desktop ? undefined : phone.style}
    >
      {children}
    </div>
  );
}
