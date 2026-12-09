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
import type { FragmentRoute, FragmentSummary } from "../workflows/types";

export function FragmentLibrary({
  selected,
  canEdit,
  onNew,
  onSelect,
}: {
  selected: FragmentRoute;
  canEdit: boolean;
  onNew: () => void;
  onSelect: (route: FragmentRoute) => void;
}) {
  const [fragments, setFragments] = useState<FragmentSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [statusTab, setStatusTab] = useState<LibraryStatus>("built_in");

  useEffect(() => {
    let cancelled = false;
    apiFetch<{ fragments: FragmentSummary[] }>("/admin/workflow-fragments")
      .then((data) => {
        if (cancelled) return;
        setFragments(data.fragments || []);
        setError(null);
      })
      .catch((e: any) => {
        if (!cancelled) setError(String(e.message || e));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [selected.kind]);

  const groups = {
    draft: fragments.filter((item) => item.status === "draft"),
    active: fragments.filter((item) => item.status === "active"),
    built_in: fragments.filter((item) => item.status === "built_in"),
  };
  const selectedStatus = useMemo<LibraryStatus | undefined>(() => {
    if (selected.kind === "draft") return "draft";
    if (selected.kind === "fragment") {
      const match = fragments.find((item) => item.fragment_id === selected.fragmentId);
      if (match?.status === "active" || match?.status === "built_in" || match?.status === "draft") {
        return match.status;
      }
    }
    return undefined;
  }, [fragments, selected]);

  useEffect(() => {
    if (!fragments.length) return;
    setStatusTab(defaultLibraryStatus(groups, selectedStatus));
  }, [fragments.length, selectedStatus]);

  return (
    <Stack gap={3} padding={4}>
      <LibraryHeader
        title="Fragments"
        description="Reusable groups of steps that workflows include by name and version."
        actions={
          canEdit ? (
            <Button variant="primary" size="sm" type="button" icon={<PlusIcon />} onClick={onNew}>
              New fragment
            </Button>
          ) : undefined
        }
      />
      {error && (
        <div className="error" role="alert">
          {error}
        </div>
      )}
      {loading && !fragments.length && <SkeletonRows label="Loading fragments" rows={4} rowHeight={56} />}
      {!loading && !fragments.length && !error && (
        <PageState kind="empty" title="No fragments" detail="Create a fragment draft to begin." />
      )}
      {Boolean(fragments.length) && (
        <>
          <Tabs
            idBase="fragment-library-status"
            ariaLabel="Fragment status"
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
              id={tabPanelId("fragment-library-status", status)}
              role="tabpanel"
              hidden={statusTab !== status}
              aria-labelledby={tabButtonId("fragment-library-status", status)}
              aria-label={`${status} fragments`}
            >
              <DefinitionList
                label={`${LIBRARY_STATUS_LABELS[status]} (${groups[status].length})`}
                items={groups[status].map((item) => {
                  const route: FragmentRoute =
                    item.status === "draft" && item.id
                      ? { kind: "draft", draftId: item.id }
                      : { kind: "fragment", fragmentId: item.fragment_id };
                  const isSelected =
                    (selected.kind === "draft" && route.kind === "draft" && selected.draftId === route.draftId) ||
                    (selected.kind === "fragment" && route.kind === "fragment" && selected.fragmentId === route.fragmentId);
                  return {
                    key: `${item.status}:${item.id || item.fragment_id}`,
                    name: item.display_name || item.fragment_id,
                    id: item.fragment_id,
                    version: item.status === "draft" ? undefined : item.definition_version,
                    detail: item.stage_names ? `${item.stage_names.length} steps` : undefined,
                    selected: isSelected,
                    openLabel: item.status === "draft" ? "Edit" : "View",
                    onOpen: () => onSelect(route),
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
