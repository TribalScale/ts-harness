import React, { useCallback, useEffect, useState } from "react";
import { apiDownload, apiFetch } from "../api/client";
import { artifactRows, programDocuments } from "../api/normalizers";
import type {
  PinnedWorkflowVersion,
  PortfolioFilters,
  ProgramBudget,
  ProgramEvidenceExport,
  ProgramStatus,
  ProgramSummary,
  ProgramTopology,
} from "../api/types";
import { hasPermission } from "../auth/session";
import { Button } from "../components/Button";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { Heading } from "@astryxdesign/core/Heading";
import { HStack, Stack } from "@astryxdesign/core/Stack";
import { Text } from "@astryxdesign/core/Text";
import { EmptyPanel } from "../components/EmptyPanel";
import { PageState } from "../components/PageState";
import { StatusPill } from "../components/StatusPill";
import { Tabs, tabButtonId, tabPanelId } from "../components/Tabs";
import { SplitView } from "../layout/SplitView";
import { useMediaQuery } from "../layout/useMediaQuery";
import { PhaseStrip } from "./PhaseStrip";
import { ProgramDetails, type PinnedWorkflowLink } from "./ProgramDetails";
import { ProgramList } from "./ProgramList";
import {
  canCancelProgram,
  endedAtPhase,
  isProgramClosed,
  phaseLabel,
  programStatusLabel,
  programStatusTone,
  programTickets,
  programTitle,
  relativeTime,
  stepLabel,
} from "./programFormat";
import { PhaseActivityPanel, usePhaseActivity } from "./PhaseActivity";
import { ProgramBoard } from "../live/ProgramBoard";
import { ProgramBudgetCard } from "./ProgramBudgetCard";
import { ShareDialog } from "./ShareDialog";

type ProgramTab = "overview" | "documents" | "artifacts";
type ProgramAction = "advance" | "cancel";

const TABS_ID = "program-detail";
const EMPTY_FILTERS: PortfolioFilters = {
  status: "",
  phase: "",
  owner: "",
  waitingHours: "",
};

export function portfolioUrl(filters: PortfolioFilters): string {
  const params = new URLSearchParams({ portfolio: "1" });
  if (filters.status) params.set("status", filters.status);
  if (filters.phase.trim()) params.set("phase", filters.phase.trim());
  if (filters.owner.trim()) params.set("owner", filters.owner.trim());
  if (Number(filters.waitingHours) > 0)
    params.set("waiting_hours", filters.waitingHours.trim());
  return `/admin/programs?${params.toString()}`;
}

export { endedAtPhase, formatAge, phaseLabel } from "./programFormat";

function humanize(value?: string): string {
  if (!value) return "Unknown";
  return value.replace(/_/g, " ");
}

function parseJsonObject<T extends Record<string, unknown>>(
  value: unknown,
): T | undefined {
  if (value && typeof value === "object" && !Array.isArray(value)) {
    return value as T;
  }
  if (typeof value === "string") {
    const text = value.trim();
    if (!text) return undefined;
    try {
      const parsed = JSON.parse(text);
      if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
        return parsed as T;
      }
    } catch {
      return undefined;
    }
  }
  return undefined;
}

function programDefinitionHref(programType?: string): string | undefined {
  const type = String(programType || "").trim();
  if (!type) return undefined;
  return `#/workflows/programs/${encodeURIComponent(type)}`;
}

function workflowDefinitionHref(workflowType?: string): string | undefined {
  const type = String(workflowType || "").trim();
  if (!type) return undefined;
  return `#/workflows/${encodeURIComponent(type)}`;
}

function linkLabel(key: string): string {
  if (key.includes("pull_request") || key === "pr_url") return "Pull request";
  if (key.includes("jira")) return "Jira";
  if (key.includes("doc")) return "Document";
  return humanize(key);
}

const ACCESS_RANK: Record<string, number> = {
  none: 0,
  read: 1,
  write: 2,
  approve: 3,
  admin: 4,
};

function VisibilityPill({ visibility }: { visibility: string }) {
  const isPublic = visibility === "public";
  return <StatusPill status={isPublic ? "neutral" : "muted"} label={isPublic ? "Public" : "Private"} />;
}

