import { screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ChatPage } from "../chat/ChatPage";
import { InboxPage } from "../inbox/InboxPage";
import { MemoryPage } from "../knowledge/MemoryPage";
import { LivePage } from "../live/LivePage";
import { ProgramsPage } from "../programs/ProgramsPage";
import { jsonResponse, mockFetch, renderPage } from "../test/render";
import { WorkflowLibrary } from "../workflows/WorkflowLibrary";
import { Button } from "./Button";
import { EmptyPanel } from "./EmptyPanel";
import { LoadingState, SkeletonRows } from "./LoadingState";

afterEach(() => vi.restoreAllMocks());

/** Signed in, but every data call stays pending, so pages sit in their loading state. */
function holdDataCalls() {
  Object.defineProperty(window, "matchMedia", {
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })),
  });
  mockFetch((url) => {
    if (url.includes("/admin/auth/")) {
      return jsonResponse({ mode: "static", authenticated: true, roles: ["admin"], permissions: ["view"] });
    }
    return new Promise<Response>(() => {});
  });
}

/** The polite live region a loading piece renders, found by its label. */
async function findBusyRegion(label: string) {
  const text = await screen.findByText(label);
  const region = text.closest('[role="status"]');
  expect(region).not.toBeNull();
  expect(region).toHaveAttribute("aria-busy", "true");
  expect(region).toHaveAttribute("aria-live", "polite");
  return region as HTMLElement;
}

describe("shared loading and empty pieces", () => {
  it("LoadingState is a polite busy status with a visible label and a spinner", async () => {
    renderPage(<LoadingState label="Loading programs" size="page" />);
    const region = await findBusyRegion("Loading programs");
    expect(region).toHaveAttribute("data-loading-state", "page");
    expect(screen.getByRole("progressbar")).toBeInTheDocument();
  });

  it("LoadingState inline sits in a line of text", async () => {
    renderPage(<LoadingState label="Loading time split" size="inline" />);
    const region = await findBusyRegion("Loading time split");
    expect(region.tagName).toBe("SPAN");
  });

  it("SkeletonRows announces its label and hides the placeholder rows", async () => {
    const { container } = renderPage(<SkeletonRows label="Loading sessions" rows={4} />);
    const region = await findBusyRegion("Loading sessions");
    expect(region).toHaveAttribute("data-loading-state", "rows");
    expect(container.querySelectorAll('[aria-hidden="true"]').length).toBeGreaterThanOrEqual(4);
  });

  it("EmptyPanel shows a title, one line and an optional action", () => {
    renderPage(
      <EmptyPanel title="No delivery programs" description="Start one from Chat." action={<Button>Open Chat</Button>} />,
    );
    expect(screen.getByRole("heading", { name: "No delivery programs" })).toBeInTheDocument();
    expect(screen.getByText("Start one from Chat.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Open Chat" })).toBeInTheDocument();
  });
});

describe("pages show a loading state while their data loads", () => {
  it("Inbox: list and the selected item", async () => {
    holdDataCalls();
    renderPage(<InboxPage selectedType="workflow_gate" selectedId="task-1" onSelect={() => undefined} />);
    await findBusyRegion("Loading inbox");
    await findBusyRegion("Loading item");
  });

  it.each([
    ["now", "Loading live work"],
    ["files", "Loading file changes"],
    ["history", "Loading history"],
    ["metrics", "Loading metrics"],
  ] as const)("Live %s tab", async (tab, label) => {
    holdDataCalls();
    renderPage(<LivePage tab={tab} />);
    await findBusyRegion(label);
  });

  it("Chat: session list and transcript", async () => {
    holdDataCalls();
    renderPage(<ChatPage sessionId="sess-1" onSelectSession={() => undefined} />);
    await findBusyRegion("Loading conversations");
    await findBusyRegion("Loading conversation");
    expect(screen.queryByText("No conversation history")).not.toBeInTheDocument();
  });

  it("Programs: list and detail", async () => {
    holdDataCalls();
    renderPage(<ProgramsPage programId="prog-1" onSelect={() => undefined} />);
    await findBusyRegion("Loading programs");
    await findBusyRegion("Loading program");
    expect(screen.queryByText("No delivery programs")).not.toBeInTheDocument();
  });

  it("Memory: list and detail", async () => {
    holdDataCalls();
    // At phone width the list comes first and a picked note opens on its own.
    const { rerender } = renderPage(<MemoryPage onSelect={() => undefined} />);
    await findBusyRegion("Loading notes");
    rerender(<MemoryPage noteId="note-1" onSelect={() => undefined} />);
    await findBusyRegion("Loading note");
  });

  it("Workflows: definition list", async () => {
    holdDataCalls();
    renderPage(
      <WorkflowLibrary selected={{ kind: "library" }} onNew={() => undefined} onSelect={() => undefined} onClone={() => undefined} />,
    );
    await findBusyRegion("Loading workflows");
  });
});
