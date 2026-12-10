import type { ReactNode } from "react";
import * as stylex from "@stylexjs/stylex";
import { Heading } from "@astryxdesign/core/Heading";
import { colorVars, fontWeightVars, textSizeVars } from "@astryxdesign/core/theme/tokens.stylex";

const styles = stylex.create({
  label: {
    color: colorVars["--color-text-secondary"],
    fontSize: textSizeVars["--font-size-sm"],
    fontWeight: fontWeightVars["--font-weight-semibold"],
    letterSpacing: "0.06em",
    textTransform: "uppercase",
  },
});

/** A small upper-case group heading ("Needs you now", "Finished today"). */
export function SectionLabel({ level = 2, id, children }: { level?: 2 | 3 | 4; id?: string; children: ReactNode }) {
  return (
    <Heading level={level} id={id} xstyle={styles.label}>
      {children}
    </Heading>
  );
}
