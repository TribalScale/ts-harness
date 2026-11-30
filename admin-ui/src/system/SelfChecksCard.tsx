import { useCallback, useEffect, useState } from "react";
import { apiFetch } from "../api/client";
import type { SelfCheck, SelfCheckStatus, SelfChecksReport } from "../api/types";
import { StatusPill, type SemanticStatus } from "../components/StatusPill";

const PILL: Record<SelfCheckStatus, { status: SemanticStatus; label: string }> = {
  ok: { status: "success", label: "OK" },
  violation: { status: "danger", label: "Violation" },
  error: { status: "degraded", label: "Check failed" },
  skipped: { status: "not_configured", label: "Skipped" },
  disabled: { status: "muted", label: "Off" },
  pending: { status: "neutral", label: "Not run yet" },
};

function pill(status: string) {
  return PILL[status as SelfCheckStatus] || PILL.pending;
}

function when(value?: string | null): string {
  if (!value) return "";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

/**
 * The harness self-checks (system job `harness_self_checks`, every ten minutes): each invariant's
 * latest status and its last violation. Violations also go to the ops channel as alerts.
 */
export function SelfChecksCard() {
  const [report, setReport] = useState<SelfChecksReport | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const raw = await apiFetch<Partial<SelfChecksReport>>("/admin/self-checks");
      setReport({
        checked_at: raw.checked_at || null,
        checks: Array.isArray(raw.checks) ? (raw.checks as SelfCheck[]) : [],
      });
      setError(null);
    } catch (e: any) {
      setError(String(e?.message || e));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  if (!report) {
    return error ? <p className="muted">Self-checks unavailable: {error}</p> : null;
  }
  return (
    <section className="detail-card self-checks" aria-label="Self-checks">
      <h3>Self-checks</h3>
      <p className="muted">
        {report.checked_at ? `Last run ${when(report.checked_at)}` : "Not run yet"} · runs every ten minutes; violations
        are also posted to the ops channel.
      </p>
      {report.checks.length > 0 && (
        <ul className="self-checks-list">
          {report.checks.map((check) => (
            <li key={check.id}>
              <StatusPill status={pill(check.status).status} label={pill(check.status).label} />{" "}
              <strong>{check.title}</strong> <small className="muted">{check.summary}</small>
              {check.last_violation && check.status !== "violation" && (
                <small className="muted">
                  {" "}
                  · Last violation {when(check.last_violation.at)}: {check.last_violation.summary}
                </small>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
