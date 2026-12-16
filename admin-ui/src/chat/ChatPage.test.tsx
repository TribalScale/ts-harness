import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { beforeEach, expect, it, vi } from "vitest";
import { jsonResponse, mockFetch, renderPage } from "../test/render";
import { ChatPage } from "./ChatPage";
import { getAlert, findAlert } from "../test/alerts";

function installMobileMediaQuery() {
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
}

const THREADS = [
  { session_id: "session-alpha", agent_id: "alpha-agent", first_message: "Alpha question" },
  { session_id: "session-beta", agent_id: "beta-agent", first_message: "Beta question" },
];

function StatefulChat({
  initialSessionId = "",
}: {
  initialSessionId?: string;
}) {
  const [sessionId, setSessionId] = useState(initialSessionId);
  return <ChatPage sessionId={sessionId} onSelectSession={setSessionId} />;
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

it("sends text and renders output.summary", async () => {
  let transcriptReloaded = false;
  const fetchMock = mockFetch((url, init) => {
    if (url.includes("/messages")) {
      transcriptReloaded = true;
      return jsonResponse({
        messages: [
          { role: "user", content: "Show blocked work" },
          { role: "assistant", content: "Two tasks are blocked." },
        ],
      });
    }
    if (url.startsWith("/admin/sessions"))
      return jsonResponse({ sessions: [] });
    if (url === "/session/message") {
      expect(JSON.parse(String(init?.body))).toMatchObject({
        text: "Show blocked work",
        channel: "web",
        source: "web",
      });
      return jsonResponse({
        status: "ok",
        session_id: "session-1",
        output: { summary: "Two tasks are blocked." },
      });
    }
    throw new Error(`Unexpected URL ${url}`);
  });
  renderPage(<ChatPage onSelectSession={() => undefined} />);
  await userEvent.type(screen.getByLabelText("Message"), "Show blocked work");
  await userEvent.click(screen.getByRole("button", { name: "Send" }));
  expect(await screen.findByText("Two tasks are blocked.")).toBeInTheDocument();
  await waitFor(() => expect(transcriptReloaded).toBe(true));
  fetchMock.mockRestore();
});

it("sends the project picked in the chat box", async () => {
  const sent: Record<string, unknown>[] = [];
  const fetchMock = mockFetch((url, init) => {
    if (url === "/admin/projects") {
      return jsonResponse({
        projects: [{ key: "ACME", name: "Acme Scheduler" }],
      });
    }
    if (url.includes("/messages")) return jsonResponse({ messages: [] });
    if (url.startsWith("/admin/sessions"))
      return jsonResponse({ sessions: [] });
    if (url === "/session/message") {
      sent.push(JSON.parse(String(init?.body)));
      return jsonResponse({
        status: "ok",
        session_id: "session-1",
        output: { summary: "Proposed." },
      });
    }
    throw new Error(`Unexpected URL ${url}`);
  });
  renderPage(<ChatPage onSelectSession={() => undefined} />);
  const picker = await screen.findByLabelText("Project");
  expect(
    await screen.findByRole("option", { name: "Acme Scheduler (ACME)" }),
  ).toBeInTheDocument();
  await userEvent.selectOptions(picker, "ACME");
  await userEvent.type(
    screen.getByLabelText("Message"),
    "Create a PRD for the scheduler",
  );
  await userEvent.click(screen.getByRole("button", { name: "Send" }));
  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0]).toMatchObject({
    text: "Create a PRD for the scheduler",
    project_key: "ACME",
  });
  fetchMock.mockRestore();
});

it("shows working while a program status still means work is in progress", async () => {
  mockFetch((url) => {
    if (url.includes("/messages")) {
      return jsonResponse({
        program_id: "program-1",
        messages: [{ role: "assistant", content: "Drafting the PRD." }],
      });
    }
    if (url.includes("/admin/programs/program-1/status")) {
      return jsonResponse({ status: "pending" });
    }
    return jsonResponse({ sessions: THREADS });
  });

  renderPage(
    <ChatPage sessionId="session-1" onSelectSession={() => undefined} />,
  );
  expect(await screen.findByText("Starting a program…", { selector: "[data-thinking-label]" })).toBeInTheDocument();
});

