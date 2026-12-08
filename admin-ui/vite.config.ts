/// <reference types="vitest/config" />
import { defineConfig, loadEnv, type Plugin } from "vite";
import react from "@vitejs/plugin-react";
import stylex from "@stylexjs/unplugin/vite";

/**
 * StyleX compiler for the console's own source (`stylex.create()` in src/, and StyleX-based
 * Astryx templates such as table-filter / table-page scaffolded into src/). Astryx packages ship
 * precompiled CSS (`astryx.css`), so per `npx astryx docs styling-overview` the compiler must
 * never touch node_modules/@astryxdesign: this wrapper skips node_modules and drops the plugin's
 * optimizeDeps exclusions (it would otherwise un-bundle every package that depends on StyleX).
 * Build output is appended to Vite's CSS asset; in dev it is served from /virtual:stylex.css.
 */
function stylexForAppSource(): Plugin {
  const plugin = stylex({ useCSSLayers: true }) as Plugin;
  const transform = plugin.transform as (...args: unknown[]) => unknown;
  return {
    ...plugin,
    config: undefined,
    transform(this: unknown, code: string, id: string, ...rest: unknown[]) {
      if (id.includes("/node_modules/")) return null;
      return transform.call(this, code, id, ...rest);
    },
  } as Plugin;
}

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  const gateway = env.VITE_GATEWAY_PROXY_TARGET || "http://localhost:18789";
  const proxy = {
    target: gateway,
    changeOrigin: true,
  };
  return {
    plugins: [stylexForAppSource(), react()],
    test: {
      environment: "jsdom",
      setupFiles: ["./src/test/setup.ts"],
      clearMocks: true,
      // Playwright browser tests live in e2e/ and run with `npm run test:e2e`.
      include: ["src/**/*.test.{ts,tsx}"],
    },
    server: {
      port: Number(env.VITE_DEV_PORT || 5173),
      proxy: {
        "/healthz": proxy,
        "/admin": proxy,
        "/session": proxy,
        "/intake": proxy,
        "/cron": proxy,
        "/workflow": proxy,
      },
    },
    build: {
      outDir: "dist",
      sourcemap: true,
    },
  };
});
