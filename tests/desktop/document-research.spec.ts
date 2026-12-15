import { test, expect, _electron as electron, type Page } from "@playwright/test";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";

async function openDocuments(page: Page) {
  await page.getByRole("button", { name: "▧ Документы", exact: true }).click();
}

test("document research uses MCP and preserves a draft across restart before confirmation", async () => {
  const data = await mkdtemp(join(tmpdir(), "wiley-research-"));
  const launch = () => electron.launch({
    args: ["."],
    env: { ...process.env, WILEYAI_DATA_DIR: data, WILEYAI_TEST: "1" },
  });
  let app = await launch();
  try {
    let page = await app.firstWindow();
    await openDocuments(page);
    const files = [
      { name: "roof.txt", mimeType: "text/plain", buffer: Buffer.from("Solar panels on the roof produced 24 kWh.") },
      { name: "yard.txt", mimeType: "text/plain", buffer: Buffer.from("Solar panels in the yard produced 18 kWh.") },
    ];
    for (const file of files) {
      await page.locator(".document-upload input[type=file]").setInputFiles(file);
      await page.getByRole("button", { name: "Загрузить документ", exact: true }).click();
      await expect(page.getByText(file.name, { exact: true })).toBeVisible();
    }
    await page.getByText("Локальная сводка", { exact: true }).click();
    await page.getByLabel("Тема сводки").fill("solar");
    const start = page.getByRole("button", { name: "Подготовить сводку" });
    await expect(start).toBeDisabled();
    await page.getByLabel("Разрешить локальному серверу MCP сравнить числовые совпадения").check();
    await start.click();
    await expect(page.getByRole("button", { name: "Сохранить в заметки" })).toBeVisible();
    await expect(page.locator(".research-panel pre")).toContainText("24 kWh");
    await expect(page.locator(".research-panel pre")).toContainText("18 kWh");
    await expect(page.getByText("Локальное сравнение MCP — Проверено")).toBeVisible();
    await page.getByRole("button", { name: "▤ Заметки", exact: true }).click();
    await expect(page.getByText("Сводка · solar", { exact: true })).toHaveCount(0);

    await app.close();
    app = await launch();
    page = await app.firstWindow();
    await openDocuments(page);
    await expect(page.locator(".research-panel pre")).toContainText("24 kWh");
    await page.getByRole("button", { name: "Сохранить в заметки" }).click();
    await expect(page.getByText("solar · Заметка сохранена", { exact: true })).toBeVisible();
    await page.getByRole("button", { name: "▤ Заметки", exact: true }).click();
    await expect(page.getByText("Сводка · solar", { exact: true })).toHaveCount(1);

    await openDocuments(page);
    await page.getByLabel("Тема сводки").fill("solar");
    await page.getByLabel("Разрешить локальному серверу MCP сравнить числовые совпадения").check();
    await page.getByRole("button", { name: "Подготовить сводку" }).click();
    await expect(page.getByRole("button", { name: "Сохранить в заметки" })).toBeVisible();
    await page.getByRole("button", { name: "Отозвать MCP" }).click();
    await expect(page.getByText("Разрешение MCP отозвано.")).toBeVisible();
    await expect(page.getByRole("button", { name: "Сохранить в заметки" })).toHaveCount(0);
    await page.getByRole("button", { name: "▤ Заметки", exact: true }).click();
    await expect(page.getByText("Сводка · solar", { exact: true })).toHaveCount(1);
  } finally {
    await app.close().catch(() => {});
    if (dirname(resolve(data)) === resolve(tmpdir())) {
      await rm(data, { recursive: true, force: true, maxRetries: 3 });
    }
  }
});
