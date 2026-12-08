import { Button } from "./Button";
import { EmptyPanel } from "./EmptyPanel";
import { LoadingState } from "./LoadingState";

/**
 * One state of a page or panel. "loading" and "empty" are the shared Astryx pieces
 * (LoadingState, EmptyPanel); "error" and "stale" keep the console's alert box for now.
 */
export function PageState({
  kind,
  title,
  detail,
  onRetry,
}: {
  kind: "loading" | "empty" | "error" | "stale";
  title: string;
  detail?: string;
  onRetry?: () => void;
}) {
  const retry = onRetry ? (
    <Button variant="secondary" onClick={onRetry}>
      Try again
    </Button>
  ) : undefined;

  if (kind === "loading") return <LoadingState label={title} />;
  if (kind === "empty") return <EmptyPanel title={title} description={detail} action={retry} />;

  return (
    <section className={`page-state page-state-${kind}`} role={kind === "error" ? "alert" : "status"}>
      <h3>{title}</h3>
      {detail && <p>{detail}</p>}
      {retry}
    </section>
  );
}
