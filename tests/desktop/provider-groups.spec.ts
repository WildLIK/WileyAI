import { _electron as electron, expect, test } from "@playwright/test";
import { mkdtemp } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

test("cloud groups are opt-in and restore their independent fallback settings", async () => {
  const data = await mkdtemp(join(tmpdir(), "wileyai-cloud-groups-"));
  const app = await electron.launch({
    args: ["."],
    env: { ...process.env, WILEYAI_TEST: "1", WILEYAI_DATA_DIR: data },
  });
  try {
    const page = await app.firstWindow();
    await expect(
      page.getByRole("heading", { name: "Привет, я Уайли." }),
    ).toBeVisible();
    const openGroups = async () => {
      await page
        .getByRole("button", { name: "⚙ Настройки", exact: true })
        .click();
      await page.getByRole("tab", { name: "Мозг", exact: true }).click();
      await page.getByText("Облачные группы", { exact: true }).click();
    };
    await openGroups();
    await expect(page.getByLabel("Основная группа")).toHaveValue("");
    await expect(
      page.getByLabel("Переключать аккаунты внутри группы по порядку"),
    ).not.toBeChecked();
    const addGroup = async (name: string, model: string) => {
      await page
        .getByRole("button", { name: "Добавить группу", exact: true })
        .click();
      const group = page.locator("details.provider-group").last();
      await group.locator("summary").first().click();
      await group.getByLabel("Имя группы").fill(name);
      const connection = group.locator("details.provider-account").first();
      await connection.locator("summary").click();
      await connection
        .getByLabel("Шаблон адреса")
        .selectOption({ label: "Gemini" });
      await expect(connection.getByLabel("Корневой адрес API")).toHaveValue(
        "https://generativelanguage.googleapis.com/v1beta/openai",
      );
      // The persisted fixture is intentionally not a live vendor endpoint.
      await connection
        .getByLabel("Корневой адрес API")
        .fill("https://provider-groups.invalid/v1");
      await connection.getByLabel("Идентификатор модели").fill(model);
    };
    await addGroup("Синтетическая основная", "check-first");
    await addGroup("Синтетическая запасная", "check-second");
    await page
      .getByLabel("Основная группа")
      .selectOption({ label: "Синтетическая основная" });
    await page
      .getByLabel("Переключать аккаунты внутри группы по порядку")
      .check();
    await page.getByLabel("Синтетическая запасная", { exact: true }).check();
    await page
      .getByLabel("Локальная модель на случай сбоя")
      .fill("local-fixture-model");
    await page
      .getByRole("button", { name: "Сохранить облачные группы" })
      .click();
    await expect(page.getByText("Облачные группы сохранены.")).toBeVisible();
    // Simulate the OS credential marker without writing to the user's keyring.
    await page.route("**/provider-groups", async (route) => {
      if (route.request().method() !== "GET") return route.continue();
      const response = await route.fetch();
      const saved = await response.json();
      saved.groups[0].accounts[0].has_key = true;
      return route.fulfill({ response, json: saved });
    });
    await page.reload();
    await openGroups();
    await expect(
      page.getByLabel("Переключать аккаунты внутри группы по порядку"),
    ).toBeChecked();
    await expect(
      page.getByLabel("Синтетическая запасная", { exact: true }),
    ).toBeChecked();
    await expect(
      page.getByLabel("Локальная модель на случай сбоя"),
    ).toHaveValue("local-fixture-model");
    await expect(
      page.getByLabel("Основная группа").locator("option:checked"),
    ).toHaveText("Синтетическая основная");
    const first = page.locator("details.provider-group").first();
    await first.locator("summary").first().click();
    const account = first.locator("details.provider-account").first();
    await account.locator("summary").click();
    await expect(account.getByLabel("Ключ API подключения")).toHaveAttribute("placeholder", "Сохранён в Windows");
    const address = account.getByLabel("Корневой адрес API");
    await address.fill(await address.inputValue() + "/");
    await expect(account.getByLabel("Ключ API подключения")).toHaveValue("");
    const saving = page.waitForRequest((request) =>
      request.url().endsWith("/provider-groups") && request.method() === "PUT");
    await page.getByRole("button", { name: "Сохранить облачные группы" }).click();
    expect((await saving).postDataJSON().groups[0].accounts[0].key).toBe("");
    await expect(page.getByText("Облачные группы сохранены.")).toBeVisible();
  } finally {
    await app.close();
  }
});
