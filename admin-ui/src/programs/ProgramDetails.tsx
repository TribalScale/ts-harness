import { useState } from "react";
import { Code } from "@astryxdesign/core/Code";
import { Collapsible } from "@astryxdesign/core/Collapsible";
import { Link } from "@astryxdesign/core/Link";
import { MetadataList, MetadataListItem } from "@astryxdesign/core/MetadataList";
import { HStack, Stack } from "@astryxdesign/core/Stack";
import { Text } from "@astryxdesign/core/Text";
import { Button } from "../components/Button";
import { definitionName, ownerLabel, phaseLabel } from "./programFormat";

export interface PinnedWorkflowLink {
  phase: string;
  workflowType: string;
  version?: string;
  href: string;
}

function CopyValue({ value, label }: { value: string; label: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <HStack gap={2} align="center" wrap="wrap">
      <Code>{value}</Code>
      <Button
        variant="ghost"
        size="sm"
        type="button"
        aria-label={`Copy ${label}`}
        onClick={() => {
          void navigator.clipboard?.writeText(value).then(
            () => setCopied(true),
            () => setCopied(false),
          );
        }}
      >
        {copied ? "Copied" : "Copy"}
      </Button>
    </HStack>
  );
}

/**
 * The technical facts about a program, out of the way: which definition and version it runs,
 * the pinned revision, each phase's workflow version and the program id (copyable).
 */
export function ProgramDetails({
  programId,
  programType,
  version,
  revision,
  definitionHref,
  owner,
  pinnedWorkflows,
}: {
  programId?: string;
  programType?: string;
  version?: string;
  revision?: string;
  definitionHref?: string;
  owner?: string;
  pinnedWorkflows: PinnedWorkflowLink[];
}) {
  const pin = `${programType || "program"}${version ? `@${version}` : ""}`;
  const [open, setOpen] = useState(false);
  return (
    <Collapsible trigger={<Text weight="medium">Details</Text>} chevronPosition="start" isOpen={open} onOpenChange={setOpen}>
      {open && (
      <Stack gap={3} paddingBlock={2}>
        <MetadataList columns="single">
          {programType && (
            <MetadataListItem label="Kind of program">
              <Stack gap={0.5}>
                <Text>{definitionName(programType)}</Text>
                <Text type="supporting">
                  <span aria-label="Pinned program definition">
                    {definitionHref ? (
                      <Link href={definitionHref} tooltip="Open the definition this program runs">
                        {pin}
                      </Link>
                    ) : (
                      pin
                    )}
                  </span>
                </Text>
              </Stack>
            </MetadataListItem>
          )}
          {revision && (
            <MetadataListItem label="Definition revision">
              <CopyValue value={revision} label="definition revision" />
            </MetadataListItem>
          )}
          {programId && (
            <MetadataListItem label="Program id">
              <CopyValue value={programId} label="program id" />
            </MetadataListItem>
          )}
          {owner !== undefined && <MetadataListItem label="Started by">{ownerLabel(owner)}</MetadataListItem>}
        </MetadataList>
        {pinnedWorkflows.length > 0 && (
          <Stack gap={1} aria-label="Pinned workflow definitions">
            <Text type="label">Workflow for each phase</Text>
            {pinnedWorkflows.map((item) => (
              <Text key={`${item.phase}-${item.workflowType}`} type="supporting">
                <Link href={item.href} tooltip={`Open ${item.workflowType}`}>
                  {`${phaseLabel(item.phase)}: ${item.workflowType}${item.version ? `@${item.version}` : ""}`}
                </Link>
              </Text>
            ))}
          </Stack>
        )}
      </Stack>
      )}
    </Collapsible>
  );
}
