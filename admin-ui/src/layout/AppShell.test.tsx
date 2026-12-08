import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { jsonResponse, mockFetch, renderPage } from "../test/render";
import { AppShell, NAV_COLLAPSED_KEY } from "./AppShell";
import { publishInboxCount } from "./inboxCount";

const LABELS = ["Inbox", "Live", "Chat", "Programs", "Workflows", "Memory", "System"];

function installMediaQuery(phone: boolean) {
  Object.defineProperty(window, "matchMedia", {
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches: query.includes("max-width: 768px") ? phone : !phone,
      media: query,
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })),
  });
}

beforeEach(() => {
  localStorage.clear();
  publishInboxCount(null);
  mockFetch((url) => {
    if (url === "/admin/inbox") return jsonResponse({ items: [] });
    return jsonResponse({});
  });
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("AppShell on desktop", () => {
  beforeEach(() => installMediaQuery(false));

  it("renders one labeled navigation item per row and marks the current page", async () => {
    const onNavigate = vi.fn();
    renderPage(<AppShell active="programs" onNavigate={onNavigate}>content</AppShell>);
    const current = screen.getByRole("button", { name: "Programs" });
    expect(current).toHaveAttribute("aria-current", "page");
    await userEvent.click(screen.getByRole("button", { name: "Chat" }));
    expect(onNavigate).toHaveBeenCalledWith("chat");
  });

  it("keeps every entry, the account and sign out, without a menu button", () => {
    renderPage(<AppShell active="inbox" onNavigate={() => undefined}>content</AppShell>);
    const nav = screen.getByRole("navigation", { name: "Primary" });
    for (const label of LABELS) {
      expect(within(nav).getByRole("button", { name: label })).toBeVisible();
    }
    expect(screen.getByText("operator")).toBeVisible();
    expect(screen.getByRole("button", { name: "Sign out" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "Open menu" })).not.toBeInTheDocument();
  });

  it("collapses to an icon rail that keeps every name, and remembers it", async () => {
    const { unmount } = renderPage(<AppShell active="memory" onNavigate={() => undefined}>content</AppShell>);
    expect(screen.getByText("Collapse menu")).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "Collapse menu" }));

    const toggle = screen.getByRole("button", { name: "Expand menu" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByRole("complementary", { name: "Sidebar" })).toHaveClass("collapsed");
    const nav = screen.getByRole("navigation", { name: "Primary" });
    for (const label of LABELS) {
      const item = within(nav).getByRole("button", { name: label });
      expect(item).toHaveAttribute("title", label);
      expect(within(item).queryByText(label)).not.toBeInTheDocument();
    }
    expect(within(nav).getByRole("button", { name: "Memory" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("button", { name: "Sign out" })).toBeInTheDocument();
    expect(localStorage.getItem(NAV_COLLAPSED_KEY)).toBe("1");

    unmount();
    renderPage(<AppShell active="memory" onNavigate={() => undefined}>content</AppShell>);
    expect(screen.getByRole("button", { name: "Expand menu" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Expand menu" }));
    expect(screen.getByText("Collapse menu")).toBeVisible();
    expect(localStorage.getItem(NAV_COLLAPSED_KEY)).toBe("0");
  });

  it("still collapses when the browser blocks storage", async () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    renderPage(<AppShell active="inbox" onNavigate={() => undefined}>content</AppShell>);
    await userEvent.click(screen.getByRole("button", { name: "Collapse menu" }));
    expect(screen.getByRole("button", { name: "Expand menu" })).toBeInTheDocument();
  });

  it("shows the Inbox count, and a dot when collapsed", async () => {
    renderPage(<AppShell active="inbox" onNavigate={() => undefined}>content</AppShell>);
    act(() => publishInboxCount(3));
    const inbox = screen.getByRole("button", { name: "Inbox, 3 need you" });
    expect(within(inbox).getByText("3")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Collapse menu" }));
    const collapsed = screen.getByRole("button", { name: "Inbox, 3 need you" });
    expect(collapsed).toHaveAttribute("title", "Inbox, 3 need you");
    expect(collapsed.querySelector(".nav-dot")).toBeInTheDocument();
    expect(within(collapsed).queryByText("3")).not.toBeInTheDocument();
  });

  it("asks for the Inbox count itself when another page is open", async () => {
    mockFetch((url) => {
      if (url === "/admin/inbox") {
        return jsonResponse({
          items: [
            { type: "tool_approval", id: "a1", title: "deploy" },
            { type: "knowledge_note", id: "n1", title: "lesson" },
          ],
        });
      }
      return jsonResponse({});
    });
    renderPage(<AppShell active="live" onNavigate={() => undefined}>content</AppShell>);
    expect(await screen.findByRole("button", { name: "Inbox, 1 needs you" })).toBeInTheDocument();
  });
});

describe("AppShell on phone widths", () => {
  beforeEach(() => installMediaQuery(true));

  it("keeps navigation behind a labeled menu button until it is opened", () => {
    renderPage(<AppShell active="inbox" onNavigate={() => undefined}>content</AppShell>);

    expect(screen.queryByRole("navigation", { name: "Primary" })).not.toBeInTheDocument();
    const menu = screen.getByRole("button", { name: "Open menu" });
    expect(menu).toBeVisible();
    expect(menu).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByText("content")).toBeVisible();
    expect(screen.queryByRole("button", { name: /Collapse menu/ })).not.toBeInTheDocument();
  });

  it("opens a drawer with the same entries; Escape, the scrim and navigating close it", async () => {
    const onNavigate = vi.fn();
    renderPage(<AppShell active="inbox" onNavigate={onNavigate}>content</AppShell>);

    await userEvent.click(screen.getByRole("button", { name: "Open menu" }));

    const drawer = screen.getByRole("dialog", { name: "Menu" });
    const nav = within(drawer).getByRole("navigation", { name: "Primary" });
    for (const label of LABELS) {
      expect(within(nav).getByRole("button", { name: label })).toBeVisible();
    }
    // Focus moves into the drawer, onto the current page.
    expect(within(nav).getByRole("button", { name: "Inbox" })).toHaveFocus();
    expect(screen.getByRole("button", { name: "Open menu" })).toHaveAttribute("aria-expanded", "true");
    expect(within(drawer).getByRole("button", { name: "Sign out" })).toBeVisible();

    await userEvent.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Menu" })).not.toBeInTheDocument());
    // Focus goes back to the menu button.
    expect(screen.getByRole("button", { name: "Open menu" })).toHaveFocus();

    await userEvent.click(screen.getByRole("button", { name: "Open menu" }));
    await userEvent.click(screen.getByRole("button", { name: "Close menu" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Menu" })).not.toBeInTheDocument());

    await userEvent.click(screen.getByRole("button", { name: "Open menu" }));
    window.dispatchEvent(new HashChangeEvent("hashchange"));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Menu" })).not.toBeInTheDocument());

    await userEvent.click(screen.getByRole("button", { name: "Open menu" }));
    await userEvent.click(within(screen.getByRole("navigation", { name: "Primary" })).getByRole("button", { name: "Chat" }));

    expect(onNavigate).toHaveBeenCalledWith("chat");
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Menu" })).not.toBeInTheDocument());
  });

  it("keeps Tab inside the open drawer", async () => {
    renderPage(<AppShell active="system" onNavigate={() => undefined}>content</AppShell>);
    await userEvent.click(screen.getByRole("button", { name: "Open menu" }));
    const drawer = screen.getByRole("dialog", { name: "Menu" });
    within(drawer).getByRole("button", { name: "Sign out" }).focus();
    await userEvent.tab();
    expect(within(drawer).getByRole("button", { name: "Inbox" })).toHaveFocus();
    await userEvent.tab({ shift: true });
    expect(within(drawer).getByRole("button", { name: "Sign out" })).toHaveFocus();
  });
});
