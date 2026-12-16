import React, { useEffect, useState } from "react";
import { Button as AstryxButton } from "@astryxdesign/core/Button";
import { Collapsible } from "@astryxdesign/core/Collapsible";
import { Divider } from "@astryxdesign/core/Divider";
import { Text } from "@astryxdesign/core/Text";
import { TextInput } from "@astryxdesign/core/TextInput";
import { VStack } from "@astryxdesign/core/VStack";
import { apiFetch } from "../api/client";
import type { AuthConfig } from "../api/types";
import { ErrorBanner } from "../components/ErrorBanner";
import { LoadingState } from "../components/LoadingState";
import { AuthLayout } from "./AuthLayout";
import {
  createPkce,
  oidcTokenExchangeBody,
  sessionToken,
  setPermissions,
  setRoles,
  takePkceVerifier,
} from "./session";

type AuthConfigExt = AuthConfig & {
  allow_static_fallback?: boolean;
  error?: string;
};

/** A sign-in problem and what Retry does about it (nothing to retry for a wrong token). */
interface SignInError {
  message: string;
  retry?: "config" | "sso";
}

function errorText(e: unknown): string {
  if (e instanceof Error) return e.message;
  return String((e as { message?: unknown })?.message || e);
}

export function LoginPage({ onAuthed }: { onAuthed: () => void }) {
  const [config, setConfig] = useState<AuthConfigExt | null>(null);
  const [token, setToken] = useState("");
  const [error, setError] = useState<SignInError | null>(null);
  const [busy, setBusy] = useState(false);

  function loadConfig() {
    setError(null);
    apiFetch<AuthConfigExt>("/admin/auth/config")
      .then(setConfig)
      .catch((e) => setError({ message: errorText(e), retry: "config" }));
  }

  useEffect(() => {
    loadConfig();
  }, []);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const code = params.get("code");
    if (!code || !config || config.mode !== "oidc") return;
    const verifier = takePkceVerifier();
    if (!verifier || !config.token_endpoint || !config.client_id) return;
    setBusy(true);
    const body = oidcTokenExchangeBody({
      code,
      redirectUri: window.location.origin + window.location.pathname,
      clientId: config.client_id,
      codeVerifier: verifier,
      audience: config.audience ?? undefined,
    });
    fetch(config.token_endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body,
    })
      .then(async (r) => {
        if (!r.ok) throw new Error(`token exchange failed (${r.status})`);
        return r.json();
      })
      .then(async (data) => {
        const access = sessionToken(config.token_type, data);
        if (!access) {
          throw new Error(config.token_type === "id" ? "no id_token in response" : "no access_token in response");
        }
        await establishSession(access);
        window.history.replaceState({}, "", window.location.pathname + "#/inbox");
        onAuthed();
      })
      .catch((e) => setError({ message: errorText(e), retry: "sso" }))
      .finally(() => setBusy(false));
  }, [config, onAuthed]);

  async function startOidc() {
    setError(null);
    if (!config?.authorization_endpoint || !config.client_id) {
      setError({ message: "OIDC is not fully configured (client_id / authorization_endpoint)", retry: "config" });
      return;
    }
    // The button shows "Signing in…" until the browser leaves for the identity provider.
    setBusy(true);
    try {
      const { challenge } = await createPkce();
      const url = new URL(config.authorization_endpoint);
      url.searchParams.set("response_type", "code");
      url.searchParams.set("client_id", config.client_id);
      url.searchParams.set("redirect_uri", window.location.origin + window.location.pathname);
      url.searchParams.set("scope", (config.scopes || ["openid"]).join(" "));
      url.searchParams.set("code_challenge", challenge);
      url.searchParams.set("code_challenge_method", "S256");
      if (config.audience) url.searchParams.set("audience", config.audience);
      window.location.href = url.toString();
    } catch (e) {
      setBusy(false);
      setError({ message: errorText(e), retry: "sso" });
    }
  }

  async function establishSession(accessToken: string) {
    const session = await apiFetch<{ roles?: string[]; permissions?: string[] }>(
      "/admin/auth/session",
      { method: "POST", body: JSON.stringify({ access_token: accessToken }) }
    );
    localStorage.removeItem("ec_admin_token");
    setRoles(session.roles || []);
    setPermissions(session.permissions || []);
  }

  async function submitStatic(e: React.FormEvent) {
    e.preventDefault();
    if (!token.trim()) {
      setError({ message: "Token required" });
      return;
    }
    setError(null);
    setBusy(true);
    try {
      await establishSession(token.trim());
      window.history.replaceState({}, "", window.location.pathname + "#/inbox");
      onAuthed();
    } catch (err) {
      setError({ message: errorText(err) });
    } finally {
      setBusy(false);
    }
  }

  function retry() {
    if (error?.retry === "sso") void startOidc();
    else loadConfig();
  }

  const sso = config?.mode === "oidc";
  const showStatic = config?.mode === "static" || (sso && Boolean(config?.allow_static_fallback));

  const staticForm = (
    <VStack
      as="form"
      gap={3}
      hAlign="stretch"
      paddingBlockStart={sso ? 3 : 0}
      onSubmit={submitStatic}
      aria-label="Developer sign-in"
    >
      <TextInput
        type="password"
        label={sso ? "Dev fallback: gateway bearer token" : "Gateway bearer token (local/dev)"}
        value={token}
        onChange={(value) => setToken(value)}
        placeholder="GATEWAY_TOKEN"
        autoComplete="off"
      />
      <AstryxButton
        type="submit"
        variant={sso ? "secondary" : "primary"}
        size="lg"
        width="100%"
        label="Enter console"
        isLoading={busy && !sso}
      />
    </VStack>
  );

  return (
    <AuthLayout>
      {!config && !error && <LoadingState label="Loading sign-in options" />}
      {error && <ErrorBanner message={error.message} onRetry={error.retry ? retry : undefined} />}
      {config?.mode === "disabled" && (
        <ErrorBanner message={config.error || "Authentication is disabled. Configure OIDC."} onRetry={loadConfig} />
      )}
      {sso && (
        <AstryxButton
          type="button"
          variant="primary"
          size="lg"
          width="100%"
          label={busy ? "Signing in…" : "Continue with SSO"}
          isLoading={busy}
          onClick={() => void startOidc()}
        />
      )}
      {showStatic && sso && (
        <VStack gap={3} hAlign="stretch">
          <Divider label="Developer sign-in" />
          <Collapsible defaultIsOpen={false} trigger={<Text type="supporting">Sign in with a gateway token</Text>}>
            {staticForm}
          </Collapsible>
        </VStack>
      )}
      {showStatic && !sso && staticForm}
    </AuthLayout>
  );
}
