import * as stylex from "@stylexjs/stylex";
import { colorVars, spacingVars } from "@astryxdesign/core/theme/tokens.stylex";
import { Section } from "@astryxdesign/core/Section";

/**
 * Smoke check for the StyleX compiler (see vite.config.ts). `stylex.create()` throws
 * "Unexpected 'stylex.create' call at runtime" unless the compiler transformed this file,
 * so rendering it at all proves StyleX-based Astryx templates (table-filter, table-page, ...)
 * work here. Not mounted in the app; StylexSmoke.test.tsx renders it.
 */
const styles = stylex.create({
  box: {
    scrollMarginBlockStart: spacingVars["--spacing-2"],
    borderColor: colorVars["--color-accent"],
    borderStyle: "solid",
    borderWidth: 1,
  },
});

export function StylexSmoke() {
  return (
    <Section xstyle={styles.box} padding={2}>
      StyleX compiled
    </Section>
  );
}