it("stays quiet when the program is waiting or finished", async () => {
  const fetchMock = mockFetch((url) => {
    if (url.includes("/messages")) {
      return jsonResponse({
        program_id: "program-1",
        messages: [{ role: "assistant", content: "Drafting the PRD." }],
      });
    }
    if (url.includes("/admin/programs/program-1/status")) {
      return jsonResponse({ status: "blocked" });
    }
    return jsonResponse({ sessions: THREADS });
  });

  renderPage(
    <ChatPage sessionId="session-1" onSelectSession={() => undefined} />,
  );
  expect(await screen.findByText("Drafting the PRD.")).toBeInTheDocument();
  await waitFor(() =>
    expect(
      fetchMock.mock.calls.some((call) => String(call[0]).includes("/status")),
    ).toBe(true),
  );
  expect(screen.queryByText(/Thinking…|Starting a program…/)).not.toBeInTheDocument();
});

it("shows an intentional start state", async () => {
  mockFetch(() => jsonResponse({ sessions: [] }));
  renderPage(<ChatPage onSelectSession={() => undefined} />);
  expect(await screen.findByText("Start a conversation")).toBeInTheDocument();
});

it("applies prefill from the Learn a skill button", async () => {
  mockFetch((url) => {
    if (url.startsWith("/admin/sessions"))
      return jsonResponse({ sessions: [] });
    throw new Error(`Unexpected URL ${url}`);
  });
  renderPage(<ChatPage prefill="/learn " onSelectSession={() => undefined} />);
  expect(screen.getByLabelText("Message")).toHaveValue("/learn ");
});

it("omits messages without displayable content", async () => {
  mockFetch((url) =>
    url.includes("/messages")
      ? jsonResponse({ messages: [{ role: "assistant", content: "" }] })
      : jsonResponse({ sessions: [] }),
  );
  renderPage(
    <ChatPage sessionId="session-1" onSelectSession={() => undefined} />,
  );
  await screen.findByLabelText("Message");
  expect(screen.queryByTestId("empty-message")).not.toBeInTheDocument();
});

it("restores the draft after send fails", async () => {
  mockFetch((url) =>
    url === "/session/message"
      ? jsonResponse({ error: "provider unavailable" }, 500)
      : jsonResponse({ sessions: [] }),
  );
  renderPage(<ChatPage onSelectSession={() => undefined} />);
  await userEvent.type(screen.getByLabelText("Message"), "retry me");
  await userEvent.click(screen.getByRole("button", { name: "Send" }));
  expect(await screen.findByDisplayValue("retry me")).toBeInTheDocument();
  expect(getAlert()).toHaveTextContent("provider unavailable");
});

it("keeps optimistic messages when the reloaded transcript is empty", async () => {
  let transcriptReloaded = false;
  mockFetch((url) => {
    if (url.includes("/messages")) {
      transcriptReloaded = true;
      return jsonResponse({ messages: [] });
    }
    if (url.startsWith("/admin/sessions"))
      return jsonResponse({ sessions: [] });
    if (url === "/session/message") {
      return jsonResponse({
        status: "ok",
        session_id: "session-1",
        output: { summary: "Two tasks are blocked." },
      });
    }
    throw new Error(`Unexpected URL ${url}`);
  });

  const { container } = renderPage(
    <ChatPage onSelectSession={() => undefined} />,
  );
  await userEvent.type(
    screen.getByLabelText("Message"),
    "Check the release gate",
  );
  await userEvent.click(screen.getByRole("button", { name: "Send" }));

  expect(await screen.findByText("Two tasks are blocked.")).toBeInTheDocument();
  await waitFor(() => expect(transcriptReloaded).toBe(true));
  await waitFor(() =>
    expect(container.querySelectorAll(".chat-msg")).toHaveLength(2),
  );
  expect(container.querySelector(".chat-msg-user")).toHaveTextContent(
    "Check the release gate",
  );
});

