import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import type { PortfolioFilters, ProgramSummary } from "../api/types";
import { renderPage } from "../test/render";
import { ProgramList, programMeta } from "./ProgramList";

const NO_FILTERS: PortfolioFilters = { status: "", phase: "", owner: "", waitingHours: "" };

function setDesktop(matches: boolean) {
  Object.defineProperty(window, "matchMedia", {
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches,
      media: query,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })),
  });
}

function renderList(props: Partial<React.ComponentProps<typeof ProgramList>> = {}) {
  const onSelect = vi.fn();
  const onFilters = vi.fn();
  renderPage(
    <ProgramList
      programs={[]}
      loading={false}
      error={null}
      filters={NO_FILTERS}
      onFilters={onFilters}
      onRefresh={() => undefined}
      onSelect={onSelect}
      {...props}
    />,
  );
  return { onSelect, onFilters };
}

const program: ProgramSummary = {
  id: "7852f940-aaaa-bbbb",
  display_name: "Implement the tickets in epic PROJ-33 except the ones already merged last sprint",
  status: "cancelled",
  current_phase: "implement",
  owner: "orchestrator",
  updated_at: new Date(Date.now() - 3 * 3600 * 1000).toISOString(),
};

beforeEach(() => setDesktop(true));

it("shows skeleton rows while the first page loads, not an empty state", () => {
  renderList({ loading: true });
  expect(screen.getByText("Loading programs").closest('[aria-busy="true"]')).not.toBeNull();
  expect(screen.queryByText("No delivery programs")).not.toBeInTheDocument();
});

it("explains an empty list, and a list emptied by filters", () => {
  renderList();
  expect(screen.getByRole("heading", { name: "No delivery programs" })).toBeInTheDocument();
});

it("offers to clear filters when they hide everything", async () => {
  const { onFilters } = renderList({ filters: { ...NO_FILTERS, status: "failed" } });
  expect(screen.getByRole("heading", { name: "No programs match these filters" })).toBeInTheDocument();
  expect(screen.getByText("Filters (1 on)")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Clear filters" }));
  expect(onFilters).toHaveBeenCalledWith(NO_FILTERS);
});

it("shows the full title, a full status word, who started it and when, without the raw id", async () => {
  const { onSelect } = renderList({ programs: [program] });
  expect(screen.getByText(program.display_name!)).toBeInTheDocument();
  const list = screen.getByRole("list");
  expect(within(list).getByText("Cancelled")).toBeInTheDocument();
  expect(screen.getByText("Implement · Started from chat · Updated 3 h ago")).toBeInTheDocument();
  expect(screen.queryByText(/7852f940/)).not.toBeInTheDocument();
  expect(screen.queryByText(/orchestrator/)).not.toBeInTheDocument();
  await userEvent.click(within(list).getByRole("button", { name: new RegExp(program.display_name!.slice(0, 20)) }));
  expect(onSelect).toHaveBeenCalledWith(program.id);
});

it("folds the filters away on a phone", () => {
  setDesktop(false);
  renderList({ programs: [program] });
  expect(screen.getByRole("button", { name: "Filters" })).toHaveAttribute("aria-expanded", "false");
});

it("builds the meta line from the program's facts", () => {
  const now = Date.parse("2026-12-08T12:00:00Z");
  expect(
    programMeta(
      { id: "x", current_phase: "prd", owner: "jane.doe@example.com", updated_at: "2026-12-08T11:50:00Z", project_id: "WEB", child_count: 2 },
      now,
    ),
  ).toEqual(["PRD", "Jane Doe", "Updated 10 min ago", "Project WEB", "2 child programs"]);
});
