import React, { useEffect, useRef, useState } from "react";
import { apiFetch } from "../api/client";
import type { InboxItem } from "../api/types";
import { clearSession, getRoles } from "../auth/session";
import { groupItems } from "../inbox/inboxModel";
import { inboxCountKnown, publishInboxCount, useInboxCount } from "./inboxCount";
import { useMediaQuery } from "./useMediaQuery";

export type NavKey = "inbox" | "live" | "chat" | "programs" | "workflows" | "memory" | "system";

const ICONS: Record<NavKey, string> = {
  inbox: "M22 12h-6l-2 3h-4l-2-3H2M5.5 5h13l3.5 7v6a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2v-6z",
  live: "M22 12h-4l-3 9L9 3l-3 9H2",
  chat: "M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z",
  programs: "M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z",
  workflows: "M6 3a3 3 0 1 1 0 6a3 3 0 1 1 0-6M18 15a3 3 0 1 1 0 6a3 3 0 1 1 0-6M6 9v3a3 3 0 0 0 3 3h6",
  memory: "M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8zM14 2v6h6M8 13h8M8 17h8",
  system:
    "M12 9a3 3 0 1 1 0 6a3 3 0 1 1 0-6M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M4.9 19.1L7 17M17 7l2.1-2.1",
};

export const NAV_ITEMS: { key: NavKey; label: string }[] = [
  { key: "inbox", label: "Inbox" },
  { key: "live", label: "Live" },
  { key: "chat", label: "Chat" },
  { key: "programs", label: "Programs" },
  { key: "workflows", label: "Workflows" },
  { key: "memory", label: "Memory" },
  { key: "system", label: "System" },
];

export const NAV_COLLAPSED_KEY = "ts-harness.nav-collapsed";

function readCollapsed(): boolean {
  try {
    return window.localStorage.getItem(NAV_COLLAPSED_KEY) === "1";
  } catch {
    return false;
  }
}

function writeCollapsed(value: boolean) {
  try {
    window.localStorage.setItem(NAV_COLLAPSED_KEY, value ? "1" : "0");
  } catch {
    /* no storage (private window, blocked site data): the choice lasts for this page only */
  }
}

function NavIcon({ d }: { d: string }) {
  return (
    <svg
      className="nav-icon"
      width="20"
      height="20"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      focusable="false"
      aria-hidden="true"
    >
      <path d={d} />
    </svg>
  );
}

/** Asks for the Inbox count once when the Inbox page (which publishes it) is not open. */
function useShellInboxCount(active: NavKey): number | null {
  const count = useInboxCount();
  useEffect(() => {
    if (active === "inbox" || inboxCountKnown()) return;
    let cancelled = false;
    apiFetch<{ items?: InboxItem[] }>("/admin/inbox")
      .then((data) => {
        if (!cancelled && Array.isArray(data?.items)) publishInboxCount(groupItems(data.items).now.length);
      })
      .catch(() => {
        /* the count is a convenience; the menu works without it */
      });
    return () => {
      cancelled = true;
    };
  }, [active]);
  return count;
}