it("replaces the failed bubble instead of duplicating it when resending", async () => {
  let failSend = true;
  mockFetch((url) => {
    if (url === "/session/message") {
      return failSend
        ? jsonResponse({ error: "provider unavailable" }, 500)
        : jsonResponse({
            status: "ok",
            session_id: "session-1",
            output: { summary: "Recovered." },
          });
    }
    if (url.includes("/messages")) return jsonResponse({ messages: [] });
    return jsonResponse({ sessions: [] });
  });

  const { container } = renderPage(
    <ChatPage onSelectSession={() => undefined} />,
  );
  await userEvent.type(screen.getByLabelText("Message"), "retry me");
  await userEvent.click(screen.getByRole("button", { name: "Send" }));

  expect(await screen.findByDisplayValue("retry me")).toBeInTheDocument();
  expect(container.querySelectorAll(".chat-msg-failed")).toHaveLength(1);

  failSend = false;
  await userEvent.click(screen.getByRole("button", { name: "Send" }));

  expect(await screen.findByText("Recovered.")).toBeInTheDocument();
  await waitFor(() =>
    expect(container.querySelectorAll(".chat-msg-failed")).toHaveLength(0),
  );
  expect(container.querySelectorAll(".chat-msg-user")).toHaveLength(1);
});

it("hides tool payloads and system events from the thread", async () => {
  mockFetch((url) =>
    url.includes("/messages")
      ? jsonResponse({
          messages: [
            { role: "assistant", content: "Here is the delivery status." },
            {
              role: "tool",
              name: "program_status",
              content: '{"resolved_config":{"big":true}}',
            },
            { role: "system", content: "session metadata" },
          ],
        })
      : jsonResponse({ sessions: [] }),
  );

  const { container } = renderPage(
    <ChatPage sessionId="session-1" onSelectSession={() => undefined} />,
  );

  expect(
    await screen.findByText("Here is the delivery status."),
  ).toBeInTheDocument();
  expect(screen.queryByText(/resolved_config/)).not.toBeInTheDocument();
  expect(screen.queryByText("session metadata")).not.toBeInTheDocument();
  expect(container.querySelectorAll(".chat-activity")).toHaveLength(0);
  expect(container.querySelectorAll(".chat-msg-assistant")).toHaveLength(1);
});

it("rejects a whitespace-only send", async () => {
  const fetchMock = mockFetch(() => jsonResponse({ sessions: [] }));
  renderPage(<ChatPage onSelectSession={() => undefined} />);
  const box = await screen.findByLabelText("Message");
  await userEvent.type(box, "   ");
  await userEvent.keyboard("{Enter}");
  expect(await findAlert()).toHaveTextContent(
    "Enter a message or attach a file.",
  );
  expect(box).toHaveValue("   ");
  expect(
    fetchMock.mock.calls.some((call) =>
      String(call[0]).includes("/session/message"),
    ),
  ).toBe(false);
});

it("keeps the start state outside the transcript live region", async () => {
  mockFetch(() => jsonResponse({ sessions: [] }));
  const { container } = renderPage(
    <ChatPage onSelectSession={() => undefined} />,
  );

  const start = await screen.findByText("Start a conversation");
  expect(container.querySelector(".chat-thread")?.contains(start)).toBe(false);
});

it("clears the previous thread when switching to a session with an empty transcript", async () => {
  mockFetch((url) => {
    if (url.includes("/session-alpha/messages")) {
      return jsonResponse({
        messages: [
          { role: "user", content: "Older question" },
          { role: "assistant", content: "Older answer" },
        ],
      });
    }
    if (url.includes("/session-beta/messages"))
      return jsonResponse({ messages: [] });
    if (url.startsWith("/admin/sessions"))
      return jsonResponse({ sessions: THREADS });
    throw new Error(`Unexpected URL ${url}`);
  });

  const { container } = renderPage(
    <StatefulChat initialSessionId="session-alpha" />,
  );

  expect(await screen.findByText("Older answer")).toBeInTheDocument();

  await userEvent.click(
    await screen.findByRole("button", { name: /Beta question/ }),
  );

  await waitFor(() =>
    expect(container.querySelectorAll(".chat-msg")).toHaveLength(0),
  );
  expect(screen.queryByText("Older answer")).not.toBeInTheDocument();
  expect(screen.queryByText("Older question")).not.toBeInTheDocument();
});

