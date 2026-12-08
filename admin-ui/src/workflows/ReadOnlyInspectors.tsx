/**
 * Read-only views of the definition inspectors: built-in (and other locked) definitions show
 * their fields as plain label/value rows instead of a form full of disabled inputs.
 */
import { Heading } from "@astryxdesign/core/Heading";
import { Link } from "@astryxdesign/core/Link";
import { HStack, Stack } from "@astryxdesign/core/Stack";
import { Text } from "@astryxdesign/core/Text";
import { Button } from "../components/Button";
import type { EditableProgramNode } from "../program-definitions/ProgramInspector";
import type { ProgramDefinition, ProgramEdge, ProgramRuntimeConfig } from "../program-definitions/types";
import { stepLabel } from "../programs/programFormat";
import { JsonPreview, ReadOnlyFields, readableId } from "./DefinitionParts";
import type { FragmentDefinition, WorkflowDefinition, WorkflowStage } from "./types";

function modeText(section?: { mode?: string }, hasCustom = false): string {
  if (!section) return "Use tenant defaults";
  if (section.mode === "inherit") return "Use tenant defaults";
  if (section.mode === "custom" || hasCustom) return "Custom";
  return "Use tenant defaults";
}

/** The program's Jira defaults in words: which of them follow the tenant and what the custom ones say. */
export function jiraDefaultsSummary(config?: ProgramRuntimeConfig): Record<string, string> {
  const repos = config?.repo_picker?.repos || [];
  const filing = config?.jira_filing;
  const picker = config?.ticket_picker;
  const out: Record<string, string> = {
    "Repo allowlist": modeText(config?.repo_picker, repos.length > 0),
    "Jira filing": modeText(filing, Boolean(filing?.default_issue_type)),
    "Ticket picker": modeText(picker, Boolean(picker?.statuses?.length)),
  };
  if (repos.length) out.Repos = repos.map((repo) => (repo.default_branch ? `${repo.id} (${repo.default_branch})` : repo.id)).join(", ");
  if (filing?.default_issue_type) out["Default issue type"] = filing.default_issue_type;
  if (picker?.statuses?.length) out["Ticket statuses"] = picker.statuses.join(", ");
  return out;
}

export function ReadOnlyProgramInspector({
  definition,
  selectedNode,
  selectedEdge,
  onOpenWorkflow,
}: {
  definition: ProgramDefinition;
  selectedNode?: EditableProgramNode;
  selectedEdge?: (ProgramEdge & { id: string }) | null;
  onOpenWorkflow?: (workflowType: string) => void;
}) {
  return (
    <aside className="workflow-inspector" aria-label="Program inspector">
      <Stack gap={5} padding={4}>
        <ReadOnlyFields
          title="Program"
          value={{
            display_name: definition.display_name,
            program_type: definition.program_type,
            definition_version: definition.definition_version,
            startable_nodes: (definition.startable_nodes || []).map(readableId),
          }}
          labels={{
            display_name: "Name",
            program_type: "Program type",
            definition_version: "Version",
            startable_nodes: "Can start at",
          }}
        />
        {selectedNode && (
          <Stack gap={2}>
            <ReadOnlyFields
              title={`Phase: ${readableId(selectedNode.id)}`}
              value={{
                id: selectedNode.id,
                default_workflow_type: selectedNode.default_workflow_type,
                workflow_variants: (selectedNode.workflow_variants || []).map((variant) => variant.workflow_type),
                required_artifacts: selectedNode.required_artifacts,
                produces_artifacts: selectedNode.produces_artifacts,
                completion_adapter: selectedNode.completion_adapter,
                startable: selectedNode.startable,
                terminal: selectedNode.terminal,
                may_end: selectedNode.may_end,
              }}
              labels={{
                id: "Phase id",
                default_workflow_type: "Runs workflow",
                workflow_variants: "Other workflows by condition",
                required_artifacts: "Needs",
                produces_artifacts: "Produces",
                completion_adapter: "When it finishes",
                startable: "Can start here",
                terminal: "Last phase",
                may_end: "May end here",
              }}
            />
            {onOpenWorkflow && selectedNode.default_workflow_type && (
              <HStack>
                <Button variant="secondary" size="sm" type="button" onClick={() => onOpenWorkflow(selectedNode.default_workflow_type)}>
                  Open workflow
                </Button>
              </HStack>
            )}
          </Stack>
        )}
        {selectedEdge && (
          <ReadOnlyFields
            title="Transition"
            value={{
              from: readableId(selectedEdge.source),
              to: readableId(selectedEdge.target),
              mode: selectedEdge.mode === "automatic" ? "Starts by itself" : "Someone starts it",
              confirm_required: selectedEdge.confirm_required,
              signals: selectedEdge.signals,
            }}
            labels={{ confirm_required: "Needs confirmation", signals: "Chat phrases" }}
          />
        )}
        <Stack gap={2}>
          <ReadOnlyFields title="Jira defaults" value={jiraDefaultsSummary(definition.config)} />
          <Text type="supporting">
            <Link href="#/system/settings">Edit tenant defaults in Settings</Link>
          </Text>
        </Stack>
        <Stack gap={1}>
          <Heading level={3}>Schedule</Heading>
          <Text type="supporting">Start a new run of this program on a cron schedule.</Text>
          <Text type="supporting">
            <Link href={`#/system/cron?attachProgram=${encodeURIComponent(definition.program_type || "")}`}>
              Schedule this program
            </Link>
          </Text>
        </Stack>
        <Stack gap={1}>
          <Heading level={3}>Slack start</Heading>
          <Text type="supporting">
            <Link href="#/system/settings/routing">Edit in Settings → Routing</Link>
          </Text>
        </Stack>
        <JsonPreview label="Current definition JSON" value={definition} />
      </Stack>
    </aside>
  );
}