export function AppShell({
  active,
  onNavigate,
  children,
}: {
  active: NavKey;
  onNavigate: (key: NavKey) => void;
  children: React.ReactNode;
}) {
  const roles = getRoles();
  const phone = useMediaQuery("(max-width: 768px)");
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [collapsed, setCollapsed] = useState(readCollapsed);
  const inboxCount = useShellInboxCount(active);
  const menuButtonRef = useRef<HTMLButtonElement>(null);
  const drawerRef = useRef<HTMLDivElement>(null);
  const wasOpen = useRef(false);

  const signOut = () => {
    clearSession();
    window.location.hash = "#/login";
    window.location.reload();
  };

  useEffect(() => {
    if (!phone) setDrawerOpen(false);
  }, [phone]);

  useEffect(() => {
    if (!drawerOpen) return;
    const close = () => setDrawerOpen(false);
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        close();
        return;
      }
      // Keep Tab inside the open drawer.
      if (event.key !== "Tab" || !drawerRef.current) return;
      const focusable = Array.from(
        drawerRef.current.querySelectorAll<HTMLElement>("button:not([disabled]), a[href]"),
      );
      if (!focusable.length) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("hashchange", close);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("hashchange", close);
    };
  }, [drawerOpen]);

  // Focus moves into the drawer when it opens and back to the menu button when it closes.
  useEffect(() => {
    if (drawerOpen) {
      wasOpen.current = true;
      const current = drawerRef.current?.querySelector<HTMLElement>('[aria-current="page"]');
      (current || drawerRef.current?.querySelector<HTMLElement>("button"))?.focus();
    } else if (wasOpen.current) {
      wasOpen.current = false;
      menuButtonRef.current?.focus();
    }
  }, [drawerOpen]);

  const toggleCollapsed = () => {
    setCollapsed((value) => {
      writeCollapsed(!value);
      return !value;
    });
  };

  const showLabels = phone || !collapsed;
  const countLabel = inboxCount ? `${inboxCount} ${inboxCount === 1 ? "needs" : "need"} you` : "";

  const navigation = (
    <nav className="app-nav" aria-label="Primary">
      {NAV_ITEMS.map(({ key, label }) => {
        const hasCount = key === "inbox" && !!inboxCount;
        const name = hasCount ? `${label}, ${countLabel}` : label;
        return (
          <button
            key={key}
            type="button"
            aria-current={active === key ? "page" : undefined}
            aria-label={hasCount ? name : showLabels ? undefined : label}
            title={showLabels ? undefined : name}
            className={active === key ? "active" : ""}
            onClick={() => {
              setDrawerOpen(false);
              onNavigate(key);
            }}
          >
            <NavIcon d={ICONS[key]} />
            {showLabels && <span className="nav-label">{label}</span>}
            {hasCount && showLabels && (
              <span className="nav-count" aria-hidden="true">
                {inboxCount}
              </span>
            )}
            {hasCount && !showLabels && <span className="nav-dot" aria-hidden="true" />}
          </button>
        );
      })}
    </nav>
  );

  const account = (
    <div className="operator-footer">
      <div className="account-row">
        <span className="account-avatar" aria-hidden="true">
          {(roles[0] || "operator").slice(0, 2).toUpperCase()}
        </span>
        {showLabels && <span className="operator-role">{roles.length ? roles.join(", ") : "operator"}</span>}
      </div>
      <button
        type="button"
        className="shell-quiet-button"
        onClick={signOut}
        aria-label={showLabels ? undefined : "Sign out"}
        title={showLabels ? undefined : "Sign out"}
      >
        <NavIcon d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9" />
        {showLabels && <span>Sign out</span>}
      </button>
    </div>
  );

  const brand = (
    <div className="app-brand">
      <span className="brand-mark" aria-hidden="true">
        TS
      </span>
      {showLabels && <span className="brand-name">TS Harness</span>}
    </div>
  );

  if (!phone) {
    const toggleLabel = collapsed ? "Expand menu" : "Collapse menu";
    return (
      <div className="app-shell">
        <aside className={`app-sidebar${collapsed ? " collapsed" : ""}`} aria-label="Sidebar">
          {brand}
          {navigation}
          <div className="sidebar-bottom">
            <button
              type="button"
              className="shell-quiet-button"
              aria-expanded={!collapsed}
              aria-label={toggleLabel}
              title={toggleLabel}
              onClick={toggleCollapsed}
            >
              <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <rect x="3" y="4" width="18" height="16" rx="2" />
                <path d="M9 4v16" />
                <path d={collapsed ? "M13 10l2 2-2 2" : "M16 10l-2 2 2 2"} />
              </svg>
              {!collapsed && <span>Collapse menu</span>}
            </button>
            {account}
          </div>
        </aside>
        <main className="app-main">{children}</main>
      </div>
    );
  }

  return (
    <div className="app-shell app-shell-compact">
      <header className="app-topbar">
        <button
          ref={menuButtonRef}
          type="button"
          className="menu-button"
          aria-label="Open menu"
          aria-expanded={drawerOpen}
          aria-controls="app-nav-drawer"
          onClick={() => setDrawerOpen((open) => !open)}
        >
          <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d="M4 6h16M4 12h16M4 18h16" />
          </svg>
          {inboxCount ? <span className="nav-dot menu-dot" aria-hidden="true" /> : null}
        </button>
        {brand}
      </header>
      {drawerOpen && (
        <div className="drawer-layer">
          <div
            ref={drawerRef}
            className="app-sidebar nav-drawer"
            id="app-nav-drawer"
            role="dialog"
            aria-modal="true"
            aria-label="Menu"
          >
            {brand}
            {navigation}
            <div className="sidebar-bottom">{account}</div>
          </div>
          <button
            type="button"
            className="drawer-backdrop"
            aria-label="Close menu"
            tabIndex={-1}
            onClick={() => setDrawerOpen(false)}
          />
        </div>
      )}
      <main className="app-main">{children}</main>
    </div>
  );
}
