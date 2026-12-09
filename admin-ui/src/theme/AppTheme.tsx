import type { ReactNode } from "react";
import { Theme } from "@astryxdesign/core/theme";
import { defaultThemeSlug, themes } from "../astryx-themes";

/**
 * The console's custom Astryx theme ("harness", built on neutral). Its source lives in
 * admin-ui/themes/harness/ (changes go in harness.theme.ts, then `npx astryx theme build`; see
 * admin-ui/AGENTS.md); src/themes/harness/ and src/astryx-themes.ts are generated from it.
 */
export function AppTheme({ children }: { children: ReactNode }) {
  return (
    <Theme theme={themes[defaultThemeSlug]} mode="light">
      {children}
    </Theme>
  );
}
