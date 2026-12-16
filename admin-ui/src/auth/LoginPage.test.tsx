import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { jsonResponse, mockFetch } from "../test/render";
import { AppTheme } from "../theme/AppTheme";
import { SIGN_IN_FOOTER, SIGN_IN_TAGLINE } from "./AuthLayout";
import { LoginPage } from "./LoginPage";

const OIDC = {
  mode: "oidc",
  client_id: "console",
  authorization_endpoint: "https://idp.example.test/authorize",
  token_endpoint: "https://idp.example.test/token",
  scopes: ["openid"],
};

function renderLogin(onAuthed = vi.fn()) {
  return render(<LoginPage onAuthed={onAuthed} />, { wrapper: AppTheme });
}

afterEach(() => {
  window.history.replaceState({}, "", "/");
});

it("shows a spinner in the card while the sign-in options load", () => {
  mockFetch(() => new Promise<Response>(() => {}));
  renderLogin();
  expect(screen.getByRole("heading", { name: "TS Harness" })).toBeInTheDocument();
  expect(screen.getByText(SIGN_IN_TAGLINE)).toBeInTheDocument();
  expect(screen.getByText(SIGN_IN_FOOTER)).toBeInTheDocument();
  expect(screen.getAllByText("Loading sign-in options").length).toBeGreaterThan(0);
  expect(screen.queryByRole("button", { name: "Continue with SSO" })).not.toBeInTheDocument();
  expect(screen.queryByText(/operator console/i)).not.toBeInTheDocument();
});

it("offers SSO alone when there is no developer fallback", async () => {
  mockFetch(() => jsonResponse(OIDC));
  renderLogin();
  const sso = await screen.findByRole("button", { name: "Continue with SSO" });
  expect(sso).not.toHaveAttribute("aria-busy", "true");
  expect(screen.queryByText("Developer sign-in")).not.toBeInTheDocument();
  expect(screen.queryByPlaceholderText("GATEWAY_TOKEN")).not.toBeInTheDocument();
});

it("shows Signing in… on the SSO button while the code is exchanged", async () => {
  window.history.replaceState({}, "", "/?code=abc");
  sessionStorage.setItem("ec_pkce_verifier", "verifier");
  mockFetch((url) => {
    if (url.includes("/admin/auth/config")) return jsonResponse(OIDC);
    return new Promise<Response>(() => {});
  });
  renderLogin();
  const busy = await screen.findByRole("button", { name: "Signing in…" });
  expect(busy).toHaveAttribute("aria-busy", "true");
});

it("shows a failed exchange as a banner with Retry", async () => {
  window.history.replaceState({}, "", "/?code=abc");
  sessionStorage.setItem("ec_pkce_verifier", "verifier");
  mockFetch((url) => {
    if (url.includes("/admin/auth/config")) return jsonResponse(OIDC);
    return jsonResponse({ error: "invalid_grant" }, 400);
  });
  renderLogin();
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("token exchange failed (400)");
  expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Continue with SSO" })).toBeInTheDocument();
});

it("says when authentication is disabled, with Retry", async () => {
  mockFetch(() => jsonResponse({ mode: "disabled" }));
  renderLogin();
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Authentication is disabled. Configure OIDC.");
  expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Continue with SSO" })).not.toBeInTheDocument();
});

it("keeps the developer sign-in collapsed under a divider when SSO is available", async () => {
  mockFetch(() => jsonResponse({ ...OIDC, allow_static_fallback: true }));
  renderLogin();
  await screen.findByRole("button", { name: "Continue with SSO" });
  expect(screen.getByText("Developer sign-in")).toBeInTheDocument();
  const toggle = screen.getByRole("button", { name: /Sign in with a gateway token/ });
  expect(toggle).toHaveAttribute("aria-expanded", "false");
  await userEvent.click(toggle);
  expect(toggle).toHaveAttribute("aria-expanded", "true");
  expect(screen.getByPlaceholderText("GATEWAY_TOKEN")).toBeInTheDocument();
});

it("shows the token form open when static sign-in is the only way, and signs in", async () => {
  const onAuthed = vi.fn();
  const posts: string[] = [];
  mockFetch((url, init) => {
    if (url.includes("/admin/auth/session")) {
      posts.push(String(init?.body || ""));
      return jsonResponse({ roles: [], permissions: ["view"] });
    }
    return jsonResponse({ mode: "static" });
  });
  renderLogin(onAuthed);
  const field = await screen.findByPlaceholderText("GATEWAY_TOKEN");
  expect(screen.queryByRole("button", { name: "Continue with SSO" })).not.toBeInTheDocument();
  await userEvent.type(field, "dev-token");
  await userEvent.click(screen.getByRole("button", { name: "Enter console" }));
  await vi.waitFor(() => expect(onAuthed).toHaveBeenCalled());
  expect(posts[0]).toContain("dev-token");
  expect(window.location.hash).toBe("#/inbox");
});