function stageSummary(stage: WorkflowStage): Record<string, unknown> {
  const hook = (value: unknown) => (value && typeof value === "object" ? String((value as { hook?: string }).hook || "") : "");
  return {
    name: stage.name,
    kind: stage.kind,
    agent_id: stage.agent_id,
    depends_on: (stage.depends_on || []).map((name) => stepLabel(name)),
    approval_required: stage.approval_required,
    plan_approval_required: stage.plan_approval_required,
    contract_ref: stage.contract_ref,
    required_artifacts: stage.required_artifacts,
    skill_hints: stage.skill_hints,
    tool_allow: stage.tool_allow,
    wait_external: hook(stage.wait_external),
    barrier: hook(stage.barrier),
    on_complete: hook(stage.on_complete),
    on_reject: hook(stage.on_reject),
    fragment: stage.fragment ? `${stage.fragment}${stage.version ? ` v${stage.version}` : ""}` : "",
    max_retries: stage.retry?.max_retries,
    timeout_seconds: stage.retry?.timeout_seconds,
  };
}

const STAGE_LABELS: Record<string, string> = {
  name: "Step id",
  agent_id: "Run by",
  depends_on: "After",
  approval_required: "Needs approval",
  plan_approval_required: "Plan needs approval",
  contract_ref: "Output contract",
  required_artifacts: "Needs",
  tool_allow: "Tools",
  wait_external: "Waits for",
  barrier: "Waits on",
  on_complete: "When done",
  on_reject: "When rejected",
};

export function ReadOnlyWorkflowInspector({
  definition,
  selectedStage,
}: {
  definition: WorkflowDefinition;
  selectedStage?: WorkflowStage;
}) {
  return (
    <aside className="workflow-inspector" aria-label="Workflow inspector">
      <Stack gap={5} padding={4}>
        <ReadOnlyFields
          title="Workflow"
          value={{
            display_name: definition.display_name,
            workflow_type: definition.workflow_type,
            definition_version: definition.definition_version,
            phase: definition.program?.phase,
            next_phase: definition.program?.next_phase,
            stages: `${definition.stages.length}`,
          }}
          labels={{
            display_name: "Name",
            workflow_type: "Workflow type",
            definition_version: "Version",
            phase: "Program phase",
            next_phase: "Next phase",
            stages: "Steps",
          }}
        />
        {selectedStage ? (
          <ReadOnlyFields title={`Step: ${stepLabel(selectedStage.name)}`} value={stageSummary(selectedStage)} labels={STAGE_LABELS} />
        ) : (
          <Text type="supporting">Pick a step in the list or the map to see what it does.</Text>
        )}
        <JsonPreview label="Current definition JSON" value={definition} />
      </Stack>
    </aside>
  );
}

export function ReadOnlyFragmentInspector({
  definition,
  selectedStage,
}: {
  definition: FragmentDefinition;
  selectedStage?: WorkflowStage;
}) {
  return (
    <aside className="workflow-inspector" aria-label="Fragment inspector">
      <Stack gap={5} padding={4}>
        <ReadOnlyFields
          title="Fragment"
          value={{
            display_name: definition.display_name,
            fragment_id: definition.fragment_id,
            definition_version: definition.definition_version,
            description: definition.description,
            params: Object.keys(definition.params || {}),
            inputs: Object.keys(definition.inputs || {}),
          }}
          labels={{
            display_name: "Name",
            fragment_id: "Fragment id",
            definition_version: "Version",
            params: "Params",
            inputs: "Inputs",
          }}
        />
        {selectedStage && (
          <ReadOnlyFields title={`Step: ${stepLabel(selectedStage.name)}`} value={stageSummary(selectedStage)} labels={STAGE_LABELS} />
        )}
        <JsonPreview label="Current fragment JSON" value={definition} />
      </Stack>
    </aside>
  );
}
