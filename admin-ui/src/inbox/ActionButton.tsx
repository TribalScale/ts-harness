import type { ButtonHTMLAttributes } from "react";

/** The Inbox's decision buttons: primary (blue), secondary (outlined), danger (red text), ghost. */
export function ActionButton({
  variant = "secondary",
  size = "md",
  busy = false,
  className,
  children,
  disabled,
  ...rest
}: ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "primary" | "secondary" | "danger" | "ghost";
  size?: "sm" | "md";
  busy?: boolean;
}) {
  return (
    <button
      type="button"
      {...rest}
      className={["ibx-btn", `ibx-btn-${variant}`, size === "sm" ? "ibx-btn-sm" : "", className || ""].filter(Boolean).join(" ")}
      disabled={disabled || busy}
      aria-busy={busy || undefined}
    >
      {busy ? "Working…" : children}
    </button>
  );
}
