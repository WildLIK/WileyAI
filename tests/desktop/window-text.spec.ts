import { _electron as electron, expect, test } from "@playwright/test";
import { mkdtemp } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

test("the Windows selection panel separates listing, reading and local analysis", async () => {
  const data = await mkdtemp(join(tmpdir(), "wileyai-window-text-"));
  const app = await electron.launch({
    args: ["."],
    env: { ...process.env, WILEYAI_TEST: "1", WILEYAI_DATA_DIR: data },
  });
  try {
    const page = await app.firstWindow();
    const calls: string[] = [];
    let question = "";
    await page.route("**/window-text/**", async (route) => {
      const request = route.request();
      const path = new URL(request.url()).pathname;
      const headers = {
        "Access-Control-Allow-Origin": "app://wileyai",
        "Access-Control-Allow-Methods": "POST, DELETE, OPTIONS",
        "Access-Control-Allow-Headers": "Authorization, Content-Type",
      };
      if (request.method() === "OPTIONS")
        return route.fulfill({ status: 204, headers });
      calls.push(path);
      if (path === "/window-text/windows")
        return route.fulfill({
          headers,
          json: [{ ticket: "a".repeat(32), title: "Синтетическое окно" }],
        });
      if (path === "/window-text/read")
        return route.fulfill({
          headers,
          json: { ticket: "b".repeat(32), text: "Синтетическое выделение" },
        });
      if (path === "/window-text/analyze") {
        question = request.postDataJSON().question;
        return route.fulfill({
          headers,
          json: { text: "Локальный проверочный ответ." },
        });
      }
      return route.fulfill({ status: 404, headers });
    });
    await page
      .getByRole("button", { name: "⚙ Настройки", exact: true })
      .click();
    await page.getByRole("tab", { name: "Мозг", exact: true }).click();
    await page
      .getByText("Помощь с выделенным текстом окна", { exact: true })
      .click();
    const enabled = page.getByLabel(
      "Разрешить чтение выделения на этом экране",
    );
    await expect(enabled).not.toBeChecked();
    expect(calls).toEqual([]);
    await enabled.check();
    await page.getByRole("button", { name: "Показать окна" }).click();
    await page
      .getByLabel("Окно для чтения выделения")
      .selectOption({ label: "Синтетическое окно" });
    expect(calls).toEqual(["/window-text/windows"]);
    await page.getByRole("button", { name: "Считать выделение" }).click();
    await expect(
      page.getByRole("region", { name: "Предпросмотр выделения" }),
    ).toContainText("Синтетическое выделение");
    expect(calls).toEqual(["/window-text/windows", "/window-text/read"]);
    await page
      .getByLabel("Вопрос по выделению")
      .fill("Объясни тестовую строку");
    await page.getByRole("button", { name: "Обработать локально" }).click();
    await expect(
      page.getByRole("region", { name: "Локальный ответ" }),
    ).toHaveText("Локальный проверочный ответ.");
    expect(question).toBe("Объясни тестовую строку");
    expect(calls).toEqual([
      "/window-text/windows",
      "/window-text/read",
      "/window-text/analyze",
    ]);
    await enabled.uncheck();
    await expect(
      page.getByRole("region", { name: "Локальный ответ" }),
    ).toHaveCount(0);
  } finally {
    await app.close();
  }
});