it("ignores a stale transcript response that resolves after the session changed", async () => {
  let resolveAlpha: (value: Response) => void = () => undefined;
  const alphaPending = new Promise<Response>((resolve) => {
    resolveAlpha = resolve;
  });
  mockFetch((url) => {
    if (url.includes("/session-alpha/messages")) return alphaPending;
    if (url.includes("/session-beta/messages")) {
      return jsonResponse({
        messages: [{ role: "assistant", content: "Beta answer" }],
      });
    }
    if (url.startsWith("/admin/sessions"))
      return jsonResponse({ sessions: THREADS });
    throw new Error(`Unexpected URL ${url}`);
  });

  renderPage(<StatefulChat initialSessionId="session-alpha" />);

  await userEvent.click(
    await screen.findByRole("button", { name: /Beta question/ }),
  );
  expect(await screen.findByText("Beta answer")).toBeInTheDocument();

  await act(async () => {
    resolveAlpha(
      jsonResponse({
        messages: [{ role: "assistant", content: "Alpha answer" }],
      }),
    );
    await new Promise((resolve) => setTimeout(resolve, 0));
  });

  expect(screen.queryByText("Alpha answer")).not.toBeInTheDocument();
  expect(screen.getByText("Beta answer")).toBeInTheDocument();
});

it("keeps a typed draft when going back to the list and returning", async () => {
  installMobileMediaQuery();
  mockFetch(() => jsonResponse({ sessions: [] }));
  renderPage(<ChatPage onSelectSession={() => undefined} />);

  await userEvent.click(await screen.findByRole("button", { name: "New chat" }));
  await userEvent.type(
    screen.getByLabelText("Message"),
    "half written thought",
  );
  await userEvent.click(screen.getByRole("button", { name: "Back" }));
  expect(document.querySelector(".split-detail")?.hasAttribute("hidden")).toBe(
    true,
  );
  expect(document.querySelector(".split-list")?.hasAttribute("hidden")).toBe(
    false,
  );

  await userEvent.click(screen.getByRole("button", { name: "New chat" }));
  expect(document.querySelector(".split-detail")?.hasAttribute("hidden")).toBe(
    false,
  );
  expect(screen.getByLabelText("Message")).toHaveValue("half written thought");
});

it("keeps a sample prompt when going back to the list and returning", async () => {
  installMobileMediaQuery();
  mockFetch(() => jsonResponse({ sessions: [] }));
  renderPage(<ChatPage onSelectSession={() => undefined} />);

  await userEvent.click(await screen.findByRole("button", { name: "New chat" }));
  await userEvent.click(
    screen.getByRole("button", { name: "Show blocked work" }),
  );
  expect(screen.getByLabelText("Message")).toHaveValue("Show blocked work");

  await userEvent.click(screen.getByRole("button", { name: "Back" }));
  await userEvent.click(screen.getByRole("button", { name: "New chat" }));
  expect(screen.getByLabelText("Message")).toHaveValue("Show blocked work");
});

it("shows the list first on a narrow screen, then the conversation with Back", async () => {
  installMobileMediaQuery();
  mockFetch((url) => {
    if (url.includes("/messages"))
      return jsonResponse({ messages: [{ role: "assistant", content: "Beta answer" }] });
    return jsonResponse({ sessions: THREADS });
  });
  renderPage(<StatefulChat />);
  expect(document.querySelector(".split-detail")?.hasAttribute("hidden")).toBe(true);
  expect(screen.queryByRole("button", { name: "Back" })).not.toBeInTheDocument();

  await userEvent.click(await screen.findByRole("button", { name: /Beta question/ }));
  expect(await screen.findByText("Beta answer")).toBeInTheDocument();
  expect(document.querySelector(".split-list")?.hasAttribute("hidden")).toBe(true);
  expect(screen.getByRole("heading", { name: "Beta question" })).toBeInTheDocument();

  await userEvent.click(screen.getByRole("button", { name: "Back" }));
  expect(document.querySelector(".split-list")?.hasAttribute("hidden")).toBe(false);
  expect(document.querySelector(".split-detail")?.hasAttribute("hidden")).toBe(true);
});

