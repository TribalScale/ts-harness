import { defineConfig, devices } from "@playwright/test";

/**
 * Review screenshots of console routes (not part of CI or `npm run test:e2e`): see
 * e2e/screenshots.capture.ts for the options. Serves the built UI like the e2e suite, so build
 * first: `npm run screenshots` does both.
 */
const PORT = Number(process.env.E2E_UI_PORT || 4174);

export default defineConfig({
  testDir: "e2e",
  testMatch: "screenshots.capture.ts",
  fullyParallel: true,
  reporter: "list",
  use: {
    baseURL: `http://localhost:${PORT}`,
    headless: true,
  },
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } } },
    {
      name: "phone",
      use: { ...devices["Desktop Chrome"], viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, deviceScaleFactor: 2 },
    },
  ],
  webServer: {
    command: `npx vite preview --port ${PORT} --strictPort`,
    url: `http://localhost:${PORT}`,
    reuseExistingServer: true,
    timeout: 60_000,
  },
});
