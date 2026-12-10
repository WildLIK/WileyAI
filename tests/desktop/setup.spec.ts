import { test, expect, _electron as electron } from "@playwright/test";
import { mkdtemp, readFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

const launch = (data: string, packaged = true) =>
  electron.launch({
    args: ["--mute-audio", "."],
    env: {
      ...process.env,
      WILEYAI_TEST: "1",
      WILEYAI_PACKAGED: packaged ? "1" : "0",
      WILEYAI_DATA_DIR: data,
    },
  });

test("setup resumes and finishes when conversation and voice are skipped", async () => {
  const data = await mkdtemp(join(tmpdir(), "wiley-setup-first-"));
  let app = await launch(data);
  try {
    let page = await app.firstWindow();
    await expect(
      page.getByRole("heading", { name: "Давайте познакомимся" }),
    ).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Продолжить без модели" }),
    ).toHaveCount(0);
    await page.getByRole("button", { name: "Начать настройку" }).click();
    await page.getByRole("button", { name: "Продолжить без модели" }).click();
    await page.getByRole("button", { name: "Сохранить и продолжить" }).click();
    await page
      .getByLabel("Движок распознавания", { exact: true })
      .selectOption("tiny");
    await expect(
      page.getByRole("checkbox", { name: "Настроить голосовой ввод" }),
    ).toBeChecked();
    await expect(
      page.getByRole("button", { name: "Сохранить и продолжить" }),
    ).toBeEnabled();
    await app.close();
    app = await launch(data);
    page = await app.firstWindow();
    await expect(
      page.getByRole("heading", { name: "Распознавание", exact: true }),
    ).toBeVisible();
    await expect(
      page.getByLabel("Движок распознавания", { exact: true }),
    ).toHaveValue("tiny");
    const microphone = page.getByRole("checkbox", { name: "Настроить голосовой ввод" });
    await microphone.click();
    await expect(microphone).not.toBeChecked();
    await page.getByRole("button", { name: "Сохранить и продолжить" }).click();
    await page
      .getByLabel("Движок озвучки", { exact: true })
      .selectOption("silero");
    await expect(
      page.getByRole("button", { name: "Установить и настроить" }),
    ).toBeVisible();
    await page
      .getByLabel("Движок озвучки", { exact: true })
      .selectOption("text");
    await page.getByRole("button", { name: "Сохранить и продолжить" }).click();
    await expect(
      page.getByRole("heading", { name: "Проверка", exact: true }),
    ).toBeVisible();
    await page.setViewportSize({ width: 640, height: 304 });
    const geometry = await page.locator(".setup-scroll").evaluate((content) => {
      const footer = document.querySelector(".setup-footer")!;
      const bounds = footer.getBoundingClientRect();
      content.scrollTop = content.scrollHeight;
      return [
        content.scrollWidth <= content.clientWidth,
        content.scrollTop > 0,
        bounds.bottom <= innerHeight + 1,
      ];
    });
    expect(geometry).toEqual([true, true, true]);
    await page.getByRole("button", { name: "Проверить готовность" }).click();
    await expect(
      page.locator("[aria-current=step]").filter({ hasText: "Динамики" }),
    ).toBeVisible();
    await page.getByRole("button", { name: "Пропустить", exact: true }).click();
    await expect(
      page.locator(".setup-checklist dd").filter({ hasText: "Пропущено" }),
    ).toHaveCount(6);
    await page.getByRole("button", { name: "Начать общение" }).click();
    await expect(page.locator(".setup-page")).toHaveCount(0);
    const state = JSON.parse(await readFile(join(data, "setup.json"), "utf8"));
    expect(state).toMatchObject({
      completed: true,
      active: false,
      step: 4,
      microphone: false,
      mode: "skip",
      voice_mode: "text",
    });
    const settings = await page.evaluate(async () => {
      const connection = await window.wiley.connection();
      return (
        await fetch(connection.url + "/settings", {
          headers: { Authorization: "Bearer " + connection.token },
        })
      ).json();
    });
    expect(settings).toMatchObject({
      llm_enabled: false,
      speak_answers: false,
      stt_model: "tiny",
    });
  } finally {
    await app.close();
  }
});

test("setup model pause and retry keep the selected model", async () => {
  const data = await mkdtemp(join(tmpdir(), "wiley-setup-download-"));
  const app = await launch(data);
  try {
    const page = await app.firstWindow();
    const job = {
      id: "test-pull",
      model: "",
      status: "",
      total: 100,
      completed: 25,
      detail: "",
    };
    await page.route(/\/setup\/ollama$/, (route) =>
      route.fulfill({
        json: {
          connected: true,
          model_available: false,
          models: [],
          error: "",
        },
      }),
    );
    await page.route(/\/models\/pull\?setup_download=true$/, async (route) => {
      job.model = route.request().postDataJSON().model;
      job.status = "running";
      job.detail = "Загрузка весов";
      await route.fulfill({ json: job });
    });
    await page.route(/\/jobs(?:\/[\w-]+)?(?:\?pause=true)?$/, async (route) => {
      if (route.request().method() === "DELETE") {
        const paused = new URL(route.request().url()).searchParams.has("pause");
        job.status = paused ? "paused" : "cancelled";
        job.detail = paused ? "На паузе" : "Загрузка отменена";
        await route.fulfill({ json: { ok: true } });
      } else await route.fulfill({ json: job.model ? [job] : [] });
    });
    await page.getByRole("button", { name: "Начать настройку" }).click();
    await page
      .getByLabel("Модель для общения", { exact: true })
      .fill("qwen3:0.6b");
    await page
      .getByRole("button", { name: "Скачать выбранную модель" })
      .click();
    await expect(
      page.getByRole("progressbar", { name: "Загрузка модели мозга" }),
    ).toBeVisible();
    await page.getByRole("button", { name: "Пауза", exact: true }).click();
    await page
      .getByRole("button", { name: "Возобновить загрузку модели" })
      .click();
    await page
      .getByRole("button", { name: "Отменить загрузку модели" })
      .click();
    await expect(
      page.getByRole("button", { name: "Повторить загрузку модели" }),
    ).toBeVisible();
    expect(job.model).toBe("qwen3:0.6b");
  } finally {
    await app.close();
  }
});

test("cloud selection clears a key draft when the provider changes", async () => {
  const data = await mkdtemp(join(tmpdir(), "wiley-setup-cloud-"));
  const app = await launch(data);
  try {
    const page = await app.firstWindow();
    await page.getByRole("button", { name: "Начать настройку" }).click();
    await page.getByRole("button", { name: "Облачный API" }).click();
    const key = page.getByLabel("Ключ API для мозга", { exact: true });
    await key.fill("TEST_OPENROUTER");
    await page
      .getByLabel("Сервис модели", { exact: true })
      .selectOption("routerai");
    await expect(key).toHaveValue("");
    await key.fill("TEST_ROUTERAI");
    await page
      .getByRole("button", { name: "Настроить позже", exact: true })
      .click();
    await expect(page.locator(".setup-page")).toHaveCount(0);
    const progress = await readFile(join(data, "setup.json"), "utf8");
    expect(progress).not.toContain("TEST_ROUTERAI");
    expect(JSON.parse(progress)).toMatchObject({
      active: false,
      completed: false,
      step: 1,
      mode: "cloud",
    });
  } finally {
    await app.close();
  }
});
