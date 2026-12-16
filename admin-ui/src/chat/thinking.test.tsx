import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { jsonResponse, mockFetch, renderPage } from "../test/render";
import { AppTheme } from "../theme/AppTheme";
import { ChatPage } from "./ChatPage";
import { TranscriptView } from "./TranscriptView";

/** A response the test answers when it chooses, so the thread stays mid-send. */
function deferred() {
  let resolve!: (response: Response) => void;
  const promise = new Promise<Response>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

function thinkingStatus(container: HTMLElement) {
  const row = container.querySelector(".chat-thinking");
  return row ? within(row as HTMLElement).getByRole("status") : null;
}

beforeEach(() => {
  Object.defineProperty(window, "matchMedia", {
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches: true,
      media: query,
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })),
  });
});

afterEach(() => {
  vi.useRealTimers();
});

it("shows your message and a thinking row at once, then the reply replaces the row", async () => {
  const reply = deferred();
  mockFetch((url) => {
    if (url === "/session/message") return reply.promise;
    if (url.includes("/messages"))
      return jsonResponse({
        messages: [
          { role: "user", content: "Show blocked work" },
          { role: "assistant", content: "Two tasks are blocked." },
        ],
      });
    return jsonResponse({ sessions: [] });
  });
  const { container } = renderPage(<ChatPage onSelectSession={() => undefined} />);
  await userEvent.type(screen.getByLabelText("Message"), "Show blocked work");
  await userEvent.click(screen.getByRole("button", { name: "Send" }));

  // Before the server answers: the bubble, the thinking row, and a disabled "Sending…" button.
  expect(container.querySelector(".chat-msg-user")).toHaveTextContent("Show blocked work");
  const status = thinkingStatus(container);
  expect(status).toHaveTextContent("Thinking…");
  expect(status).toHaveAttribute("aria-live", "polite");
  expect(container.querySelector(".chat-thinking [data-typing-dots]")).toHaveAttribute("aria-hidden", "true");
  const sending = screen.getByRole("button", { name: "Sending…" });
  expect(sending).toHaveAttribute("aria-disabled", "true");

  reply.resolve(jsonResponse({ status: "ok", session_id: "session-1", output: { summary: "Two tasks are blocked." } }));
  expect(await screen.findByText("Two tasks are blocked.")).toBeInTheDocument();
  await waitFor(() => expect(container.querySelector(".chat-thinking")).not.toBeInTheDocument());
  expect(screen.getByRole("button", { name: "Send" })).toBeEnabled();
  expect(container.querySelectorAll(".chat-msg-user")).toHaveLength(1);
});

it("says what the assistant is doing from its latest tool call", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
  const reply = deferred();
  let sent = false;
  mockFetch((url) => {
    if (url === "/session/message") {
      sent = true;
      return reply.promise;
    }
    if (url.includes("/messages")) {
      const history = [
        { role: "user", content: "Hello" },
        { role: "assistant", content: "Hi, how can I help?" },
      ];
      if (!sent) return jsonResponse({ messages: history });
      // The turn so far, as the server stores it while the assistant works.
      return jsonResponse({
        messages: [
          ...history,
          { role: "user", content: "Where is PROJ-12?" },
          {
            role: "assistant",
            content: "",
            tool_calls: [{ id: "c1", function: { name: "program_status", arguments: '{"ticket_key":"PROJ-12"}' } }],
          },
        ],
      });
    }
    return jsonResponse({ sessions: [{ session_id: "session-1", first_message: "Hello" }] });
  });
  const { container } = renderPage(<ChatPage sessionId="session-1" onSelectSession={() => undefined} />);
  expect(await screen.findByText("Hi, how can I help?")).toBeInTheDocument();
  await user.type(screen.getByLabelText("Message"), "Where is PROJ-12?");
  await user.click(screen.getByRole("button", { name: "Send" }));
  expect(thinkingStatus(container)).toHaveTextContent("Thinking…");

  await act(async () => {
    await vi.advanceTimersByTimeAsync(5000);
  });
  await waitFor(() => expect(thinkingStatus(container)).toHaveTextContent("Checking a program · PROJ-12…"));
  // The message you sent shows once, now from the server.
  expect(screen.getAllByText("Where is PROJ-12?")).toHaveLength(1);

  reply.resolve(jsonResponse({ status: "ok", session_id: "session-1", output: { summary: "It is in review." } }));
  await waitFor(() => expect(container.querySelector(".chat-thinking")).not.toBeInTheDocument());
});

it("keeps the message you sent through a reload and never shows it twice", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
  const reply = deferred();
  let answered = false;
  const history = [
    { role: "user", content: "Status of org/web?" },
    { role: "assistant", content: "Green." },
  ];
  mockFetch((url) => {
    if (url === "/session/message") return reply.promise;
    if (url.includes("/messages")) {
      return jsonResponse({
        messages: answered
          ? [...history, { role: "user", content: "Status of org/web?" }, { role: "assistant", content: "Still green." }]
          : history,
      });
    }
    return jsonResponse({ sessions: [{ session_id: "session-1", first_message: "Status of org/web?" }] });
  });
  const { container } = renderPage(<ChatPage sessionId="session-1" onSelectSession={() => undefined} />);
  expect(await screen.findByText("Green.")).toBeInTheDocument();
  // The same words as an earlier message: the earlier one must not stand in for the new one.
  await user.type(screen.getByLabelText("Message"), "Status of org/web?");
  await user.click(screen.getByRole("button", { name: "Send" }));
  expect(container.querySelectorAll(".chat-msg-user")).toHaveLength(2);

  // A reload while the answer is pending does not drop the message you just sent.
  await act(async () => {
    await vi.advanceTimersByTimeAsync(5000);
  });
  expect(container.querySelectorAll(".chat-msg-user")).toHaveLength(2);

  answered = true;
  reply.resolve(jsonResponse({ status: "ok", session_id: "session-1", output: { summary: "Still green." } }));
  expect(await screen.findByText("Still green.")).toBeInTheDocument();
  await waitFor(() => expect(container.querySelector(".chat-thinking")).not.toBeInTheDocument());
  await act(async () => {
    await vi.advanceTimersByTimeAsync(5000);
  });
  expect(container.querySelectorAll(".chat-msg-user")).toHaveLength(2);
  expect(container.querySelectorAll(".chat-msg-assistant")).toHaveLength(2);
  expect(screen.getAllByText("Still green.")).toHaveLength(1);
});

it("adds the time taken once the wait passes 15 seconds", () => {
  vi.useFakeTimers();
  const { container } = render(<TranscriptView entries={[]} working />, { wrapper: AppTheme });
  const label = () => container.querySelector("[data-thinking-label]");
  expect(label()).toHaveTextContent(/^Thinking…$/);
  act(() => {
    vi.advanceTimersByTime(14_000);
  });
  expect(label()).toHaveTextContent(/^Thinking…$/);
  act(() => {
    vi.advanceTimersByTime(6_000);
  });
  expect(label()).toHaveTextContent("Thinking… 20 s");
  // The live region keeps the phrase alone, so screen readers are not told every second.
  expect(thinkingStatus(container)).toHaveTextContent(/^Thinking…$/);
});

it("shows the phrase it is given and nothing when not working", () => {
  const { container, rerender } = render(<TranscriptView entries={[]} working workingWords="Searching memory" />, {
    wrapper: AppTheme,
  });
  expect(thinkingStatus(container)).toHaveTextContent("Searching memory…");
  rerender(<TranscriptView entries={[]} working={false} workingWords="Searching memory" />);
  expect(container.querySelector(".chat-thinking")).not.toBeInTheDocument();
});
