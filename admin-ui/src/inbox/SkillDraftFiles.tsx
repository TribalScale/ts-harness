import { useEffect, useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { Button } from "@astryxdesign/core/Button";
import { Collapsible } from "@astryxdesign/core/Collapsible";
import { HStack } from "@astryxdesign/core/HStack";
import { Text } from "@astryxdesign/core/Text";
import { VStack } from "@astryxdesign/core/VStack";
import { colorVars, spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { apiFetch } from "../api/client";
import type { SkillDraftDetail } from "../api/types";
import { DetailCard } from "../components/DetailCard";
import { LoadingState } from "../components/LoadingState";

const SOURCE_LABELS: Record<string, string> = {
  learn: "/learn in chat",
  admin_paste: "Pasted in admin",
  admin_upload: "Folder upload",
};

const styles = stylex.create({
  plainList: { listStyle: "none", margin: 0, padding: 0 },
  // One indent step per folder level.
  indent: (depth: number) => ({ paddingInlineStart: `calc(${depth} * ${spacingVars["--spacing-4"]})` }),
  pre: { whiteSpace: "pre-wrap", overflowWrap: "anywhere", margin: 0 },
  error: { color: colorVars["--color-text-error"] },
});

/** A skill draft's text: monospace, wrapped, nothing cut off. */
function Pre({ children, label }: { children: string; label?: string }) {
  return (
    <Text as="div" type="code" xstyle={styles.pre} aria-label={label}>
      {children}
    </Text>
  );
}

export function SkillDraftProvenance({ detail }: { detail: SkillDraftDetail }) {
  const provenance = detail.provenance || {};
  const createdBy = String(provenance.created_by || provenance.created_by_agent || "");
  const source = String(provenance.source || "");
  if (!createdBy && !source) return null;
  return (
    <DetailCard title="Created by">
      <Text as="p">
        {createdBy || "Unknown"}
        {source ? ` · ${SOURCE_LABELS[source] || source}` : ""}
      </Text>
    </DetailCard>
  );
}

export function SkillDraftFiles({ skillId, detail }: { skillId: string; detail: SkillDraftDetail }) {
  const files = detail.files || [];
  const [openPath, setOpenPath] = useState<string | null>(null);
  const [content, setContent] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setOpenPath(null);
    setContent(null);
    setError(null);
  }, [skillId]);

  async function openFile(path: string) {
    setOpenPath(path);
    setContent(null);
    setError(null);
    try {
      const data = await apiFetch<{ path: string; content: string }>(
        `/admin/skills/drafts/${encodeURIComponent(skillId)}/files/${path
          .split("/")
          .map(encodeURIComponent)
          .join("/")}`
      );
      setContent(data.content);
    } catch (e: any) {
      setError(String(e.message || e));
    }
  }

  if (detail.layout !== "folder") return null;
  return (
    <DetailCard title={`Files (${files.length})`}>
      <VStack gap={2}>
        <VStack as="ul" gap={1} aria-label="Draft files" xstyle={styles.plainList}>
          {files.map((file) => {
            const depth = file.path.split("/").length - 1;
            const name = file.path.split("/").pop();
            const findings = file.scan_findings || [];
            return (
              <HStack as="li" key={file.path} gap={2} align="center" wrap="wrap" xstyle={styles.indent(depth)}>
                <Button
                  variant="ghost"
                  size="sm"
                  label={`Open ${file.path}`}
                  aria-pressed={openPath === file.path}
                  onClick={() => void openFile(file.path)}
                >
                  <Text type="code">
                    {depth ? `${file.path.split("/").slice(0, -1).join("/")}/` : ""}
                    {name}
                  </Text>
                </Button>
                <Text type="supporting">{file.size} B</Text>
                {findings.length > 0 && <Text xstyle={styles.error}>· {findings.join("; ")}</Text>}
              </HStack>
            );
          })}
        </VStack>
        {openPath && (
          <VStack gap={1} aria-label="File viewer" role="region">
            <Text type="code" weight="semibold">
              {openPath}
            </Text>
            {error ? (
              <Text as="p" xstyle={styles.error} role="alert">
                {error}
              </Text>
            ) : content === null ? (
              <LoadingState label="Loading the file" size="inline" />
            ) : (
              <Pre>{content}</Pre>
            )}
          </VStack>
        )}
      </VStack>
    </DetailCard>
  );
}

export function SkillDraftRevisionDiffs({ detail, revisionOf }: { detail: SkillDraftDetail; revisionOf: string }) {
  const diffs = detail.revision_diffs || [];
  return (
    <DetailCard title={`Revision of ${revisionOf}`}>
      <VStack gap={2}>
        {detail.layout !== "folder" ? (
          <Pre>{String(detail.revision_diff || "No diff available.")}</Pre>
        ) : diffs.length === 0 ? (
          <Text type="supporting">No file changes.</Text>
        ) : (
          diffs.map((item) => (
            <Collapsible
              key={item.path}
              defaultIsOpen={diffs.length <= 3}
              chevronPosition="start"
              trigger={
                <Text type="code">
                  {item.path} · {item.status}
                </Text>
              }
            >
              <Pre>{item.diff || ""}</Pre>
            </Collapsible>
          ))
        )}
      </VStack>
    </DetailCard>
  );
}
