import { Button } from "../components/Button";
import type { FragmentSummary } from "./types";

export function WorkflowToolbar({
  readOnly,
  onAddTask,
  onAddGate,
  onAddExpand,
  onAddCompensate,
  onAddWait,
  onAddBarrier,
  onAddChildWorkflows,
  fragmentPicker,
  onToggleFragmentPicker,
  onInsertFragment,
  onDuplicate,
  onDelete,
  onFitView,
}: {
  readOnly: boolean;
  onAddTask: () => void;
  onAddGate: () => void;
  onAddExpand: () => void;
  onAddCompensate: () => void;
  onAddWait: () => void;
  onAddBarrier: () => void;
  onAddChildWorkflows?: () => void;
  fragmentPicker?: { open: boolean; fragments: FragmentSummary[]; error?: string | null };
  onToggleFragmentPicker?: () => void;
  onInsertFragment?: (fragment: FragmentSummary) => void;
  onDuplicate: () => void;
  onDelete: () => void;
  onFitView: () => void;
}) {
  return (
    <div className="workflow-toolbar" role="toolbar" aria-label="Workflow canvas tools">
      {!readOnly && (
        <>
          <Button variant="secondary" size="sm" onClick={onAddTask}>
            Add task
          </Button>
          <Button variant="secondary" size="sm" onClick={onAddGate}>
            Add gate
          </Button>
          <Button variant="secondary" size="sm" onClick={onAddExpand}>
            Add expand
          </Button>
          <Button variant="secondary" size="sm" onClick={onAddCompensate}>
            Add compensate
          </Button>
          <Button variant="secondary" size="sm" onClick={onAddWait}>
            Add wait
          </Button>
          <Button variant="secondary" size="sm" onClick={onAddBarrier}>
            Add barrier
          </Button>
          {onAddChildWorkflows && (
            <Button variant="secondary" size="sm" onClick={onAddChildWorkflows}>
              Child workflows
            </Button>
          )}
          {onToggleFragmentPicker && (
            <Button variant="secondary" size="sm" onClick={onToggleFragmentPicker}>
              Insert fragment
            </Button>
          )}
          <Button variant="secondary" size="sm" onClick={onDuplicate}>
            Duplicate selected
          </Button>
          <Button variant="danger" size="sm" onClick={onDelete}>
            Delete selected
          </Button>
        </>
      )}
      <Button variant="secondary" size="sm" onClick={onFitView}>
        Fit view
      </Button>
      {!readOnly && fragmentPicker?.open && (
        <div className="workflow-fragment-picker" role="listbox" aria-label="Active fragments">
          {fragmentPicker.error && <span className="error">{fragmentPicker.error}</span>}
          {!fragmentPicker.error && !fragmentPicker.fragments.length && (
            <span className="muted">No active fragments.</span>
          )}
          {fragmentPicker.fragments.map((fragment) => (
            <Button
              key={fragment.fragment_id}
              variant="ghost"
              onClick={() => onInsertFragment?.(fragment)}
            >
              {fragment.display_name || fragment.fragment_id} v{fragment.definition_version}
            </Button>
          ))}
        </div>
      )}
    </div>
  );
}
