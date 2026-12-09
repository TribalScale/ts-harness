import { useEffect, useId, useRef, useState } from "react";
import { Collapsible } from "@astryxdesign/core/Collapsible";
import { HStack, Stack } from "@astryxdesign/core/Stack";
import { Text } from "@astryxdesign/core/Text";
import { apiFetch } from "../api/client";
import type { ProgramBudget, ProgramOwnBudget } from "../api/types";
import { money, STATUS } from "../budgets/BudgetsPage";
import { Button } from "../components/Button";
import { StatusPill } from "../components/StatusPill";

/** The full explanation of what happens at 100%, for "How budgets work". */
const ACTION_TEXT: Record<ProgramOwnBudget["action"], string> = {
  downgrade:
    "revisions, complex first runs and pre-push reviews use the default coding model instead of the stronger one",
  stop: "new coding jobs for its tickets wait",
};

/** What happens at 100%, short enough for one line. */
const ACTION_SHORT: Record<ProgramOwnBudget["action"], string> = {
  downgrade: "uses the standard model",
  stop: "new coding jobs wait",
};

/**
 * The one short rule line under the bar: "Warns at 80% · uses the standard model at 100%", or,
 * once the budget is reached, what is happening now ("Budget reached · new coding jobs wait (2 waiting)").
 */
export function budgetRuleLine(budget: ProgramOwnBudget): string {
  const short = ACTION_SHORT[budget.action] || ACTION_SHORT.downgrade;
  if (budget.status === "reached") {
    const held = budget.action === "stop" && budget.held_jobs ? ` (${budget.held_jobs} waiting)` : "";
    return `Budget reached · ${short}${held}`;
  }
  return `Warns at ${budget.warn_at_percent}% · ${short} at 100%`;
}

/** Where the budget comes from, for "How budgets work". */
export function budgetSourceWords(budget: ProgramOwnBudget): string {
  if (budget.source === "program") return `Set for this program${budget.set_by ? ` by ${budget.set_by}` : ""}.`;
  if (budget.source === "default") return "This program uses the default budget for every program.";
  return "This program has no budget.";
}

