import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { renderPage } from "../test/render";
import {
  DefinitionList,
  ReadOnlyFields,
  ReadOnlyNote,
  StepOutline,
  definitionStatusLabel,
  readOnlyNoteText,
  readableId,
} from "./DefinitionParts";
import { WorkflowToolbar } from "./WorkflowToolbar";
import { jiraDefaultsSummary } from "./ReadOnlyInspectors";

it("names definition statuses and ids in words", () => {
  expect(definitionStatusLabel("built_in")).toBe("Built-in");
  expect(definitionStatusLabel("active")).toBe("Active");
  expect(definitionStatusLabel(undefined)).toBe("Draft");
  expect(readableId("deliver_work_order")).toBe("Deliver work order");
});

it("says a built-in is read only and how to change it", () => {
  expect(readOnlyNoteText("built_in", true)).toEqual({
    title: "Built-in, read only.",
    description: expect.stringMatching(/^Duplicate it to change it/),
  });
  expect(readOnlyNoteText("built_in", false).description).toMatch(/cannot be changed here/);
  expect(readOnlyNoteText("active", true).title).toBe("Read only.");
});

it("offers Duplicate from the read-only note", async () => {
  const onDuplicate = vi.fn();
  renderPage(<ReadOnlyNote status="built_in" onDuplicate={onDuplicate} />);
  expect(screen.getByText("Built-in, read only.")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Duplicate" }));
  expect(onDuplicate).toHaveBeenCalled();
});

it("shows only Fit view on a read-only canvas, not disabled edit buttons", () => {
  const noop = () => undefined;
  renderPage(
    <WorkflowToolbar
      readOnly
      onAddTask={noop}
      onAddGate={noop}
      onAddExpand={noop}
      onAddCompensate={noop}
      onAddWait={noop}
      onAddBarrier={noop}
      onDuplicate={noop}
      onDelete={noop}
      onFitView={noop}
    />,
  );
  const toolbar = screen.getByRole("toolbar");
  expect(toolbar.querySelectorAll("button")).toHaveLength(1);
  expect(screen.getByRole("button", { name: "Fit view" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Add task" })).not.toBeInTheDocument();
});

it("lists definitions with their name and version, the id on hover, and the actions", async () => {
  const onOpen = vi.fn();
  const onDuplicate = vi.fn();
  renderPage(
    <DefinitionList
      label="1 built-ins"
      items={[
        {
          key: "a",
          name: "Jira to PR",
          id: "jira_to_pr",
          version: "1.3.0",
          selected: false,
          openLabel: "View",
          onOpen,
          duplicateLabel: "Duplicate jira_to_pr",
          onDuplicate,
        },
      ]}
    />,
  );
  expect(screen.getByText("Jira to PR")).toHaveAttribute("title", "jira_to_pr");
  expect(screen.getByText("Version 1.3.0")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "View" }));
  expect(onOpen).toHaveBeenCalled();
  await userEvent.click(screen.getByRole("button", { name: "Duplicate jira_to_pr" }));
  expect(onDuplicate).toHaveBeenCalled();
});

it("lists a graph's steps in order and selects one", async () => {
  const onSelect = vi.fn();
  renderPage(
    <StepOutline
      title="Steps in this workflow"
      items={[
        { id: "deliver_work_order", name: "Write the code", detail: "Step · dev-agent" },
        { id: "code_review", name: "Review", detail: "Step" },
      ]}
      selectedId="code_review"
      onSelect={onSelect}
    />,
  );
  const list = screen.getByRole("list", { name: "Steps in this workflow" });
  expect(list.tagName).toBe("OL");
  await userEvent.click(screen.getByRole("button", { name: /write the code/i }));
  expect(onSelect).toHaveBeenCalledWith("deliver_work_order");
});

it("shows fields as text and skips empty ones", () => {
  renderPage(
    <ReadOnlyFields
      title="Program"
      value={{ program_type: "jira_to_pr", startable_nodes: ["pick"], terminal: true, notes: "", empty_list: [] }}
      labels={{ program_type: "Program type" }}
    />,
  );
  const region = screen.getByRole("region", { name: "Program" });
  expect(region).toHaveTextContent("Program type");
  expect(region).toHaveTextContent("jira_to_pr");
  expect(region).toHaveTextContent("Yes");
  expect(region).not.toHaveTextContent("Notes");
  expect(region).not.toHaveTextContent("Empty list");
  expect(region.querySelectorAll("input, textarea, select")).toHaveLength(0);
});

it("summarises Jira defaults in words", () => {
  expect(jiraDefaultsSummary(undefined)).toEqual({
    "Repo allowlist": "Use tenant defaults",
    "Jira filing": "Use tenant defaults",
    "Ticket picker": "Use tenant defaults",
  });
  expect(
    jiraDefaultsSummary({ repo_picker: { mode: "custom", repos: [{ id: "org/web", default_branch: "main" }, { id: "org/api" }] } }),
  ).toMatchObject({ "Repo allowlist": "Custom", Repos: "org/web (main), org/api" });
});