export function ProgramsPage({
  programId,
  onSelect,
}: {
  programId?: string;
  onSelect: (id: string) => void;
}) {
  const [programs, setPrograms] = useState<ProgramSummary[]>([]);
  const [status, setStatus] = useState<ProgramStatus | null>(null);
  const [budgetData, setBudgetData] = useState<ProgramBudget | null>(null);
  const budget = budgetData?.team ?? null;
  const [selectedPhase, setSelectedPhase] = useState<string | undefined>();
  const [tab, setTab] = useState<ProgramTab>("overview");
  const [pendingAction, setPendingAction] = useState<ProgramAction | null>(
    null,
  );
  // Set when the pending advance continues an ended program to a chosen phase.
  const [advanceTarget, setAdvanceTarget] = useState<string | undefined>();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [listLoading, setListLoading] = useState(true);
  const [projectDraft, setProjectDraft] = useState("");
  const [projectOptions, setProjectOptions] = useState<
    { key: string; name: string }[]
  >([]);

  useEffect(() => {
    let cancelled = false;
    apiFetch<{ projects?: { key: string; name: string }[] }>("/admin/projects")
      .then((data) => {
        if (!cancelled)
          setProjectOptions(
            (data.projects || []).map((p) => ({ key: p.key, name: p.name })),
          );
      })
      .catch(() => {
        if (!cancelled) setProjectOptions([]);
      });
    return () => {
      cancelled = true;
    };
  }, []);
  const [linkDraft, setLinkDraft] = useState("");
  const [filters, setFilters] = useState<PortfolioFilters>(EMPTY_FILTERS);
  const [evidence, setEvidence] = useState<ProgramEvidenceExport | null>(null);
  const [exporting, setExporting] = useState(false);
  const [sharing, setSharing] = useState(false);
  const canExportEvidence = hasPermission("edit_config");
  const programClosed = isProgramClosed(status?.status);
  const desktop = useMediaQuery("(min-width: 1024px)");
  const accessRank = ACCESS_RANK[status?.access_level || "admin"] ?? 0;
  const canWrite = accessRank >= ACCESS_RANK.write;
  const canApproveProgram = accessRank >= ACCESS_RANK.approve;
  const canManage = accessRank >= ACCESS_RANK.admin;
  const activityPhase = selectedPhase || status?.current_phase;
  const phaseActivity = usePhaseActivity(
    programId,
    status ? activityPhase : undefined,
    tab === "overview" && !programClosed,
  );

  async function loadList() {
    setListLoading(true);
    try {
      const data = await apiFetch<{ programs: ProgramSummary[] }>(
        portfolioUrl(filters),
      );
      setPrograms(data.programs || []);
      if (!(programId && !status)) {
        setError(null);
      }
    } catch (e: any) {
      setPrograms([]);
      setError(String(e.message || e));
    } finally {
      setListLoading(false);
    }
  }

  async function loadStatus(id: string) {
    return apiFetch<ProgramStatus>(
      `/admin/programs/${encodeURIComponent(id)}/status`,
    );
  }

  const refreshStatus = useCallback(async (id: string) => {
    setError(null);
    try {
      const next = await loadStatus(id);
      setStatus(next);
      setSelectedPhase(next.current_phase);
      setProjectDraft(next.project_id || "");
    } catch (e: any) {
      setError(String(e.message || e));
    }
  }, []);

  useEffect(() => {
    loadList();
  }, [filters]);

  useEffect(() => {
    if (!programId) {
      setStatus(null);
      setError(null);
      return;
    }
    setTab("overview");
    setEvidence(null);
    void refreshStatus(programId);
    setBudgetData(null);
    let active = true;
    apiFetch<ProgramBudget>(
      `/admin/budgets/programs/${encodeURIComponent(programId)}`,
    )
      .then((data) => {
        if (active) setBudgetData(data);
      })
      .catch(() => {
        if (active) setBudgetData(null);
      });
    return () => {
      active = false;
    };
  }, [programId, refreshStatus]);

  async function mutateProgram(action: ProgramAction) {
    if (!programId) return;
    setBusy(true);
    try {
      await apiFetch(
        `/admin/programs/${encodeURIComponent(programId)}/${action}`,
        {
          method: "POST",
          body: JSON.stringify(
            action === "cancel"
              ? { reason: "cancelled from admin console" }
              : advanceTarget
                ? { target_phase: advanceTarget }
                : {},
          ),
        },
      );
      const [nextStatus] = await Promise.all([
        loadStatus(programId),
        loadList(),
      ]);
      setStatus(nextStatus);
      setSelectedPhase(nextStatus.current_phase);
    } catch (e: any) {
      // Keep the selected program and its last known status so the failure stays
      // visible; clearing selection here used to hide the error banner entirely.
      setError(String(e.message || e));
    } finally {
      setPendingAction(null);
      setAdvanceTarget(undefined);
      setBusy(false);
    }
  }

  async function downloadEvidence() {
    if (!programId) return;
    setExporting(true);
    try {
      const { blob, headers } = await apiDownload(
        `/admin/programs/${encodeURIComponent(programId)}/evidence`,
      );
      const filename = `program-${programId}-evidence.json`;
      const href = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = href;
      anchor.download = filename;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(href);
      setEvidence({ filename, sha256: headers.get("X-Evidence-SHA256") || "" });
    } catch (e: any) {
      setError(String(e.message || e));
    } finally {
      setExporting(false);
    }
  }

  const list = (
    <ProgramList
      programs={programs}
      selectedId={programId}
      loading={listLoading}
      error={error}
      filters={filters}
      onFilters={setFilters}
      onRefresh={() => void loadList()}
      onSelect={onSelect}
    />
  );

  const rows = artifactRows(status?.artifacts || {});
  const documents = programDocuments(status?.artifacts || {});
  const compensation = (status?.compensation ||
    status?.artifacts?.compensation) as ProgramStatus["compensation"];
  const links = rows.filter((row) => row.href);
  const confirmation =
    pendingAction === "cancel"
      ? {
          title: "Cancel program?",
          description:
            "This stops the program: no further phases start. Work already merged stays merged.",
          confirmLabel: "Cancel program",
          danger: true,
        }
      : advanceTarget
        ? {
            title: "Continue program?",
            description: `This reopens the program and starts ${phaseLabel(advanceTarget)}.`,
            confirmLabel: `Continue to ${phaseLabel(advanceTarget)}`,
            danger: false,
          }
        : {
            title: "Advance program?",
            description:
              "This moves the selected delivery program to the next phase.",
            confirmLabel: "Advance program",
            danger: false,
          };

  function tabPanel(children: React.ReactNode) {
    return (
      <div
        role="tabpanel"
        id={tabPanelId(TABS_ID, tab)}
        aria-labelledby={tabButtonId(TABS_ID, tab)}
        tabIndex={0}
      >
        {children}
      </div>
    );
  }

  let detail: React.ReactNode;
  if (!programId) {
    detail = <EmptyPanel title="Select a program" description="Choose a program from the list to see its phases and tickets." />;
  } else if (!status && !error) {
    detail = <PageState kind="loading" title="Loading program" />;
  } else if (!status) {
    detail = (
      <PageState
        kind="error"
        title="Could not load program"
        detail={error || "This program is unavailable."}
        onRetry={() => void refreshStatus(programId)}
      />
    );
  } else {
    const topology =
      status.topology ||
      parseJsonObject<ProgramTopology>(status.program_definition_snapshot);
    const resolved = parseJsonObject<Record<string, PinnedWorkflowVersion>>(
      status.resolved_workflow_versions,
    );
    const definitionHref = programDefinitionHref(
      status.program_type || topology?.program_type,
    );
    const endedAt = endedAtPhase(status);
    const continueTargets = endedAt
      ? Array.from(
          new Set(
            (topology?.edges || [])
              .filter((edge) => edge.source === endedAt && edge.target)
              .map((edge) => String(edge.target)),
          ),
        )
      : [];
    const pinnedWorkflowLinks = Object.entries(resolved || {})
      .map(([phase, pin]) => {
        const workflowType =
          pin?.workflow_type || (status.phases || {})[phase]?.workflow_type;
        const href = workflowDefinitionHref(workflowType);
        if (!workflowType || !href) return null;
        const version =
          pin?.definition_version ||
          (status.phases || {})[phase]?.workflow_definition_version;
        return { phase, workflowType, version, href };
      })
      .filter(Boolean) as PinnedWorkflowLink[];
    const summary = programs.find((p) => p.id === programId);
    const tickets = programTickets({ ...status, display_name: summary?.display_name });
    const updated = relativeTime(summary?.updated_at);
    const owner = summary?.owner;

    detail = (
      <div className="program-detail">
        <section className="program-header" aria-label="Program detail header">
          <Stack gap={3}>
            {!desktop && (
              <HStack>
                <Button variant="ghost" size="sm" type="button" onClick={() => onSelect("")}>
                  ← All programs
                </Button>
              </HStack>
            )}
            <Stack gap={2}>
              <Heading level={2}>{programTitle(status)}</Heading>
              <HStack gap={2} wrap="wrap" align="center">
                <StatusPill status={programStatusTone(status.status)} label={programStatusLabel(status)} />
                {status.visibility && <VisibilityPill visibility={status.visibility} />}
                {tickets.length > 0 && (
                  <Text type="supporting" aria-label="Tickets">
                    {tickets.length === 1 ? "Ticket " : "Tickets "}
                    {tickets.join(", ")}
                  </Text>
                )}
                {updated && <Text type="supporting">Updated {updated}</Text>}
              </HStack>
              {status.waiting_on && (
                <Text type="supporting">
                  <span className="program-waiting">
                    Waiting on {humanize(status.waiting_on.kind)}
                    {status.waiting_on.match?.step_name
                      ? `: ${stepLabel(status.waiting_on.match.step_name)}`
                      : ""}
                  </span>
                </Text>
              )}
            </Stack>
            <HStack gap={2} wrap="wrap" align="center" role="group" aria-label="Program actions">
              {canWrite && !programClosed && (
                <Button variant="primary" busy={busy} onClick={() => setPendingAction("advance")}>
                  Advance
                </Button>
              )}
              {canWrite &&
                continueTargets.map((target) => (
                  <Button
                    key={target}
                    variant="primary"
                    busy={busy}
                    onClick={() => {
                      setAdvanceTarget(target);
                      setPendingAction("advance");
                    }}
                  >
                    Continue to {phaseLabel(target)}
                  </Button>
                ))}
              {canManage && (
                <Button variant="secondary" onClick={() => setSharing(true)}>
                  Share
                </Button>
              )}
              {canExportEvidence && (
                <Button variant="secondary" busy={exporting} onClick={() => void downloadEvidence()}>
                  Download evidence
                </Button>
              )}
              {canCancelProgram(status.status, canManage) && (
                <Button variant="ghost" busy={busy} onClick={() => setPendingAction("cancel")}>
                  Cancel
                </Button>
              )}
              {evidence?.sha256 && (
                <Text type="supporting">
                  <span title={`${evidence.filename} sha256 ${evidence.sha256}`} aria-label="Evidence hash">
                    sha256 {evidence.sha256.slice(0, 12)}
                  </span>
                </Text>
              )}
            </HStack>
            <ProgramDetails
              programId={status.program_id || programId}
              programType={status.program_type || topology?.program_type}
              version={status.program_definition_version || topology?.definition_version}
              revision={status.program_definition_revision}
              definitionHref={definitionHref}
              owner={owner}
              pinnedWorkflows={pinnedWorkflowLinks}
            />
          </Stack>
        </section>
        {error && (
          <div className="error" role="alert">
            {error}
          </div>
        )}
        {budget && budget.status !== "ok" && (
          <div className="callout budget-banner" role="status">
            <strong>
              {budget.status === "reached"
                ? `${budget.display_name || budget.slug} reached its monthly budget`
                : `${budget.display_name || budget.slug} has used ${budget.percent}% of its monthly budget`}
            </strong>
            {budget.status === "reached"
              ? `Agent and coding steps wait until a manager or admin raises the budget${
                  budget.held_tasks ? ` (${budget.held_tasks} waiting)` : ""
                }. `
              : "Work continues; at 100% agent and coding steps wait. "}
            <a href="#/system/budgets">Open budgets</a>
          </div>
        )}
        {budgetData?.program && programId && (
          <ProgramBudgetCard
            programId={programId}
            budget={budgetData.program}
            onSaved={setBudgetData}
          />
        )}
        <Tabs
          idBase={TABS_ID}
          ariaLabel="Program detail"
          active={tab}
          onChange={(id) => setTab(id as ProgramTab)}
          tabs={[
            { id: "overview", label: "Overview" },
            { id: "documents", label: "Documents", count: documents.length },
            { id: "artifacts", label: "Artifacts", count: rows.length },
          ]}
        />
        {tab === "overview" &&
          tabPanel(
            <section className="program-panel" aria-label="Program overview">
              <PhaseStrip
                phases={status.phases || {}}
                phaseOrder={status.phase_order}
                topology={topology}
                resolvedWorkflowVersions={resolved}
                currentPhase={status.current_phase}
                selectedPhase={selectedPhase}
                onSelect={setSelectedPhase}
              >
                {activityPhase && (
                  <PhaseActivityPanel
                    phase={activityPhase}
                    activity={phaseActivity.activity}
                    error={phaseActivity.error}
                    programClosed={programClosed}
                    canApproveProgram={canApproveProgram}
                    onChanged={() => void phaseActivity.reload()}
                  />
                )}
              </PhaseStrip>
              {status.program_id && <ProgramBoard programId={status.program_id} />}
              <div className="callout" aria-label="Project memory">
                <strong>Project memory</strong>
                <div>
                  Project {status.project_id || "unset"}
                  {status.project_id_source
                    ? ` (${status.project_id_source})`
                    : ""}
                  {" · "}
                  Auto-share{" "}
                  {status.excluded_from_autoshare ? "excluded" : "on"}
                  {" · "}
                  Links out {status.outbound_link_count || 0} / in{" "}
                  {status.inbound_link_count || 0}
                </div>
                {canManage && (
                  <div className="program-actions" style={{ marginTop: 8 }}>
                    <label>
                      Project
                      <select
                        aria-label="Program project"
                        value={projectDraft}
                        onChange={(event) =>
                          setProjectDraft(event.target.value)
                        }
                      >
                        <option value="">No project</option>
                        {projectOptions.map((project) => (
                          <option key={project.key} value={project.key}>
                            {project.name && project.name !== project.key
                              ? `${project.name} (${project.key})`
                              : project.key}
                          </option>
                        ))}
                        {projectDraft &&
                          !projectOptions.some(
                            (p) => p.key === projectDraft,
                          ) && (
                            <option value={projectDraft}>
                              {projectDraft} (not a project in System →
                              Projects)
                            </option>
                          )}
                      </select>
                    </label>
                    <Button
                      variant="ghost"
                      busy={busy}
                      onClick={() =>
                        void (async () => {
                          if (!programId) return;
                          setBusy(true);
                          try {
                            await apiFetch(
                              `/admin/programs/${encodeURIComponent(programId)}`,
                              {
                                method: "PATCH",
                                body: JSON.stringify({
                                  project_id: projectDraft,
                                }),
                              },
                            );
                            await refreshStatus(programId);
                          } catch (e: any) {
                            setError(String(e.message || e));
                          } finally {
                            setBusy(false);
                          }
                        })()
                      }
                    >
                      Save project
                    </Button>
                    <Button
                      variant="ghost"
                      busy={busy}
                      onClick={() =>
                        void (async () => {
                          if (!programId) return;
                          setBusy(true);
                          try {
                            await apiFetch(
                              `/admin/programs/${encodeURIComponent(programId)}`,
                              {
                                method: "PATCH",
                                body: JSON.stringify({
                                  excluded_from_autoshare:
                                    !status.excluded_from_autoshare,
                                }),
                              },
                            );
                            await refreshStatus(programId);
                          } catch (e: any) {
                            setError(String(e.message || e));
                          } finally {
                            setBusy(false);
                          }
                        })()
                      }
                    >
                      {status.excluded_from_autoshare
                        ? "Include in auto-share"
                        : "Exclude from auto-share"}
                    </Button>
                  </div>
                )}
                {canManage && (
                  <div className="program-actions" style={{ marginTop: 8 }}>
                    <label>
                      Link to program
                      <input
                        aria-label="Link target program"
                        value={linkDraft}
                        onChange={(event) => setLinkDraft(event.target.value)}
                      />
                    </label>
                    <Button
                      variant="ghost"
                      busy={busy}
                      onClick={() =>
                        void (async () => {
                          if (!programId || !linkDraft.trim()) return;
                          setBusy(true);
                          try {
                            await apiFetch(
                              `/admin/programs/${encodeURIComponent(programId)}/links`,
                              {
                                method: "POST",
                                body: JSON.stringify({
                                  to_program_id: linkDraft.trim(),
                                }),
                              },
                            );
                            setLinkDraft("");
                            await refreshStatus(programId);
                          } catch (e: any) {
                            setError(String(e.message || e));
                          } finally {
                            setBusy(false);
                          }
                        })()
                      }
                    >
                      Add link
                    </Button>
                  </div>
                )}
                {(status.links?.outbound || []).map((link) => (
                  <div key={link.to_program_id} className="program-actions">
                    <span>Reads {link.to_program_id}</span>
                    {canManage && (
                      <Button
                        variant="ghost"
                        busy={busy}
                        onClick={() =>
                          void (async () => {
                            if (!programId || !link.to_program_id) return;
                            setBusy(true);
                            try {
                              await apiFetch(
                                `/admin/programs/${encodeURIComponent(programId)}/links/${encodeURIComponent(link.to_program_id)}`,
                                { method: "DELETE" },
                              );
                              await refreshStatus(programId);
                            } catch (e: any) {
                              setError(String(e.message || e));
                            } finally {
                              setBusy(false);
                            }
                          })()
                        }
                      >
                        Unlink
                      </Button>
                    )}
                  </div>
                ))}
              </div>
              {status.recommended_action && (
                <div className="callout">
                  <strong>Recommended action</strong>
                  <div>{status.recommended_action}</div>
                </div>
              )}
              {compensation && (
                <div className="callout" aria-label="Cancel cleanup">
                  <strong>
                    Cancel cleanup: {humanize(compensation.status)}
                  </strong>
                  {(compensation.failures || []).map((item, index) => (
                    <div key={`${item.ref}-${index}`}>
                      {humanize(item.kind)} {item.ref}:{" "}
                      {item.detail || "failed"}
                    </div>
                  ))}
                </div>
              )}
              {links.length > 0 && (
                <div className="key-links" aria-label="Key links">
                  {links.map((row) => (
                    <a
                      key={row.key}
                      href={row.href}
                      target="_blank"
                      rel="noreferrer"
                    >
                      {linkLabel(row.key)}
                    </a>
                  ))}
                </div>
              )}
            </section>,
          )}
        {tab === "documents" &&
          tabPanel(
            <section
              className="program-documents"
              aria-label="Program documents"
            >
              {documents.map((doc, index) => (
                <details
                  key={doc.key}
                  className="gate-review-doc"
                  open={index === 0}
                >
                  <summary>
                    {doc.title} <span className="muted">· {doc.stage}</span>
                  </summary>
                  <pre>{doc.markdown}</pre>
                </details>
              ))}
              {!documents.length && (
                <div className="empty">
                  No documents yet. The PRD appears here once it is approved.
                </div>
              )}
            </section>,
          )}
        {tab === "artifacts" &&
          tabPanel(
            <dl className="artifact-list">
              {rows.map((row) => (
                <div key={row.key} className="artifact-row">
                  <dt>{row.label}</dt>
                  <dd>
                    {row.href ? (
                      <a href={row.href} target="_blank" rel="noreferrer">
                        {linkLabel(row.key)}
                      </a>
                    ) : row.expandable ? (
                      <details>
                        <summary>View value</summary>
                        <pre>{row.value}</pre>
                      </details>
                    ) : (
                      row.value
                    )}
                  </dd>
                </div>
              ))}
              {!rows.length && <div className="empty">No artifacts</div>}
            </dl>,
          )}
        <ConfirmDialog
          open={Boolean(pendingAction)}
          title={confirmation.title}
          description={confirmation.description}
          confirmLabel={confirmation.confirmLabel}
          danger={confirmation.danger}
          busy={busy}
          onConfirm={() => pendingAction && mutateProgram(pendingAction)}
          onCancel={() => {
            setPendingAction(null);
            setAdvanceTarget(undefined);
          }}
        />
        {programId && (
          <ShareDialog
            open={sharing}
            programId={programId}
            onClose={() => setSharing(false)}
            onChanged={(access) =>
              setStatus((current) =>
                current
                  ? { ...current, visibility: access.visibility }
                  : current,
              )
            }
          />
        )}
      </div>
    );
  }

  return (
    <SplitView
      className="programs-split"
      list={list}
      detail={detail}
      detailOpen={Boolean(programId)}
      onCloseDetail={() => onSelect("")}
    />
  );
}
