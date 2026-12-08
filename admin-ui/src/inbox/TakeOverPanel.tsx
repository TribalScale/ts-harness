import { useCallback, useEffect, useState } from "react";
import { apiFetch } from "../api/client";
import type { TakeOver, TakeOverCommand } from "../api/types";
import { Button } from "../components/Button";
import { stripAnsi } from "../format/ansi";

function CopyButton({ text, label }: { text: string; label: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <Button
      variant="ghost"
      size="sm"
      aria-label={`Copy: ${label}`}
      onClick={async () => {
        try {
          await navigator.clipboard?.writeText(text);
          setCopied(true);
          window.setTimeout(() => setCopied(false), 1500);
        } catch {
          setCopied(false);
        }
      }}
    >
      {copied ? "Copied" : "Copy"}
    </Button>
  );
}

function CommandRow({ command }: { command: TakeOverCommand }) {
  return (
    <li className="takeover-command">
      <span className="muted">{command.label}</span>
      <div className="takeover-command-line">
        <code className="mono">{command.command}</code>
        <CopyButton text={command.command} label={command.label} />
      </div>
    </li>
  );
}

/** Everything a person needs to continue by hand. Read-only: nothing here changes the ticket. */
export function TakeOverDetails({ data }: { data: TakeOver }) {
  const commands = data.commands || [];
  const all = commands.map((c) => c.command).join("\n");
  return (
    <div className="takeover">
      <dl className="takeover-facts">
        {data.repo_url && (
          <>
            <dt>Repository</dt>
            <dd>
              <code className="mono">{data.repo || data.repo_url}</code>
            </dd>
          </>
        )}
        <dt>Branch</dt>
        <dd>
          {data.branch ? <code className="mono">{data.branch}</code> : <span className="muted">No PR branch recorded yet.</span>}
          {data.base_branch && <span className="muted"> (into {data.base_branch})</span>}
        </dd>
        {data.pr_url && (
          <>
            <dt>Pull request</dt>
            <dd>
              <a href={data.pr_url} target="_blank" rel="noreferrer">
                {data.pr_url}
              </a>
            </dd>
          </>
        )}
      </dl>
      {commands.length > 0 && (
        <section aria-label="Commands">
          <div className="takeover-commands-head">
            <h4>Commands</h4>
            <CopyButton text={all} label="all commands" />
          </div>
          <ol className="takeover-commands">
            {commands.map((command, index) => (
              <CommandRow key={`${command.command}-${index}`} command={command} />
            ))}
          </ol>
          {!data.install_commands_known && (
            <p className="muted">
              The last run did not record how dependencies install; use the repo's usual install step.
            </p>
          )}
          <p className="muted">The checks are the ones the harness ran on the last coding run.</p>
        </section>
      )}
      {data.findings?.length > 0 && (
        <section aria-label="Blocking findings">
          <h4>Blocking findings{data.findings_source ? ` (${data.findings_source})` : ""}</h4>
          <ul className="takeover-findings">
            {data.findings.map((finding, index) => {
              const where = finding.file ? `${finding.file}${finding.line ? `:${finding.line}` : ""}` : "";
              return (
                <li key={index}>
                  {finding.severity && <span className={`story-severity story-severity-${finding.severity}`}>{finding.severity}</span>}{" "}
                  {where && <code className="mono">{where}</code>} {stripAnsi(finding.message)}
                </li>
              );
            })}
          </ul>
        </section>
      )}
      {data.work_order?.text && (
        <details className="takeover-work-order">
          <summary>Work order{data.work_order.id ? ` ${data.work_order.id}` : ""}</summary>
          <pre className="mono">{data.work_order.text}</pre>
          {data.work_order.truncated && <p className="muted">Shortened; the full text is on the ticket.</p>}
        </details>
      )}
      {data.next_step && (
        <section aria-label="After you push">
          <h4>After you push a fix</h4>
          <p>{data.next_step}</p>
        </section>
      )}
    </div>
  );
}

/** "Take over locally": loads the details on demand for a workflow (and its stuck step). The Inbox
 * names it "Work on this locally" and says it needs repository access; Live keeps the defaults. */
export function TakeOverPanel({
  workflowId,
  taskId,
  title = "Take over locally",
  hint = "The branch, commands and findings to continue this by hand.",
  note,
}: {
  workflowId: string;
  taskId?: string;
  title?: string;
  hint?: string;
  /** Shown under the button whatever the state, e.g. "You need access to this repository". */
  note?: string;
}) {
  const [open, setOpen] = useState(false);
  const [data, setData] = useState<TakeOver | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      const query = taskId ? `?task_id=${encodeURIComponent(taskId)}` : "";
      setData(await apiFetch<TakeOver>(`/admin/workflows/${encodeURIComponent(workflowId)}/take-over${query}`));
    } catch (e: any) {
      setError(String(e?.message || e));
    }
  }, [workflowId, taskId]);

  useEffect(() => {
    setData(null);
    setOpen(false);
  }, [workflowId, taskId]);

  return (
    <section className="detail-card takeover-card" aria-label={title}>
      <div className="takeover-head">
        <h3>{title}</h3>
        <Button
          variant="secondary"
          size="sm"
          aria-expanded={open}
          onClick={() => {
            const next = !open;
            setOpen(next);
            if (next && !data) void load();
          }}
        >
          {open ? "Hide" : title}
        </Button>
      </div>
      {note && <p className="muted takeover-note">{note}</p>}
      {!open && <p className="muted">{hint}</p>}
      {open && error && (
        <div className="error-banner" role="alert">
          {error}
        </div>
      )}
      {open && !error && !data && <p className="muted">Loading…</p>}
      {open && data && <TakeOverDetails data={data} />}
    </section>
  );
}
