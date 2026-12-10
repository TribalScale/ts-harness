import { useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { Button } from "@astryxdesign/core/Button";
import { HStack } from "@astryxdesign/core/HStack";
import { Text } from "@astryxdesign/core/Text";
import { TextArea } from "@astryxdesign/core/TextArea";
import { VStack } from "@astryxdesign/core/VStack";
import { apiFetch } from "../api/client";
import type { WorkOrderAmendments } from "../api/types";
import { hasPermission } from "../auth/session";
import { ErrorBanner } from "../components/ErrorBanner";

const styles = stylex.create({
  // Inside a wrapping row of actions, the open form takes its own full line.
  fullLine: { flexBasis: "100%", width: "100%", minWidth: 0 },
  history: { margin: 0, paddingInlineStart: "1.2rem" },
  wrap: { overflowWrap: "anywhere", whiteSpace: "pre-wrap" },
});

/**
 * "Amend work order" on a ticket: append a `## Scope amendment (by <you>, <date>)` to its work
 * order, which coding, code review and QA read from their next run. Lists earlier amendments.
 */
export function AmendWorkOrder({ workflowId, label, onDone }: { workflowId: string; label: string; onDone?: () => void }) {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [history, setHistory] = useState<WorkOrderAmendments | null>(null);

  async function loadHistory() {
    try {
      setHistory(await apiFetch<WorkOrderAmendments>(`/admin/workflows/${encodeURIComponent(workflowId)}/amendments`));
    } catch {
      setHistory(null);
    }
  }

  function toggle() {
    const next = !open;
    setOpen(next);
    setDone(null);
    setError(null);
    if (next) void loadHistory();
  }

  async function submit() {
    setSaving(true);
    setError(null);
    try {
      await apiFetch("/admin/workflows/amend", {
        method: "POST",
        body: JSON.stringify({ workflow_id: workflowId, text }),
      });
      setText("");
      setDone(`Amended ${label}. Coding, code review and QA read it from their next run.`);
      void loadHistory();
      onDone?.();
    } catch (e: any) {
      setError(String(e?.message || e));
    } finally {
      setSaving(false);
    }
  }

  // Same permission as other decisions on a ticket's steps; the server checks it and program access too.
  if (!hasPermission("approve_gate")) return null;
  return (
    <>
      <Button variant="secondary" size="sm" label="Amend work order" aria-expanded={open} onClick={toggle} />
      {open && (
        <VStack gap={1.5} aria-label={`Amend ${label}`} role="group" xstyle={styles.fullLine}>
          <TextArea
            label="Scope amendment"
            isLabelHidden
            description="Added to the work order as a scope amendment with your name and today's date. It wins over the rest of the work order for coding, code review and QA."
            rows={4}
            value={text}
            onChange={(value) => setText(value)}
            placeholder="For example: row surfaces (#F3F4F6) belong to PROJ-12; judge only the schedule blocks here."
            width="100%"
          />
          <HStack>
            <Button
              variant="primary"
              size="sm"
              label={saving ? "Amending…" : "Add amendment"}
              isDisabled={saving || !text.trim()}
              onClick={() => void submit()}
            />
          </HStack>
          {done && (
            <Text type="supporting" role="status">
              {done}
            </Text>
          )}
          {error && <ErrorBanner message={error} />}
          {history && history.amendments.length > 0 && (
            <VStack as="ol" gap={1.5} aria-label={`${label} amendments`} xstyle={styles.history}>
              {history.amendments.map((item) => (
                <VStack as="li" key={item.id} gap={0.5}>
                  <Text type="supporting">
                    {item.person} · {item.date}
                    {item.source === "pr_comment" ? " · from a PR comment" : ""}
                  </Text>
                  <Text xstyle={styles.wrap}>{item.text}</Text>
                </VStack>
              ))}
            </VStack>
          )}
        </VStack>
      )}
    </>
  );
}
