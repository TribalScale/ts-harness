# AGENTS

Project-specific guidance for AI coding agents.

<!-- ASTRYX:START -->
Astryx v0.7.13 · 174 components
CLI: run every command as `npx astryx <cmd>` (shown below as `astryx ...`).

SETUP (once, in app entry e.g. main.tsx) — without these, components render unstyled:
  import "@astryxdesign/core/reset.css";
  import "@astryxdesign/core/astryx.css";

WORKFLOW — start every page from a template, never from scratch:
1. `astryx build "<idea>"` — names the template to scaffold from and the parts it lacks.
2. `astryx template <name> <path>` — scaffold it; keep its frame, gap and padding; replace the content.
3. `astryx template <Block>` for parts it lacks; `astryx component <Name>` to read props before using one.
Changing an existing page? Keep it: skip step 2 and add blocks/components inside its sections.
Before you deliver a build, run `astryx doctor --built <dir>`; don't deliver it if it fails.

RULES:
- No <div> — components handle all layout and spacing.
- Read `astryx docs layout` before changing a template's frame.
- Dense data = rows (Table, List/Item), not Card-wrapped lists. Badge = counts only.
- Style with component props first, then tokens (var(--color-*|--spacing-*|--radius-*)). No raw hex/px. No StyleX/Tailwind compiler here — don't use xstyle/utility classes directly. Some templates use StyleX and need a compiler plugin; see `astryx docs styling-overview`.
- Palettes and custom colors go through the theme, never :root overrides. Run `astryx theme add <slug>` to import; `theme eject <slug>` only forks source. See `astryx docs theme`.
- SELF-CHECK: re-read the file; replace any raw <div>/<span>, imported .css/@apply, or hardcoded #hex/px with the component or a token.

`astryx help` lists every command. Key ones beyond the workflow:
  search "<query>"   find any component / hook / doc / template
  discover <words>   integrations you could add
  docs <topic>       getting-started, principles, tokens, theme … (`astryx docs` lists all)
  docs cli           commands and API reference
  docs authoring     build an integration package, and every field it holds
  upgrade --from <old version> --apply   run after a dependency bump
<!-- ASTRYX:END -->

## Console design foundation

Use these for new and redesigned screens. Inbox, Live (Now, Files, History, Metrics, the ticket story and the program board), Chat, Memory, Programs and Workflows are built with Astryx and StyleX and import no CSS file of their own (`src/inbox/inbox.css` and `src/live/live.css` are gone). Some older pages (System, settings, the builders) still use `className` rules from `src/styles.css`, which also holds the AppShell layout. Shared pieces for these pages live in `src/components/`: `FilterChip` / `ChipButton` (pill filters), `ToneBadge` (soft status badge), `SectionLabel` (small upper-case heading) and `DetailCard` (a titled detail card).

- **Theme:** the custom Astryx theme is `harness` (built on neutral). The 0.7.16 theme editor made it; Astryx 0.7.19 removed the editor, so `themes/harness/harness.settings.json` / `harness.settings.ts` (and the palette under `themes/harness/tokens/`) are frozen. Make changes in `themes/harness/harness.theme.ts` (tokens, typography and component overrides there win over the settings), then rebuild every output and re-add the theme:
  `npx astryx theme build themes/harness/harness.theme.ts` (the outputs beside the source), `npx astryx theme build themes/harness/harness.theme.ts --out src/themes/harness/harness.css`, `npx astryx theme build src/themes/harness/harnessTheme.ts`, `npx astryx theme add harness`. Run the same after every Astryx upgrade (the runtime trusts built CSS and never repairs stale outputs). Never hand-edit the generated files in `themes/harness/` or `src/themes/harness/` + `src/astryx-themes.ts`. `src/theme/AppTheme.tsx` applies it (light mode); the generated dark mode is not switched on yet. The theme keeps input and selector frames at the emphasized border (#C9C8C2) through `--color-border-control`.
- **Font:** Inter is bundled from npm as the variable font `@fontsource-variable/inter`, imported by `src/themes/harness/harness.fonts.css` (which `src/astryx-themes.ts` imports). Its family is "Inter Variable", so the theme's stack, `--ts-font` in `src/styles.css` names "Inter Variable" and system fonts only (no plain "Inter": nothing loads it and `astryx doctor` fails `theme-fonts` on it). No font CDN.
- **Base text size:** since Astryx 0.7.17 the Theme wrapper gives unsized text the theme's 14px; `src/styles.css` sets `font-size: 1rem; line-height: 1.5` on `#root [data-astryx-theme="harness"]` so the remaining plain-CSS pages and unsized text keep the 16px they were laid out on. Astryx components that size their own text are unaffected.
- **Doctor:** `npm run build && npx astryx doctor --built dist` must report 0 failures before you ship.
- **StyleX:** the compiler is set up (`@stylexjs/unplugin` in `vite.config.ts`, app source only, never `node_modules/@astryxdesign`), so StyleX-based templates (`table-filter`, `table-grouped`, `table-page`, ...) and `stylex.create()` + `xstyle` work, with tokens from `@astryxdesign/core/theme/tokens.stylex`. This replaces the "No StyleX compiler here" line in the generated block above. `src/stylex/` holds the smoke tests (`stylex.create()` compiles; the production build emits the CSS).
- **Loading and empty states:** `LoadingState` (`label`, `size="page" | "panel" | "inline"`) and `SkeletonRows` (`label`, `rows`, `rowHeight`) in `src/components/LoadingState.tsx`, `EmptyPanel` (`title`, `description`, `action`, `compact`) in `src/components/EmptyPanel.tsx`. `PageState kind="loading" | "empty"` uses them. Never render nothing (or "No items") while a request is in flight.
- **Review screenshots:** `SHOTS_DIR=/tmp/review SHOTS_ROUTES="#/inbox,#/live" SHOTS_STATE=both npm run screenshots` captures routes at desktop (1440x900) and phone (390x844) with the e2e API mocks (`e2e/screenshots.capture.ts`, `playwright.screenshots.config.ts`; not run in CI). `SHOTS_STATE=loading` holds every data call open to show loading states. `SHOTS_AUTH=sso|sso-loading|sso-error` signs out against a mock SSO config so `#/login` shows the sign-in page (ready, loading, failed exchange); `SHOTS_CHAT=thinking` never answers a sent message (with a `>message text` step in `SHOTS_ROUTES` that sends one) and `SHOTS_CHAT=program-starting` reports the chat's program as pending, to capture the thinking row.

## Tests

`npm test` runs vitest with jsdom. On Node 25 or later, Node's own `localStorage` global shadows jsdom's and every test fails with "Cannot read properties of undefined (reading 'clear')". Run `NODE_OPTIONS=--no-experimental-webstorage npm test` there; CI uses Node 20 and needs nothing.
