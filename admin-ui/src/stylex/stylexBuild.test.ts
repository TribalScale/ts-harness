// @vitest-environment node
import { mkdtempSync, readdirSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { build } from "vite";
import { describe, expect, it } from "vitest";

/**
 * The production path of the StyleX compiler: a real `vite build` with the app's config must
 * append the CSS for StyleX in app source to the bundle's stylesheet (the Docker image runs the
 * same `npm run build`). StylexSmoke is not part of the app, so it is added as a second entry.
 * The plugin appends its CSS when the bundle is written, so this writes to a temp directory.
 */
describe("StyleX production build", () => {
  it("emits the smoke component's atomic CSS into the bundled stylesheet", async () => {
    const outDir = mkdtempSync(join(tmpdir(), "stylex-build-"));
    try {
      await build({
        configFile: "vite.config.ts",
        logLevel: "silent",
        build: {
          outDir,
          emptyOutDir: true,
          sourcemap: false,
          minify: false,
          rollupOptions: { input: { app: "index.html", smoke: "src/stylex/StylexSmoke.tsx" } },
        },
      });
      const assets = join(outDir, "assets");
      const css = readdirSync(assets)
        .filter((name) => name.endsWith(".css"))
        .map((name) => readFileSync(join(assets, name), "utf8"))
        .join("\n");
      // The smoke's `scrollMarginBlockStart` (a property no other stylesheet here uses) compiles
      // to an atomic rule that reads the theme's token by its literal name (lightningcss may lower
      // the logical property for the browser targets).
      expect(css).toMatch(/scroll-margin-(block-start|top):\s*var\(--spacing-2\)/);
    } finally {
      rmSync(outDir, { recursive: true, force: true });
    }
  }, 60_000);
});