it("opens straight into a conversation on a narrow screen when one is in the link", async () => {
  installMobileMediaQuery();
  mockFetch((url) =>
    url.includes("/messages")
      ? jsonResponse({ messages: [{ role: "assistant", content: "Alpha answer" }] })
      : jsonResponse({ sessions: THREADS }),
  );
  renderPage(<ChatPage sessionId="session-alpha" onSelectSession={() => undefined} />);
  expect(await screen.findByText("Alpha answer")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Back" })).toBeInTheDocument();
});

it("names past conversations by their first message and a relative time", async () => {
  const now = Date.now();
  mockFetch(() =>
    jsonResponse({
      sessions: [
        {
          session_id: "60731746-aaaa-bbbb-cccc-000000000000",
          agent_id: "orchestrator",
          first_message: "What is blocked on PROJ-12?",
          started_at: new Date(now - 2 * 86_400_000 - 60_000).toISOString(),
        },
        { session_id: "4604e4e0-aaaa", agent_id: "orchestrator", started_at: "" },
      ],
    }),
  );
  renderPage(<ChatPage onSelectSession={() => undefined} />);
  const list = await screen.findByRole("list", { name: "Recent conversations" });
  expect(list).toHaveTextContent("What is blocked on PROJ-12?");
  expect(list).toHaveTextContent("2 days ago");
  expect(list).toHaveTextContent("New conversation");
  expect(list).not.toHaveTextContent("60731746");
  expect(list).not.toHaveTextContent("orchestrator");
});

it("filters the list as you type in the search field", async () => {
  mockFetch((url) =>
    url.startsWith("/admin/sessions/search")
      ? jsonResponse({ hits: [] })
      : jsonResponse({ sessions: THREADS }),
  );
  renderPage(<ChatPage onSelectSession={() => undefined} />);
  await screen.findByRole("button", { name: /Alpha question/ });
  expect(screen.queryByRole("button", { name: "Search" })).not.toBeInTheDocument();
  await userEvent.type(screen.getByLabelText("Search conversations"), "beta");
  expect(screen.queryByRole("button", { name: /Alpha question/ })).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: /Beta question/ })).toBeInTheDocument();
  await userEvent.clear(screen.getByLabelText("Search conversations"));
  await userEvent.type(screen.getByLabelText("Search conversations"), "zzz");
  expect(await screen.findByText("No matching conversations")).toBeInTheDocument();
});

it("shows placeholder rows while conversations load, then an empty state", async () => {
  let release: (value: Response) => void = () => undefined;
  mockFetch((url) =>
    url.startsWith("/admin/sessions")
      ? new Promise<Response>((resolve) => {
          release = resolve;
        })
      : jsonResponse({}),
  );
  renderPage(<ChatPage onSelectSession={() => undefined} />);
  expect(await screen.findByText("Loading conversations")).toBeInTheDocument();
  await act(async () => {
    release(jsonResponse({ sessions: [] }));
  });
  expect(await screen.findByText("No conversations yet")).toBeInTheDocument();
  expect(screen.queryByText("Loading conversations")).not.toBeInTheDocument();
});

