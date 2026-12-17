import { test, expect, _electron as electron } from "@playwright/test";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";

test("screen access starts off, can be revoked, and keeps screen replies out of chat", async () => {
  const data = await mkdtemp(join(tmpdir(), "wiley-screen-"));
  const app = await electron.launch({
    args: ["."],
    env: { ...process.env, WILEYAI_DATA_DIR: data, WILEYAI_TEST: "1" },
  });
  const command = "Что написано в этом окне?";
  try {
    const page = await app.firstWindow();
    await page.getByRole("button", { name: "⚙ Настройки", exact: true }).click();
    await page.getByRole("tab", { name: /Мозг/ }).click();
    await page.getByText("Контекст экрана Windows", { exact: true }).click();
    await expect(page.getByText("Доступ выключен.", { exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: "Считать активное окно", exact: true })).toHaveCount(0);

    await page.getByRole("button", { name: "Разрешить один раз", exact: true }).click();
    await expect(page.getByRole("button", { name: "Считать активное окно", exact: true })).toBeVisible();
    await page.getByRole("button", { name: "Отключить и очистить", exact: true }).click();
    await expect(page.getByText("Доступ выключен.", { exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: "Считать активное окно", exact: true })).toHaveCount(0);
    await page.getByRole("button", { name: "◈ Общение", exact: true }).click();

    await page.getByRole("textbox", { name: "Сообщение" }).fill(command);
    await page.getByRole("button", { name: "Отправить", exact: true }).click();
    const reply = page.getByLabel("Временный ответ об экране");
    await expect(reply).toContainText("Включите доступ к экрану");
    await expect(page.getByText(command, { exact: true })).toHaveCount(0);
    await reply.getByRole("button", { name: "Очистить контекст", exact: true }).click();
    await expect(reply).toHaveCount(0);
  } finally {
    await app.close();
    if (dirname(resolve(data)) === resolve(tmpdir())) {
      await rm(data, { recursive: true, force: true, maxRetries: 3 });
    }
  }
});
