import { expect, test } from "@playwright/test";
import { CHAT_SESSION_ID, MEMORY_NOTE_ID } from "./chatMemoryFixtures";
import { mockApi } from "./mockApi";

test.beforeEach(async ({ page }) => {
  await mockApi(page);
});

test("chat lists past conversations by their first message and opens one", async ({ page }) => {
  await page.goto("/#/chat");
  const list = page.getByRole("list", { name: "Recent conversations" });
  await expect(list).toContainText("What is blocking PROJ-12");
  await expect(list).toContainText("2 hours ago");
  await expect(list).not.toContainText("60731746");

  await list.getByRole("button", { name: /What is blocking PROJ-12/ }).click();
  await expect(page).toHaveURL(new RegExp(`#/chat/${CHAT_SESSION_ID}`));
  await expect(page.getByText("Started a program · PROJ-12")).toBeVisible();
  await expect(page.getByRole("link", { name: "Open program" })).toHaveAttribute("href", "#/programs/prog-proj-12");
  await expect(page.getByText(/is waiting on a failing checkout test/)).toBeVisible();
  await expect(page.getByPlaceholder("Ask about your work…")).toBeVisible();
});

test("chat search finds words inside past messages", async ({ page }) => {
  await page.goto("/#/chat");
  await page.getByLabel("Search conversations").fill("checkout");
  await expect(page.getByRole("list", { name: "Matches in messages" })).toContainText("failing checkout test");
});

test("memory shows a note by its title, with sources and evidence in plain words", async ({ page }) => {
  await page.goto(`/#/memory/${MEMORY_NOTE_ID}`);
  const detail = page.getByRole("region", { name: "Note detail" });
  await expect(detail.getByRole("heading", { level: 2 })).toContainText("Screenshot tests must match");
  await expect(detail).toContainText("Drafted from the weekly review of stuck tickets");
  await expect(detail.getByRole("region", { name: "Where it came from" })).not.toContainText("digest:");
  const evidence = detail.getByRole("region", { name: "Evidence" });
  await expect(evidence).toContainText("Ticket PROJ-45");
  await expect(evidence.getByRole("link", { name: /PR #34 in org\/web/ })).toHaveAttribute(
    "href",
    "https://github.com/org/web/pull/34",
  );
  await expect(detail.getByRole("button", { name: "Approve" })).toBeVisible();
});
