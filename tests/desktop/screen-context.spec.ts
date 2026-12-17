import { test, expect, _electron as electron } from "@playwright/test";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { delimiter, dirname, join, resolve } from "node:path";

test("screen access starts off, can be revoked, and keeps screen replies out of chat", async () => {
  const data = await mkdtemp(join(tmpdir(), "wiley-screen-"));
  await writeFile(join(data, "sitecustomize.py"), `
import os
from core import screen_windows, window_text

active = window_text.WindowRef(7, 900000, 1, "QA window")
screen_windows.foreground = lambda: active
screen_windows._foreground_handle = lambda: active.handle
screen_windows.application = lambda ref, excluded: "fixture.exe"

async def inspect(ref):
    global active
    active = window_text.WindowRef(8, int(os.environ["WILEYAI_DESKTOP_PID"]), 1, "WileyAI")
    return {"text": "QA screen fixture", "selection": "", "elements": []}

screen_windows.inspect = inspect
`);
  const app = await electron.launch({
    args: ["."],
    env: { ...process.env, PYTHONPATH: [data, process.cwd()].join(delimiter), WILEYAI_DATA_DIR: data, WILEYAI_TEST: "1" },
  });
  const command = "Что написано в этом окне?";
  try {
    const page = await app.firstWindow();
    await page.getByRole("button", { name: "⚙ Настройки", exact: true }).click();
    await page.getByRole("tab", { name: /Мозг/ }).click();
    await page.getByText("Контекст экрана Windows", { exact: true }).click();
    await expect(page.getByText("Доступ выключен.", { exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: "Считать активное окно", exact: true })).toHaveCount(0);

    await page.getByLabel(/Исключить приложения/).fill("Private Manager.exe");
    await page.getByRole("button", { name: "Разрешить один раз", exact: true }).click();
    await page.getByRole("button", { name: "Считать активное окно", exact: true }).click();
    await expect(page.getByLabel("Предпросмотр контекста экрана")).toContainText("QA screen fixture");
    await page.getByRole("button", { name: "◈ Общение", exact: true }).click();
    await page.getByRole("textbox", { name: "Сообщение" }).fill(command);
    await page.getByRole("button", { name: "Отправить", exact: true }).click();
    const reply = page.getByLabel("Временный ответ об экране");
    await expect(reply).toContainText("QA screen fixture");
    await expect(page.getByText(command, { exact: true })).toHaveCount(0);

    await page.getByRole("button", { name: "⚙ Настройки", exact: true }).click();
    await page.getByRole("tab", { name: /Мозг/ }).click();
    await page.getByText("Контекст экрана Windows", { exact: true }).click();
    await page.getByRole("button", { name: "Отключить и очистить", exact: true }).click();
    await expect(page.getByText("Доступ выключен.", { exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: "Считать активное окно", exact: true })).toHaveCount(0);
    await page.getByRole("button", { name: "◈ Общение", exact: true }).click();

    await page.getByRole("textbox", { name: "Сообщение" }).fill(command);
    await page.getByRole("button", { name: "Отправить", exact: true }).click();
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
