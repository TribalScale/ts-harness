import { expect, test } from "@playwright/test";
import { mockApi } from "./mockApi";

test.beforeEach(async ({ page }) => {
  await mockApi(page);
});

test("the program list shows full titles and plain statuses, never raw ids", async ({ page }) => {
  await page.goto("/#/programs");
  const list = page.getByRole("list", { name: "5 programs" });
  await expect(list).toContainText("Implement the tickets in epic PROJ-30, one by one, starting with the search filters");
  await expect(list).toContainText("Done at PRD");
  await expect(list).toContainText("Started from chat");
  await expect(list).not.toContainText("prog-web-0012");
  await expect(list).not.toContainText("orchestrator");
});

test("a finished program has no Cancel, keeps its id under Details, and names steps plainly", async ({ page }) => {
  await page.goto("/#/programs/prog-api-0007");
  const header = page.getByRole("region", { name: "Program detail header" });
  await expect(header.getByRole("heading", { name: "Implement PROJ-7: rate limits on the public API" })).toBeVisible();
  await expect(header).toContainText("Ticket PROJ-7");
  await expect(header).not.toContainText("091b91e2d529");
  await expect(page.getByRole("group", { name: "Program actions" }).getByRole("button", { name: "Cancel" })).toHaveCount(0);
  await header.getByRole("button", { name: "Details" }).click();
  await expect(header).toContainText("prog-api-0007");
  await expect(header).toContainText("jira_to_pr@1.3.0");
  const steps = page.getByRole("list", { name: "implement steps" });
  await expect(steps).toContainText("Write the code");
  await expect(steps).toContainText("Check against the work order");
  await expect(steps).not.toContainText("OpenCode");
});

test("a running program offers Cancel behind a confirmation", async ({ page }) => {
  await page.goto("/#/programs/prog-web-0012");
  await page.getByRole("group", { name: "Program actions" }).getByRole("button", { name: "Cancel" }).click();
  await expect(page.getByRole("dialog", { name: "Cancel program?" })).toBeVisible();
});

test("a built-in workflow is read only with a Duplicate action and no disabled edit buttons", async ({ page }) => {
  await page.goto("/#/workflows/implement_jira_ticket");
  await expect(page.getByText("Built-in, read only.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Duplicate", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Add task" })).toHaveCount(0);
  await expect(page.getByRole("list", { name: "Steps in this workflow" })).toContainText("Write the code");
});
