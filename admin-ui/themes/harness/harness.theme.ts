// The harness theme. `astryx experimental theme editor` wrote this file once and never changes it again.
// The checked settings live in harness.settings.json and the generated harness.settings.ts.
// Astryx 0.7.19 removed the theme editor, so those two files are frozen: make every change below,
// where it wins over the settings, then rebuild (admin-ui/AGENTS.md, "Console design foundation").
import {defineTheme} from '@astryxdesign/core/theme';
import {harnessSettings} from './harness.settings';

// The console loads Inter from npm as the variable font (`@fontsource-variable/inter`, imported by
// src/themes/harness/harness.fonts.css), whose family is "Inter Variable". The settings also named a
// plain "Inter" fallback that nothing loads, so the stack names only the family that loads plus
// system fonts.
const fontFallbacks = 'system-ui, -apple-system, "Segoe UI", sans-serif';

export const harnessTheme = defineTheme({
  extends: harnessSettings,
  name: 'harness',
  tokens: {
    // Astryx 0.7.19 draws input and selector frames with a new --color-border-control token
    // (neutral's #848484). The harness settings chose the emphasized border for those frames,
    // so keep that look: the same light and dark values as --color-border-emphasized.
    '--color-border-control': ['#C9C8C2', '#50504b'],
  },
  typography: {
    body: {family: 'Inter Variable', fallbacks: fontFallbacks},
    heading: {family: 'Inter Variable', fallbacks: fontFallbacks},
  },
});
