import type { ReactNode } from "react";
import * as stylex from "@stylexjs/stylex";
import { Button } from "@astryxdesign/core/Button";
import { Text } from "@astryxdesign/core/Text";
import { ToggleButton } from "@astryxdesign/core/ToggleButton";
import {
  borderVars,
  colorVars,
  fontWeightVars,
  radiusVars,
  spacingVars,
  textSizeVars,
} from "@astryxdesign/core/theme/tokens.stylex";

/** The console's pill filters (Inbox types, Live → Now health): outlined, the chosen one filled. */
export const chipStyles = stylex.create({
  chip: {
    borderRadius: radiusVars["--radius-full"],
    borderWidth: borderVars["--border-width"],
    borderStyle: "solid",
    borderColor: colorVars["--color-border-emphasized"],
    backgroundColor: colorVars["--color-background-card"],
    color: colorVars["--color-text-primary"],
    paddingInline: spacingVars["--spacing-3"],
    fontSize: textSizeVars["--font-size-base"],
    fontWeight: fontWeightVars["--font-weight-medium"],
    whiteSpace: "nowrap",
    flexShrink: 0,
  },
  // A type with nothing in it: quieter, still a target.
  empty: {
    borderColor: colorVars["--color-border"],
    backgroundColor: colorVars["--color-background-body"],
    color: colorVars["--color-text-secondary"],
  },
  on: {
    borderColor: colorVars["--color-text-primary"],
    backgroundColor: colorVars["--color-text-primary"],
    color: colorVars["--color-background-card"],
  },
  // "More (2)": opens the empty types.
  more: {
    borderStyle: "dashed",
    backgroundColor: "transparent",
    color: colorVars["--color-text-accent"],
  },
  count: { opacity: 0.85 },
});

/**
 * One filter chip: a toggle (aria-pressed) whose name is "<label> <count>", e.g. "Stuck 2".
 * `size="lg"` on a phone keeps the target at least 44px tall with the shell's density.
 */
export function FilterChip({
  label,
  count,
  isPressed,
  isEmpty = false,
  size = "md",
  onPress,
}: {
  label: string;
  count?: number;
  isPressed: boolean;
  isEmpty?: boolean;
  size?: "sm" | "md" | "lg";
  onPress: () => void;
}) {
  const name = count === undefined ? label : `${label} ${count}`;
  return (
    <ToggleButton
      label={name}
      size={size}
      isPressed={isPressed}
      onPressedChange={() => onPress()}
      xstyle={[chipStyles.chip, isEmpty && !isPressed && chipStyles.empty, isPressed && chipStyles.on]}
    >
      <Text size="base" weight="medium" color="inherit">
        {label}
        {count !== undefined && (
          <>
            {" "}
            <Text type="inherit" xstyle={chipStyles.count}>
              {count}
            </Text>
          </>
        )}
      </Text>
    </ToggleButton>
  );
}

/** A chip-shaped plain button (e.g. "More (2)"), for actions that sit among the filters. */
export function ChipButton({
  label,
  children,
  size = "md",
  onClick,
  ...aria
}: {
  label: string;
  children?: ReactNode;
  size?: "sm" | "md" | "lg";
  onClick: () => void;
  "aria-expanded"?: boolean;
  "aria-controls"?: string;
}) {
  return (
    <Button
      label={label}
      variant="ghost"
      size={size}
      onClick={onClick}
      xstyle={[chipStyles.chip, chipStyles.more]}
      {...aria}
    >
      {children ?? (
        <Text size="base" weight="medium" color="inherit">
          {label}
        </Text>
      )}
    </Button>
  );
}
