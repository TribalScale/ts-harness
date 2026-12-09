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
 *   SHOTS_FIXTURES "review" adds one Inbox item of each main kind, a busier Live → Now and a program
 *                 board with tickets (e2e/fixtures.review.ts); the default is the e2e fixtures alone
 *
 * A route can carry a name and clicks: "story=#/live|Show steps for DEMO-14|Details" opens #/live,
 * clicks the button (or link) named "Show steps for DEMO-14", then "Details", and saves
 * story-<state>-<project>.png. A click starting with "~" is a regular expression ("~^DEMO-14"); one
 * starting with "@" only scrolls that text into view ("@Pause DEMO-21").
 * Without a name, files are named <route>-<state>-<desktop|phone>.png,
 * e.g. live-files-loaded-desktop.png. A click that finds nothing is skipped (phone layouts differ).
 *
 *   SHOTS_DIR=/tmp/review SHOTS_ROUTES="#/inbox,#/live" npm run screenshots
 */
import { test, type Page } from "@playwright/test";
import { mockApi } from "./mockApi";
import { reviewBoard, reviewInboxItems, reviewLiveResponse, reviewToolApproval } from "./fixtures.review";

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
  .filter(Boolean);
const stateSetting = process.env.SHOTS_STATE || "loaded";
const states = stateSetting === "both" ? ["loaded", "loading"] : [stateSetting];
const fullPage = process.env.SHOTS_FULL === "1";
const reviewFixtures = process.env.SHOTS_FIXTURES === "review";

type Shot = { name: string; route: string; clicks: string[] };

function parse(entry: string): Shot {
  const eq = entry.indexOf("=");
  const named = eq > 0 && !entry.slice(0, eq).includes("#");
  const [route, ...clicks] = (named ? entry.slice(eq + 1) : entry).split("|").map((part) => part.trim());
  return { name: named ? entry.slice(0, eq).trim() : slug(route), route, clicks };
}

/** Review data on top of mockApi (routes added later win in Playwright). */
async function addReviewFixtures(page: Page) {
  await page.route("**/admin/inbox", (route) =>
    route.fulfill({ contentType: "application/json", body: JSON.stringify({ items: reviewInboxItems() }) }),
  );
  await page.route("**/admin/approvals/*", (route) => {
    const id = new URL(route.request().url()).pathname.split("/").pop() || "";
    const body = reviewToolApproval(id);
    return body ? route.fulfill({ contentType: "application/json", body: JSON.stringify(body) }) : route.fallback();
  });
  await page.route("**/admin/live", (route) =>
    route.fulfill({ contentType: "application/json", body: JSON.stringify(reviewLiveResponse()) }),
  );
  await page.route("**/admin/programs/*/board", (route) => {
    const id = decodeURIComponent(new URL(route.request().url()).pathname.split("/")[3] || "");
    const body = reviewBoard(id);
    return body ? route.fulfill({ contentType: "application/json", body: JSON.stringify(body) }) : route.fallback();
  });
}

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

for (const entry of routes) {
  const shot = parse(entry);
  const route = shot.route.startsWith("#") ? shot.route : `#/${shot.route.replace(/^\//, "")}`;
  for (const state of states) {
    test(`${entry} (${state})`, async ({ page }, info) => {
      await mockApi(page);
      if (reviewFixtures) await addReviewFixtures(page);
      if (state === "loading") await holdDataCalls(page);
      await page.emulateMedia({ reducedMotion: "reduce" });
      await page.goto(`/${route}`);
      await page.waitForLoadState("domcontentloaded");
      // Let the shell sign in and the page render (or settle into its loading state).
      await page.waitForTimeout(state === "loading" ? 800 : 1200);
      for (const name of shot.clicks) {
        if (name.startsWith("@")) {
          // "@text": scroll that text into view instead of clicking.
          await page.getByText(name.slice(1), { exact: true }).first().scrollIntoViewIfNeeded().catch(() => undefined);
          await page.waitForTimeout(300);
          continue;
        }
        const match = name.startsWith("~") ? new RegExp(name.slice(1)) : name;
        const options = { name: match, exact: typeof match === "string" };
        const target = page.getByRole("button", options).or(page.getByRole("link", options)).first();
        if (await target.isVisible().catch(() => false)) {
          // A card's visually hidden button (Astryx ClickableCard) takes a forced click.
          await target.click({ timeout: 3000 }).catch(() => target.click({ force: true }));
          await page.waitForTimeout(600);
        }
      }
      await page.screenshot({ path: `${dir}/${shot.name}-${state}-${info.project.name}.png`, fullPage });
    });
  }
}