it("shows what the assistant did as compact lines with links", async () => {
  mockFetch((url) =>
    url.includes("/messages")
      ? jsonResponse({
          messages: [
            { role: "user", content: "Start PROJ-12" },
            {
              role: "assistant",
              content: "",
              tool_calls: [
                { id: "c1", type: "function", function: { name: "start_program", arguments: '{"ticket_key":"PROJ-12"}' } },
              ],
            },
            { role: "tool", tool_call_id: "c1", content: '{"program_id":"prog-1","big":{"payload":true}}' },
            { role: "assistant", content: "Started. See https://github.com/org/web/pull/34" },
          ],
        })
      : jsonResponse({ sessions: [] }),
  );
  const { container } = renderPage(<ChatPage sessionId="s1" onSelectSession={() => undefined} />);
  expect(await screen.findByText("Started a program · PROJ-12")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Open program" })).toHaveAttribute("href", "#/programs/prog-1");
  expect(screen.getByRole("link", { name: /PR #34 in org\/web/ })).toHaveAttribute(
    "href",
    "https://github.com/org/web/pull/34",
  );
  expect(container.querySelectorAll(".chat-activity")).toHaveLength(1);
  expect(screen.queryByText(/payload/)).not.toBeInTheDocument();
});

it("asks about your work rather than naming the orchestrator", async () => {
  mockFetch(() => jsonResponse({ sessions: [] }));
  renderPage(<ChatPage onSelectSession={() => undefined} />);
  expect(await screen.findByPlaceholderText("Ask about your work…")).toBeInTheDocument();
  expect(document.body).not.toHaveTextContent(/orchestrator/i);
});

it("lists search hits and opens the existing thread", async () => {
  const onSelect = vi.fn();
  mockFetch((url) => {
    if (url.startsWith("/admin/sessions/search")) {
      return jsonResponse({
        hits: [
          {
            session_id: "session-alpha",
            snippet: "checkout PRD",
            role: "user",
            seq: 1,
          },
        ],
      });
    }
    if (url.includes("/messages")) return jsonResponse({ messages: [] });
    if (url.startsWith("/admin/sessions"))
      return jsonResponse({ sessions: THREADS });
    throw new Error(`Unexpected URL ${url}`);
  });

  renderPage(<ChatPage sessionId="" onSelectSession={onSelect} />);
  await userEvent.type(screen.getByLabelText("Search conversations"), "checkout");
  await userEvent.click(
    await screen.findByRole("button", { name: /checkout PRD/ }),
  );

  expect(onSelect).toHaveBeenCalledWith("session-alpha");
});

it("shows a blocked slash-invoke summary without an assistant bubble", async () => {
  mockFetch((url) => {
    if (url === "/session/message") {
      return jsonResponse({
        status: "blocked",
        error: "skill_invoke_unresolved",
        output: { summary: "Cannot use /draft-prd: draft." },
      });
    }
    if (url.startsWith("/admin/skills")) return jsonResponse({ skills: [] });
    if (url.includes("/messages")) return jsonResponse({ messages: [] });
    if (url.startsWith("/admin/sessions"))
      return jsonResponse({ sessions: [] });
    throw new Error(`Unexpected URL ${url}`);
  });
  const { container } = renderPage(<ChatPage onSelectSession={() => undefined} />);
  await userEvent.type(screen.getByLabelText("Message"), "/draft-prd now");
  await userEvent.click(screen.getByRole("button", { name: "Send" }));
  expect(await findAlert()).toHaveTextContent("Cannot use /draft-prd: draft.");
  expect(
    screen.queryByText("Cannot use /draft-prd: draft.", {
      selector: ".chat-msg-assistant *",
    }),
  ).not.toBeInTheDocument();
  expect(container.querySelectorAll(".chat-msg-failed")).toHaveLength(1);
  expect(container.querySelector(".chat-msg-failed")).toHaveTextContent("Not sent");
});

it("typeahead inserts a resolvable skill pin and hides other agents", async () => {
  mockFetch((url) => {
    if (url.startsWith("/admin/skills")) {
      return jsonResponse({
        skills: [
          { id: "jira-to-pr", agents: ["orchestrator"] },
          { id: "secret-ops", agents: ["ops-agent"] },
          { id: "google-workspace", agents: ["orchestrator"] },
          { id: "governed-delivery", agents: ["orchestrator"] },
        ],
      });
    }
    if (url.startsWith("/admin/sessions"))
      return jsonResponse({ sessions: [] });
    throw new Error(`Unexpected URL ${url}`);
  });
  renderPage(<ChatPage onSelectSession={() => undefined} />);
  await userEvent.type(screen.getByLabelText("Message"), "/g");
  expect(
    await screen.findByRole("option", { name: "google-workspace" }),
  ).toBeInTheDocument();
  expect(
    screen.queryByRole("option", { name: "governed-delivery" }),
  ).not.toBeInTheDocument();
  await userEvent.clear(screen.getByLabelText("Message"));
  await userEvent.type(screen.getByLabelText("Message"), "/j");
  expect(
    await screen.findByRole("option", { name: "jira-to-pr" }),
  ).toBeInTheDocument();
  expect(
    screen.queryByRole("option", { name: "secret-ops" }),
  ).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("option", { name: "jira-to-pr" }));
  expect(screen.getByLabelText("Message")).toHaveValue("/jira-to-pr");
});

it("hides typeahead once the caret leaves the leading slash token", async () => {
  mockFetch((url) => {
    if (url.startsWith("/admin/skills")) {
      return jsonResponse({
        skills: [{ id: "jira-to-pr", agents: ["orchestrator"] }],
      });
    }
    if (url.startsWith("/admin/sessions"))
      return jsonResponse({ sessions: [] });
    throw new Error(`Unexpected URL ${url}`);
  });
  renderPage(<ChatPage onSelectSession={() => undefined} />);
  await userEvent.type(screen.getByLabelText("Message"), "/j");
  expect(
    await screen.findByRole("option", { name: "jira-to-pr" }),
  ).toBeInTheDocument();
  await userEvent.type(screen.getByLabelText("Message"), " leftover");
  expect(
    screen.queryByRole("option", { name: "jira-to-pr" }),
  ).not.toBeInTheDocument();
  expect(screen.getByLabelText("Message")).toHaveValue("/j leftover");
});

it("sends the open chat binding instead of the leftover browser binding", async () => {
  sessionStorage.setItem("ec_web_binding", "web:leftover-chat");
  let posted:
    | { session_id?: string; thread_id?: string; binding_key?: string }
    | undefined;
  mockFetch((url, init) => {
    if (url.includes("/messages")) {
      return jsonResponse({
        messages: [
          { role: "assistant", content: "What should the mock engine do?" },
        ],
      });
    }
    if (url.startsWith("/admin/sessions")) {
      return jsonResponse({
        sessions: [
          {
            session_id: "openchat1",
            agent_id: "orchestrator",
            binding_key: "web:open-chat",
            first_message: "Plan the mock engine",
          },
          {
            session_id: "oldchat01",
            agent_id: "orchestrator",
            binding_key: "web:leftover-chat",
            first_message: "Older chat",
          },
        ],
      });
    }
    if (url === "/session/message") {
      posted = JSON.parse(String(init?.body));
      return jsonResponse({
        status: "ok",
        session_id: "openchat1",
        output: { summary: "Thanks — I recorded your answers." },
      });
    }
    throw new Error(`Unexpected URL ${url}`);
  });

  renderPage(<StatefulChat />);
  await userEvent.click(
    await screen.findByRole("button", { name: /Plan the mock engine/ }),
  );
  await userEvent.type(screen.getByLabelText("Message"), "Use a local timer");
  await userEvent.click(screen.getByRole("button", { name: "Send" }));
  await waitFor(() =>
    expect(posted).toMatchObject({
      session_id: "openchat1",
      thread_id: "web:open-chat",
      binding_key: "web:open-chat",
      text: "Use a local timer",
    }),
  );
});

it("shows the start state on a narrow screen", async () => {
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
  mockFetch(() => jsonResponse({ sessions: [] }));
  renderPage(<ChatPage onSelectSession={() => undefined} />);

  expect(await screen.findByText("Start a conversation")).toBeInTheDocument();
  expect(screen.getByLabelText("Message")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "New chat" }));
  expect(screen.getByLabelText("Message")).toBeInTheDocument();
});

