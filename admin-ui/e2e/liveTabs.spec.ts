import { expect, test } from "@playwright/test";
import { mockApi } from "./mockApi";

test.beforeEach(async ({ page }) => {
  await mockApi(page);
});

test("Files groups changes by ticket and a change opens its page", async ({ page }) => {
  await page.goto("/#/live/files");
  const group = page.getByTestId("file-ticket-group").filter({ hasText: "PROJ-12" });
  await expect(group).toContainText("Show a due date on each loan");
  await expect(group).toContainText("Still running");
  await expect(group).toContainText("Added");
  await expect(page.getByTestId("file-ticket-group").filter({ hasText: "PROJ-15" })).toContainText("Run finished");
  await group.getByRole("link", { name: "src/loans/LoanCard.tsx" }).click();
  await expect(page).toHaveURL(/#\/live\/files\/108$/);
  await expect(page.getByRole("region", { name: "Change" })).toContainText("DueDate");
  await expect(page.getByRole("link", { name: /All file changes/ })).toBeVisible();
});

test("History shows the ticket's own title and opens the timeline", async ({ page }) => {
  await page.goto("/#/live/history");
  const table = page.getByRole("table", { name: "Finished runs" });
  const row = table.getByRole("row", { name: /PROJ-11/ });
  await expect(row).toContainText("Add a search box to the catalogue");
  await expect(row).toContainText("Merged");
  await expect(table).not.toContainText("Build the reading list and loans app");
  await page.getByRole("button", { name: "Timeline for PROJ-11" }).click();
  await expect(page.getByLabel("PROJ-11 timeline")).toBeVisible();
});

test("Metrics leads with plain headline numbers and tucks the internals away", async ({ page }) => {
  await page.goto("/#/live/metrics");
  const headlines = page.getByRole("list", { name: "Headline numbers" });
  await expect(headlines.getByRole("listitem", { name: "Merged without help" })).toContainText("64%");
  await expect(headlines).not.toContainText("arbiter");
  await expect(page.getByText("Pre-push review catch rate")).toHaveCount(0);
  await page.getByRole("button", { name: /How the harness is doing/ }).click();
  await expect(page.getByLabel("Harness issues")).toContainText("Not set up.");
  await expect(page.getByRole("table", { name: "Improvement proposals" })).toContainText("Not adopted");
});
