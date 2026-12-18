import { test, expect, _electron as electron } from "@playwright/test";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";

test("initiative opens a schedule draft and preserves only an explicitly saved policy", async () => {
  const data = await mkdtemp(join(tmpdir(), "wiley-initiative-"));
  const app = await electron.launch({
    args: ["."],
    env: { ...process.env, WILEYAI_TEST: "1", WILEYAI_DATA_DIR: data },
  });
  try {
    const page = await app.firstWindow();
    await page.getByRole("textbox", { name: "Сообщение" }).fill("Каждое утро в 8:30 готовь сводку новостей ИИ");
    await page.getByRole("button", { name: "Отправить", exact: true }).click();
    const card = page.locator("details.card").filter({ has: page.getByText("Инициатива", { exact: true }) });
    await expect(card.getByLabel("Время сводки")).toHaveValue("08:30");
    await expect(card.getByLabel("Явные интересы, через запятую")).toHaveValue("ИИ");
    const mode = async () => page.evaluate(async () => {
      const current = await window.wiley.connection();
      const response = await fetch(current.url + "/initiative", { headers: { Authorization: "Bearer " + current.token } });
      return (await response.json()).mode;
    });
    expect(await mode()).toBe("off");
    await card.getByRole("button", { name: "Сохранить инициативу" }).click();
    await expect.poll(mode).toBe("moderate");
    await card.getByRole("button", { name: "Пауза на час" }).click();
    await expect(card.getByRole("button", { name: "Возобновить", exact: true })).toBeVisible();
    await card.getByLabel("Режим инициативы", { exact: true }).selectOption("off");
    await card.getByRole("button", { name: "Сохранить инициативу" }).click();
    await expect.poll(mode).toBe("off");
  } finally {
    await app.close();
    if (dirname(resolve(data)) === resolve(tmpdir()))
      await rm(data, { recursive: true, force: true, maxRetries: 3 });
  }
});