it("keeps the caret where the user is editing", async () => {
  mockFetch((url) => {
    if (url.startsWith("/admin/sessions"))
      return jsonResponse({ sessions: [] });
    return jsonResponse({});
  });
  renderPage(<ChatPage onSelectSession={() => undefined} />);
  const input = (await screen.findByRole("textbox", {
    name: "Message",
  })) as HTMLTextAreaElement;
  await userEvent.type(input, "hello world");
  await userEvent.type(input, "X", {
    initialSelectionStart: 5,
    initialSelectionEnd: 5,
  });
  expect(input.value).toBe("helloX world");
  expect(input.selectionStart).toBe(6);
});

function fileOf(
  name: string,
  body: string,
  type = "text/plain",
  size?: number,
): File {
  const file = new File([body], name, { type });
  if (size !== undefined) Object.defineProperty(file, "size", { value: size });
  return file;
}

const POINTER = {
  kind: "stored",
  object_key: "intake/default/ab/abc",
  sha256: "abc",
  size: 5,
  name: "brief.txt",
  mime: "text/plain",
};

it("uploads an attached file and sends only its pointer", async () => {
  let sessionBody: any = null;
  let uploadInit: RequestInit | undefined;
  mockFetch((url, init) => {
    if (url.startsWith("/intake/uploads")) {
      uploadInit = init;
      expect(url).toBe("/intake/uploads?name=brief.txt");
      return jsonResponse({ pointer: POINTER });
    }
    if (url === "/session/message") {
      sessionBody = JSON.parse(String(init?.body));
      return jsonResponse({
        status: "ok",
        session_id: "s-1",
        output: { summary: "Got it." },
      });
    }
    if (url.includes("/messages")) return jsonResponse({ messages: [] });
    return jsonResponse({ sessions: [] });
  });
  renderPage(<ChatPage onSelectSession={() => undefined} />);
  await userEvent.upload(
    screen.getByLabelText("Attach files"),
    fileOf("brief.txt", "hello"),
  );
  expect(await screen.findByText("5 B")).toBeInTheDocument();
  expect(uploadInit?.body).toBeInstanceOf(File);
  expect(new Headers(uploadInit?.headers).get("Content-Type")).toBe(
    "text/plain",
  );
  await userEvent.type(screen.getByLabelText("Message"), "Plan this");
  await userEvent.click(screen.getByRole("button", { name: "Send" }));
  expect(await screen.findByText("Got it.")).toBeInTheDocument();
  expect(sessionBody).toMatchObject({
    text: "Plan this",
    attachments: [POINTER],
  });
  expect(JSON.stringify(sessionBody)).not.toContain("hello");
  expect(screen.getByText(/Attached: brief.txt/)).toBeInTheDocument();
  expect(
    screen.queryByRole("list", { name: "Attachments" }),
  ).not.toBeInTheDocument();
});