function SetBudgetDialog({
  programId,
  budget,
  open,
  onClose,
  onSaved,
}: {
  programId: string;
  budget: ProgramOwnBudget;
  open: boolean;
  onClose: () => void;
  onSaved: (data: ProgramBudget) => void;
}) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const [amount, setAmount] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (open && !dialog.open) {
      setAmount(budget.source === "program" ? String(budget.budget_usd) : "");
      setReason("");
      setError(null);
      if (typeof dialog.showModal === "function") dialog.showModal();
      else dialog.setAttribute("open", "");
    } else if (!open && dialog.open) {
      if (typeof dialog.close === "function") dialog.close();
      else dialog.removeAttribute("open");
    }
  }, [open, budget]);

  const cleared = amount.trim() === "";
  const value = Number(amount);
  const overLimit = !cleared && budget.set_limit !== null && value > budget.set_limit;
  const invalid = (!cleared && (!Number.isFinite(value) || value < 0)) || !reason.trim() || overLimit;

  async function submit() {
    if (invalid) return;
    setBusy(true);
    try {
      const data = await apiFetch<ProgramBudget>(`/admin/budgets/programs/${encodeURIComponent(programId)}`, {
        method: "PUT",
        body: JSON.stringify({ amount_usd: cleared ? null : value, reason: reason.trim() }),
      });
      onSaved(data);
      onClose();
    } catch (e: any) {
      setError(String(e.message || e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby={titleId}
      className="dialog dialog-form"
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
    >
      {open && (
        <section aria-label="Set program budget">
          <h2 id={titleId}>Program budget</h2>
          <p className="muted">
            Spent {money(budget.spent_usd, budget.currency)} so far. Leave the amount empty to use the default for every
            program.
            {budget.set_limit !== null ? ` Managers can set up to ${money(budget.set_limit, budget.currency)}.` : ""}
          </p>
          <label className="form-field">
            <span>Budget for the whole program ({budget.currency})</span>
            <input
              aria-label="Program budget"
              type="number"
              min={0}
              step="10"
              value={amount}
              onChange={(e) => setAmount(e.target.value)}
            />
          </label>
          {overLimit && (
            <p className="field-error" role="alert">
              Above the manager limit; ask an admin.
            </p>
          )}
          <label className="form-field">
            <span>Reason</span>
            <textarea aria-label="Reason" rows={3} value={reason} onChange={(e) => setReason(e.target.value)} />
          </label>
          {error && (
            <p className="field-error" role="alert">
              {error}
            </p>
          )}
          <div className="dialog-actions">
            <Button variant="secondary" onClick={onClose}>
              Cancel
            </Button>
            <Button busy={busy} disabled={invalid} onClick={() => void submit()}>
              Save budget
            </Button>
          </div>
        </section>
      )}
    </dialog>
  );
}

const COMPUTE_NOTE =
  "Compute is the coding workers' run time x size x price per vCPU-hour and GB-hour, an estimate at list prices " +
  "(compute_pricing in the runtime config; local Docker workers cost 0 unless priced).";

/**
 * The one small spend line: "Model 27.90 USD · compute 1.39 USD · 4.10 USD this month", with
 * "(not counted)" after compute when compute does not count toward the budget. Without the
 * model/compute split it is just the month's spend.
 */
export function spendSplit(budget: ProgramOwnBudget): string {
  const { currency } = budget;
  const month = `${money(budget.spent_month_usd, currency)} this month`;
  if (budget.compute_spent_usd == null) return month;
  const model = money(budget.model_spent_usd ?? budget.spent_usd - budget.compute_spent_usd, currency);
  const compute = money(budget.compute_spent_usd, currency);
  const counted = budget.compute_in_budgets === false ? " (not counted)" : "";
  return `Model ${model} · compute ${compute}${counted} · ${month}`;
}

/** Whether compute counts toward the budget, for "How budgets work" ("" when there is no split). */
function computeWords(budget: ProgramOwnBudget): string {
  if (budget.compute_spent_usd == null) return "";
  return budget.compute_in_budgets === false
    ? "Compute is shown but not counted toward the budget."
    : "Compute counts toward the budget.";
}

/**
 * Spending, compact: spent of budget with the bar and badge, one short rule line, the
 * model/compute split on one small line, and the long explanation behind "How budgets work".
 */
export function ProgramBudgetCard({
  programId,
  budget,
  onSaved,
}: {
  programId: string;
  budget: ProgramOwnBudget;
  onSaved: (data: ProgramBudget) => void;
}) {
  const [editing, setEditing] = useState(false);
  const { currency } = budget;
  const spent = money(budget.spent_usd, currency);
  const hasBudget = budget.status !== "none";
  const compute = computeWords(budget);

  return (
    <section className="callout program-budget" aria-label="Program spending">
      <Stack gap={1}>
        <HStack gap={2} align="center" hAlign="between" wrap="wrap">
          <Text weight="semibold">Spending</Text>
          {budget.can_set && (
            <Button variant="secondary" onClick={() => setEditing(true)}>
              {budget.source === "program" ? "Change budget" : "Set budget"}
            </Button>
          )}
        </HStack>
        {budget.status !== "none" ? (
          <HStack gap={2} align="center" wrap="wrap">
            <Text hasTabularNumbers>
              {`Spent ${spent} of ${money(budget.budget_usd, currency)}`}
            </Text>
            <meter
              aria-label="Program budget used"
              min={0}
              max={100}
              low={budget.warn_at_percent}
              high={99.99}
              optimum={0}
              value={Math.min(budget.percent ?? 0, 100)}
            />
            <Text hasTabularNumbers>{`${budget.percent}%`}</Text>
            <StatusPill status={STATUS[budget.status].status} label={STATUS[budget.status].label} />
          </HStack>
        ) : (
          <Text hasTabularNumbers>{`Spent ${spent} · no budget`}</Text>
        )}
        {hasBudget && <Text type="supporting">{budgetRuleLine(budget)}</Text>}
        <Text type="supporting" hasTabularNumbers>
          {spendSplit(budget)}
        </Text>
        <Collapsible trigger={<Text type="supporting">How budgets work</Text>} chevronPosition="start" defaultIsOpen={false}>
          <Stack gap={1} paddingBlockStart={1}>
            <Text type="supporting">{budgetSourceWords(budget)}</Text>
            {hasBudget && (
              <Text type="supporting">
                {`At ${budget.warn_at_percent}% the program's thread is warned; at 100% ${ACTION_TEXT[budget.action]}.`}
              </Text>
            )}
            {compute && <Text type="supporting">{`${compute} ${COMPUTE_NOTE}`}</Text>}
          </Stack>
        </Collapsible>
      </Stack>
      <SetBudgetDialog
        programId={programId}
        budget={budget}
        open={editing}
        onClose={() => setEditing(false)}
        onSaved={onSaved}
      />
    </section>
  );
}
