import { useState } from "react";
import * as stylex from "@stylexjs/stylex";
import { Button } from "@astryxdesign/core/Button";
import { HStack } from "@astryxdesign/core/HStack";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { borderVars, colorVars, radiusVars, spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { apiFetch } from "../api/client";
import type { PauseEntry, PauseResult, PauseScope } from "../api/types";
import { ErrorBanner } from "../components/ErrorBanner";

const SCOPE_TEXT: Record<string, string> = {
  ticket: "this ticket",
  queue: "its ticket queue",
  program: "its program",
  global: "all coding",
};

const styles = stylex.create({
  badge: {
    paddingBlock: spacingVars["--spacing-1"],
    paddingInline: spacingVars["--spacing-2"],
    borderInlineStartWidth: "3px",
    borderInlineStartStyle: "solid",
    borderInlineStartColor: colorVars["--color-warning"],
    borderRadius: radiusVars["--radius-inner"],
    backgroundColor: colorVars["--color-warning-muted"],
    color: colorVars["--color-on-warning-muted"],
  },
  // Inside a wrapping row of actions, the open form takes its own full line.
  fullLine: { flexBasis: "100%", width: "100%", minWidth: 0 },
  control: { display: "contents" },
  reason: { minWidth: "12rem", maxWidth: "100%" },
  border: { borderWidth: borderVars["--border-width"] },
});

/** "Paused (its program) by alice@example.com at 2026-11-28 10:15". */
export function pauseText(entry: PauseEntry, opts: { own?: boolean } = {}): string {
  const when = entry.at ? new Date(entry.at).toLocaleString() : "";
  const scope = opts.own ? "" : ` (${SCOPE_TEXT[entry.scope || ""] || entry.scope})`;
  return `Paused${scope} by ${entry.by || "someone"}${when ? ` at ${when}` : ""}`;
}

/** Who paused it and when, with the reason when one was given. */
export function PauseBadge({ entry, own = false }: { entry: PauseEntry; own?: boolean }) {
  return (
    <Text as="div" role="status" type="supporting" display="block" xstyle={styles.badge}>
      <Text type="inherit" weight="semibold">
        {pauseText(entry, { own })}
      </Text>
      {entry.reason && <Text type="inherit"> · {entry.reason}</Text>}
    </Text>
  );
}

/**
 * Pause or resume a ticket (or ticket queue), a program, or all coding. Steps already running
 * finish; the next coding run waits. Pausing twice or resuming something not paused is a no-op.
 * The buttons are small secondary Buttons; the reason row takes a full line in a wrapping row.
 */
export function PauseButton({
  scope,
  targetId = "",
  paused,
  label,
  onChanged,
}: {
  scope: PauseScope;
  targetId?: string;
  paused: boolean;
  label: string;
  onChanged?: (result: PauseResult) => void;
}) {
  const [asking, setAsking] = useState(false);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function act(action: "pause" | "resume") {
    setBusy(true);
    setError(null);
    try {
      const body: Record<string, string> = { scope, reason: action === "pause" ? reason.trim() : "" };
      if (scope === "ticket") body.workflow_id = targetId;
      if (scope === "program") body.program_id = targetId;
      const result = await apiFetch<PauseResult>(`/admin/${action}`, { method: "POST", body: JSON.stringify(body) });
      setMessage(result.message || null);
      setAsking(false);
      setReason("");
      onChanged?.(result);
    } catch (e: any) {
      setError(String(e?.message || e));
    } finally {
      setBusy(false);
    }
  }

  const noun = scope === "global" ? "all coding" : label || "it";
  return (
    <>
      {paused ? (
        <Button
          variant="secondary"
          size="sm"
          label={busy ? "Resuming…" : `Resume ${noun}`}
          isDisabled={busy}
          onClick={() => void act("resume")}
        />
      ) : asking ? (
        <HStack gap={2} wrap="wrap" align="end" xstyle={styles.fullLine}>
          <TextInput
            label={`Reason for pausing ${noun} (optional)`}
            isLabelHidden
            size="sm"
            placeholder="Reason (optional)"
            value={reason}
            onChange={(value) => setReason(value)}
            containerXstyle={styles.reason}
          />
          <Button
            variant="secondary"
            size="sm"
            label={busy ? "Pausing…" : "Confirm pause"}
            isDisabled={busy}
            onClick={() => void act("pause")}
          />
          <Button variant="ghost" size="sm" label="Cancel" isDisabled={busy} onClick={() => setAsking(false)} />
        </HStack>
      ) : (
        <Button variant="secondary" size="sm" label={`Pause ${noun}`} onClick={() => setAsking(true)} />
      )}
      {message && (
        <Text type="supporting" role="status">
          {message}
        </Text>
      )}
      {error && <ErrorBanner message={error} />}
    </>
  );
}
