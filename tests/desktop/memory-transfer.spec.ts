import { _electron as electron, expect, test } from "@playwright/test";
import { mkdtemp, readFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

test("the memory export encrypts records and import requires an authenticated preview", async () => {
  const data = await mkdtemp(join(tmpdir(), "wileyai-transfer-"));
  const destination = join(data, "test.wiley-memory");
  const password = "synthetic-test-password";
  const marker = "Объект Яшма использует лабораторный протокол";
  const app = await electron.launch({
    args: ["."],
    env: { ...process.env, WILEYAI_TEST: "1", WILEYAI_DATA_DIR: data },
  });
  try {
    const page = await app.firstWindow();
    await page.getByRole("button", { name: "◎ Память" }).click();
    await page.getByLabel("Новая запись памяти").fill(marker);
    await page.getByRole("button", { name: "Запомнить", exact: true }).click();
    await expect(page.locator(".memory-content")).toHaveText(marker);
    await app.evaluate(({ session }, target) => {
      session.defaultSession.once("will-download", (_event, download) =>
        download.setSavePath(target),
      );
    }, destination);
    await page.getByText("Перенос памяти", { exact: true }).click();
    const passwordInput = page.getByLabel("Пароль пакета");
    await passwordInput.fill(password);
    await page
      .getByRole("button", { name: "Сохранить зашифрованный пакет" })
      .click();
    await expect
      .poll(async () => readFile(destination, "utf8").catch(() => ""))
      .toContain('"ciphertext"');
    const saved = await readFile(destination, "utf8");
    expect(saved).not.toContain(marker);
    expect(saved).not.toContain(password);
    await expect(passwordInput).toHaveValue("");

    await page.getByLabel("Действие с пакетом").selectOption("import");
    await page.getByLabel("Файл пакета").setInputFiles(destination);
    await passwordInput.fill("wrong-test-password");
    await page.getByRole("button", { name: "Предпросмотр импорта" }).click();
    await expect(
      page.getByText("Неверный пароль или пакет памяти повреждён", {
        exact: true,
      }),
    ).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Применить импорт" }),
    ).toHaveCount(0);

    await passwordInput.fill(password);
    await page.getByRole("button", { name: "Предпросмотр импорта" }).click();
    await expect(
      page.getByRole("region", { name: "Результат предпросмотра" }),
    ).toContainText("дубликатов 1");
    await page.getByRole("button", { name: "Применить импорт" }).click();
    await expect(
      page.getByText("Добавлено 0, удалено 0, сохранено отметок удаления 0."),
    ).toBeVisible();
    await expect(page.locator(".memory-content")).toHaveText(marker);
  } finally {
    await app.close();
  }
});
