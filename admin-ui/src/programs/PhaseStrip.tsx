import React from "react";
import * as stylex from "@stylexjs/stylex";
import { colorVars, radiusVars, spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { Text } from "@astryxdesign/core/Text";
import { StatusPill } from "../components/StatusPill";
import type {
  PhaseState,
  PinnedWorkflowVersion,
  ProgramTopology,
  ProgramTopologyEdge,
} from "../api/types";

import { PHASE_NAMES, phaseStateLabel, phaseStateTone, stepLabel } from "./programFormat";

export { PHASE_NAMES };

const styles = stylex.create({
  list: {
    listStyle: "none",
    margin: 0,
    padding: 0,
    display: "flex",
    flexDirection: "column",
    gap: spacingVars["--spacing-1"],
  },
  item: { margin: 0 },
  row: {
    display: "flex",
    alignItems: "center",
    gap: spacingVars["--spacing-3"],
    width: "100%",
    textAlign: "start",
    font: "inherit",
    color: colorVars["--color-text-primary"],
    backgroundColor: { default: "transparent", ":hover": colorVars["--color-overlay-hover"] },
    borderWidth: 1,
    borderStyle: "solid",
    borderColor: "transparent",
    borderRadius: radiusVars["--radius-element"],
    paddingBlock: spacingVars["--spacing-2"],
    paddingInline: spacingVars["--spacing-3"],
    cursor: "pointer",
    minHeight: 44,
  },
  rowActive: {
    borderColor: colorVars["--color-border-emphasized"],
    backgroundColor: colorVars["--color-background-muted"],
  },
  index: {
    flexShrink: 0,
    display: "inline-flex",
    alignItems: "center",
    justifyContent: "center",
    width: 28,
    height: 28,
    borderRadius: radiusVars["--radius-full"],
    backgroundColor: colorVars["--color-background-muted"],
    color: colorVars["--color-text-secondary"],
    fontWeight: 600,
  },
  indexDone: {
    backgroundColor: colorVars["--color-success-muted"],
    color: colorVars["--color-on-success-muted"],
  },
  indexCurrent: {
    backgroundColor: colorVars["--color-accent"],
    color: colorVars["--color-on-accent"],
  },
  text: {
    display: "flex",
    flexDirection: "column",
    flexGrow: 1,
    minWidth: 0,
  },
});

function humanize(value: string): string {
  if (PHASE_NAMES[value]) return PHASE_NAMES[value];
  return value.replace(/_/g, " ");
}

/** "prd" -> "PRD", "work_orders" -> "Work orders". */
/** stylex.props plus the legacy class names the tests and the page stylesheet use. */
function withClass(extra: string, ...styleArgs: Array<stylex.StyleXStyles | false | null | undefined>) {
  const props = stylex.props(...styleArgs);
  return { ...props, className: [extra, props.className].filter(Boolean).join(" ") };
}

function phaseName(value: string): string {
  const text = humanize(value).trim();
  if (!text) return "Unknown";
  return text.length <= 3 ? text.toUpperCase() : text[0].toUpperCase() + text.slice(1);
}

function progressClass(state?: string, current = false): string {
  if (
    ["succeeded", "complete", "completed"].includes(
      String(state || "").toLowerCase(),
    )
  ) {
    return "complete";
  }
  if (current) return "current";
  return "upcoming";
}

function pinFor(
  phase: string,
  phases: Record<string, PhaseState>,
  resolved?: Record<string, PinnedWorkflowVersion>,
): { workflowType?: string; version?: string } {
  const pinned = resolved?.[phase];
  const info = phases[phase];
  return {
    workflowType: pinned?.workflow_type || info?.workflow_type,
    version: pinned?.definition_version || info?.workflow_definition_version,
  };
}

function topologyNodeIds(topology?: ProgramTopology): string[] {
  const nodes = topology?.nodes || [];
  return nodes.map((node) => String(node?.id || "").trim()).filter(Boolean);
}

function topologyEdges(topology?: ProgramTopology): ProgramTopologyEdge[] {
  return (topology?.edges || []).filter((edge): edge is ProgramTopologyEdge =>
    Boolean(
      edge &&
      String(edge.source || "").trim() &&
      String(edge.target || "").trim(),
    ),
  );
}

function resolvePhaseOrder(
  phaseOrder: string[] | undefined,
  phases: Record<string, PhaseState>,
  topology?: ProgramTopology,
): string[] {
  if (phaseOrder && phaseOrder.length) return phaseOrder;
  const fromTopology = topologyNodeIds(topology);
  if (fromTopology.length) return fromTopology;
  return Object.keys(phases);
}

export function PhaseStrip({
  phases,
  phaseOrder,
  topology,
  resolvedWorkflowVersions,
  currentPhase,
  selectedPhase,
  onSelect,
  children,
}: {
  phases: Record<string, PhaseState>;
  phaseOrder?: string[];
  topology?: ProgramTopology;
  resolvedWorkflowVersions?: Record<string, PinnedWorkflowVersion>;
  currentPhase?: string;
  selectedPhase?: string;
  onSelect: (phase: string) => void;
  children?: React.ReactNode;
}) {
  const visible = resolvePhaseOrder(phaseOrder, phases, topology);
  const allNodeIds = (() => {
    const ids = topologyNodeIds(topology);
    if (ids.length) return ids;
    const fromPhases = Object.keys(phases);
    const merged = [...visible];
    for (const id of fromPhases) {
      if (!merged.includes(id)) merged.push(id);
    }
    return merged;
  })();
  const alternateIds = allNodeIds.filter((id) => !visible.includes(id));
  const edges = topologyEdges(topology);
  const showTopology = alternateIds.length > 0 || edges.length > 0;

  // A program can start at a later phase (a ticket key starts at implement): the phases before
  // the first one that ran never will, so they read "skipped", not "not started".
  const firstStarted = visible.findIndex(
    (id) => (phases[id]?.state || "not_started") !== "not_started",
  );

  return (
    <div className="phase-strip-wrap">
      <ol aria-label="Program phases" {...withClass("", styles.list)}>
        {visible.map((phase, index) => {
          const recorded = phases[phase] || { state: "not_started" };
          const info =
            recorded.state === "not_started" && firstStarted > index
              ? { ...recorded, state: "skipped" }
              : recorded;
          const active =
            selectedPhase === phase ||
            (!selectedPhase && currentPhase === phase);
          const className = progressClass(info.state, phase === currentPhase);
          const pin = pinFor(phase, phases, resolvedWorkflowVersions);
          const pinText = pin.workflowType
            ? `${pin.workflowType}${pin.version ? `@${pin.version}` : ""}`
            : "";
          return (
            <li key={phase} {...withClass(`phase-item ${className}`, styles.item)}>
              <button
                type="button"
                onClick={() => onSelect(phase)}
                aria-pressed={active}
                aria-current={phase === currentPhase ? "step" : undefined}
                title={pinText ? `${phase} · ${pinText}` : phase}
                data-pin={pinText || undefined}
                {...withClass(active ? "active" : "", styles.row, active && styles.rowActive)}
              >
                <span
                  {...withClass(
                    "",
                    styles.index,
                    className === "complete" && styles.indexDone,
                    className === "current" && styles.indexCurrent,
                  )}
                >
                  {index + 1}
                </span>
                <span {...stylex.props(styles.text)}>
                  <Text weight="semibold">{phaseName(phase)}</Text>
                  {info.active_step && (
                    <Text type="supporting">Now: {stepLabel(info.active_step)}</Text>
                  )}
                </span>
                <StatusPill status={phaseStateTone(info.state)} label={phaseStateLabel(info.state)} />
              </button>
            </li>
          );
        })}
      </ol>
      {children}
      {showTopology && (
        <details className="topology-expander">
          <summary>All phases and paths</summary>
          <div className="topology-body" aria-label="Full program topology">
            <p className="muted">
              Showing the selected/executed branch above. Alternatives and edges
              from the pinned snapshot appear here.
            </p>
            {alternateIds.length > 0 && (
              <div
                className="topology-alternatives"
                aria-label="Alternate phases"
              >
                <strong>Alternatives</strong>
                <ul>
                  {alternateIds.map((phase) => {
                    const info = phases[phase] || { state: "not_started" };
                    const pin = pinFor(phase, phases, resolvedWorkflowVersions);
                    return (
                      <li key={phase}>
                        <button
                          type="button"
                          className="linkish"
                          onClick={() => onSelect(phase)}
                        >
                          {humanize(phase)}
                        </button>
                        <span className="muted"> · {humanize(info.state)}</span>
                        {pin.workflowType && (
                          <span className="muted mono">
                            {" "}
                            · {pin.workflowType}
                            {pin.version ? `@${pin.version}` : ""}
                          </span>
                        )}
                      </li>
                    );
                  })}
                </ul>
              </div>
            )}
            {edges.length > 0 && (
              <div className="topology-edges" aria-label="Topology edges">
                <strong>Edges</strong>
                <ul>
                  {edges.map((edge, index) => (
                    <li
                      key={`${edge.source}->${edge.target}-${index}`}
                      className="mono"
                    >
                      {edge.source} → {edge.target}
                      {edge.mode ? ` (${edge.mode})` : ""}
                      {visible.includes(String(edge.target))
                        ? ""
                        : " · alternate"}
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {allNodeIds.length > 0 && (
              <div className="topology-nodes" aria-label="Topology nodes">
                <strong>Nodes</strong>
                <ul>
                  {allNodeIds.map((phase) => {
                    const onBranch = visible.includes(phase);
                    const pin = pinFor(phase, phases, resolvedWorkflowVersions);
                    return (
                      <li key={phase}>
                        <span className="mono">{phase}</span>
                        <span className="muted">
                          {" "}
                          · {onBranch ? "on branch" : "alternate"}
                          {pin.workflowType
                            ? ` · ${pin.workflowType}${pin.version ? `@${pin.version}` : ""}`
                            : ""}
                        </span>
                      </li>
                    );
                  })}
                </ul>
              </div>
            )}
          </div>
        </details>
      )}
    </div>
  );
}