it("sends a files-only message", async () => {
  let sessionBody: any = null;
  mockFetch((url, init) => {
    if (url.startsWith("/intake/uploads"))
      return jsonResponse({ pointer: POINTER });
    if (url === "/session/message") {
      sessionBody = JSON.parse(String(init?.body));
      return jsonResponse({
        status: "ok",
        session_id: "s-1",
        output: { summary: "Reading it." },
      });
    }
    if (url.includes("/messages")) return jsonResponse({ messages: [] });
    return jsonResponse({ sessions: [] });
  });
  renderPage(<ChatPage onSelectSession={() => undefined} />);
  await userEvent.upload(
    screen.getByLabelText("Attach files"),
    fileOf("brief.txt", "hello"),
  );
  await screen.findByText("5 B");
  await userEvent.click(screen.getByRole("button", { name: "Send" }));
  expect(await screen.findByText("Reading it.")).toBeInTheDocument();
  expect(sessionBody).toMatchObject({ text: "", attachments: [POINTER] });
});

it("disables send while a file is uploading", async () => {
  let finish: (value: Response) => void = () => undefined;
  mockFetch((url) => {
    if (url.startsWith("/intake/uploads"))
      return new Promise<Response>((resolve) => (finish = resolve));
    return jsonResponse({ sessions: [] });
  });
  renderPage(<ChatPage onSelectSession={() => undefined} />);
  await userEvent.upload(
    screen.getByLabelText("Attach files"),
    fileOf("brief.txt", "hello"),
  );
  expect(await screen.findByText("Uploading…")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Send" })).toBeDisabledControl();
  await act(async () => finish(jsonResponse({ pointer: POINTER }) as Response));
  await waitFor(() =>
    expect(
      screen.getByRole("button", { name: "Send" }),
    ).not.toBeDisabledControl(),
  );
});

it("refuses a file over 20 MB without uploading it", async () => {
  const fetchMock = mockFetch(() => jsonResponse({ sessions: [] }));
  renderPage(<ChatPage onSelectSession={() => undefined} />);
  await userEvent.upload(
    screen.getByLabelText("Attach files"),
    fileOf("video.mov", "x", "video/quicktime", 25 * 1024 * 1024),
  );
  expect(await findAlert()).toHaveTextContent(
    "Files are limited to 20 MB each and 80 MB per message.",
  );
  expect(
    fetchMock.mock.calls.some((call) =>
      String(call[0]).startsWith("/intake/uploads"),
    ),
  ).toBe(false);
  await userEvent.click(
    screen.getByRole("button", { name: "Remove video.mov" }),
  );
  expect(screen.queryByText("video.mov")).not.toBeInTheDocument();
});
