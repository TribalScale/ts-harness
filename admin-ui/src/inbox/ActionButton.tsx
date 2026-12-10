import * as stylex from "@stylexjs/stylex";
import { Button } from "@astryxdesign/core/Button";
import { Text } from "@astryxdesign/core/Text";
import { colorVars } from "@astryxdesign/core/theme/tokens.stylex";

const styles = stylex.create({
  // The approved decision buttons are a touch target taller than Astryx's large size.
  decision: { minHeight: "2.75rem" },
  // "Stop this ticket", "Reject": red words on no fill, a red tint on hover.
  danger: {
    color: colorVars["--color-text-error"],
    backgroundColor: {
      default: "transparent",
      ":hover": colorVars["--color-error-muted"],
    },
  },
  quiet: { color: colorVars["--color-text-secondary"] },
});

export type ActionVariant = "primary" | "secondary" | "danger" | "ghost";

const VARIANT = { primary: "primary", secondary: "secondary", danger: "ghost", ghost: "ghost" } as const;

/** The Inbox's decision buttons: primary (blue), secondary (outlined), danger (red words), ghost. */
export function ActionButton({
  variant = "secondary",
  size = "md",
  busy = false,
  href,
  wide = false,
  onClick,
  children,
}: {
  variant?: ActionVariant;
  size?: "sm" | "md";
  busy?: boolean;
  /** A link that looks like the button (e.g. "Edit first"). */
  href?: string;
  /** Fill the row (the phone's pinned decision bar). */
  wide?: boolean;
  onClick?: () => void;
  children: string;
}) {
  const label = busy ? "Working…" : children;
  return (
    <Button
      label={label}
      variant={VARIANT[variant]}
      size={size === "sm" ? "md" : "lg"}
      href={href}
      onClick={href ? undefined : onClick}
      isDisabled={busy}
      aria-busy={busy || undefined}
      width={wide ? "100%" : undefined}
      xstyle={[size === "md" && styles.decision, variant === "danger" && styles.danger, variant === "ghost" && styles.quiet]}
    >
      {size === "sm" ? (
        <Text size="base" color="inherit">
          {label}
        </Text>
      ) : undefined}
    </Button>
  );
}

