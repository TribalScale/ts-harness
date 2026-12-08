import { useEffect, useMemo, useState } from "react";
import { apiFetch } from "../api/client";
import { Button } from "../components/Button";
import { PlusIcon } from "../components/PlusIcon";
import { SkeletonRows } from "../components/LoadingState";
import { PageState } from "../components/PageState";
import { Stack } from "@astryxdesign/core/Stack";
import { Tabs, tabButtonId, tabPanelId } from "../components/Tabs";
import { DefinitionList, LibraryHeader } from "../workflows/DefinitionParts";
import {
  LIBRARY_STATUS_LABELS,
  LIBRARY_STATUSES,
  defaultLibraryStatus,
  type LibraryStatus,
} from "../workflows/libraryStatus";
import type { ProgramDefinitionSummary, ProgramRoute } from "./types";

function labelFor(item: ProgramDefinitionSummary): string {
  return item.display_name || item.program_type;
}

export function ProgramDefinitionLibrary({
  selected,
  onNew,
  onBuildWithAgent,
  onSelect,
  onClone,
}: {
  selected: ProgramRoute;
  onNew?: () => void;
  onBuildWithAgent?: () => void;
  onSelect: (route: ProgramRoute) => void;
  onClone?: (item: ProgramDefinitionSummary) => void;
}) {
  const [definitions, setDefinitions] = useState<ProgramDefinitionSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [statusTab, setStatusTab] = useState<LibraryStatus>("built_in");

  async function load() {
    setLoading(true);
    try {
      const data = await apiFetch<{ definitions: ProgramDefinitionSummary[] }>(
        "/admin/program-definitions"
      );
      setDefinitions(data.definitions || []);
      setError(null);
    } catch (e: any) {
      setError(String(e.message || e));
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void load();
  }, []);

  const groups = {
    draft: definitions.filter((item) => item.status === "draft"),
    active: definitions.filter((item) => item.status === "active"),
    built_in: definitions.filter((item) => item.status === "built_in"),
  };
  const selectedStatus = useMemo<LibraryStatus | undefined>(() => {
    if (selected.kind === "draft") return "draft";
    if (selected.kind === "program") {
      const match = definitions.find((item) => item.program_type === selected.programType);
      if (match?.status === "active" || match?.status === "built_in" || match?.status === "draft") {
        return match.status;
      }
    }
    return undefined;
  }, [definitions, selected]);

  useEffect(() => {
    if (!definitions.length) return;
    setStatusTab(defaultLibraryStatus(groups, selectedStatus));
  }, [definitions.length, selectedStatus]);

  return (
    <Stack gap={3} padding={4}>
      <LibraryHeader
        title="Program definitions"
        description="The phases a program goes through. Built-ins are read only; duplicate one to make your own."
        actions={
          <>
            {onBuildWithAgent && (
              <Button variant="secondary" size="sm" type="button" onClick={onBuildWithAgent}>
                Build with agent
              </Button>
            )}
            {onNew && (
              <Button variant="primary" size="sm" type="button" icon={<PlusIcon />} onClick={onNew}>
                New program
              </Button>
            )}
          </>
        }
      />
      {loading && !definitions.length && <SkeletonRows label="Loading program definitions" rows={4} rowHeight={56} />}
      {!loading && !definitions.length && !error && (
        <PageState
          kind="empty"
          title="No program definitions"
          detail="Create a program draft or duplicate a built-in one to begin."
        />
      )}
      {!loading && error && !definitions.length && (
        <PageState kind="error" title="Could not load program definitions" detail={error} onRetry={() => void load()} />
      )}
      {Boolean(definitions.length) && (
        <>
          <Tabs
            idBase="program-library-status"
            ariaLabel="Program definition status"
            active={statusTab}
            onChange={(id) => setStatusTab(id as LibraryStatus)}
            tabs={LIBRARY_STATUSES.map((status) => ({
              id: status,
              label: LIBRARY_STATUS_LABELS[status],
              count: groups[status].length,
            }))}
          />
          {LIBRARY_STATUSES.map((status) => (
            <section
              key={status}
              id={tabPanelId("program-library-status", status)}
              role="tabpanel"
              hidden={statusTab !== status}
              aria-labelledby={tabButtonId("program-library-status", status)}
              aria-label={`${status} program definitions`}
            >
              <DefinitionList
                label={`${LIBRARY_STATUS_LABELS[status]} (${groups[status].length})`}
                items={groups[status].map((item) => {
                  const route =
                    item.status === "draft" && item.id
                      ? ({ kind: "draft", draftId: item.id } as ProgramRoute)
                      : ({ kind: "program", programType: item.program_type } as ProgramRoute);
                  const isSelected =
                    (selected.kind === "draft" && selected.draftId === item.id) ||
                    (selected.kind === "program" && selected.programType === item.program_type);
                  return {
                    key: `${item.status}:${item.id || item.program_type}`,
                    name: labelFor(item),
                    id: item.program_type,
                    version: item.status === "draft" ? undefined : item.definition_version,
                    selected: isSelected,
                    openLabel: item.status === "draft" ? "Edit" : "View",
                    onOpen: () => onSelect(route),
                    duplicateLabel: `Duplicate ${item.program_type}`,
                    onDuplicate: onClone ? () => onClone(item) : undefined,
                  };
                })}
              />
            </section>
          ))}
        </>
      )}
    </Stack>
  );
}
