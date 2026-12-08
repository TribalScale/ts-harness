/**
 * Screenshots of console routes for design reviews. Not a test and not run in CI: it only runs
 * through playwright.screenshots.config.ts (`npm run screenshots`), at desktop (1440x900) and
 * phone (390x844), against the same mocked gateway as the e2e suite (e2e/mockApi.ts).
 *
 *   SHOTS_DIR     where the PNGs go (default /tmp/ts-harness-console-shots, outside the repo)
 *   SHOTS_ROUTES  comma-separated hash routes (default: the main pages), e.g. "#/inbox,#/live/files"
 *   SHOTS_STATE   "loaded" (default), "loading" (API calls never answer, so pages show their
 *                 loading states) or "both"
 *   SHOTS_FULL    "1" for full-page captures instead of the viewport
 *
 * Files are named <route>-<state>-<desktop|phone>.png, e.g. live-files-loaded-desktop.png.
 *
 *   SHOTS_DIR=/tmp/review SHOTS_ROUTES="#/inbox,#/live" npm run screenshots
 */
import { test, type Page } from "@playwright/test";
import { mockApi } from "./mockApi";

const DEFAULT_ROUTES = [
  "#/inbox",
  "#/chat",
  "#/live",
  "#/live/files",
  "#/live/history",
  "#/live/metrics",
  "#/programs",
  "#/memory",
  "#/workflows",
  "#/system",
];

const dir = (process.env.SHOTS_DIR || "/tmp/ts-harness-console-shots").replace(/\/$/, "");
const routes = (process.env.SHOTS_ROUTES || DEFAULT_ROUTES.join(","))
  .split(",")
  .map((route) => route.trim())
  .filter(Boolean)
  .map((route) => (route.startsWith("#") ? route : `#/${route.replace(/^\//, "")}`));
const stateSetting = process.env.SHOTS_STATE || "loaded";
const states = stateSetting === "both" ? ["loaded", "loading"] : [stateSetting];
const fullPage = process.env.SHOTS_FULL === "1";

function slug(route: string): string {
  return route.replace(/^#\/?/, "").replace(/[^a-zA-Z0-9]+/g, "-").replace(/^-|-$/g, "") || "home";
}

/** Holds every data call (not the sign-in check) open so the page stays in its loading state. */
async function holdDataCalls(page: Page) {
  await page.route(
    (url) => /^\/(admin|session|intake|cron|workflow)\//.test(url.pathname) && !url.pathname.startsWith("/admin/auth/"),
    () => new Promise<void>(() => {}),
  );
}

for (const route of routes) {
  for (const state of states) {
    test(`${route} (${state})`, async ({ page }, info) => {
      await mockApi(page);
      if (state === "loading") await holdDataCalls(page);
      await page.emulateMedia({ reducedMotion: "reduce" });
      await page.goto(`/${route}`);
      await page.waitForLoadState("domcontentloaded");
      // Let the shell sign in and the page render (or settle into its loading state).
      await page.waitForTimeout(state === "loading" ? 800 : 1200);
      await page.screenshot({ path: `${dir}/${slug(route)}-${state}-${info.project.name}.png`, fullPage });
    });
  }
}
