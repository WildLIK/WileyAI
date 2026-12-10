import { test, expect, _electron as electron } from "@playwright/test";
import { createServer } from "node:http";
import { mkdtemp } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { localModelEnvironment } from "./model-local";

test("repeating model output is stopped without offering to continue the loop", async () => {
  const sentence =
    "Я готова, чтобы вы увидели, как я могу быть той, кто делает ваш день ярким через свои эмоции. ";
  const model = createServer((req, res) => {
    req.resume();
    res.end(
      JSON.stringify({
        message: { content: sentence.repeat(100) },
        done: true,
      }) + "\n",
    );
  });
  await new Promise<void>((resolve) => model.listen(0, "127.0.0.1", resolve));
  const address = model.address();
  if (!address || typeof address === "string")
    throw new Error("Fixture port missing");
  const data = await mkdtemp(join(tmpdir(), "wiley-repeat-"));
  const app = await electron.launch({
    args: ["--mute-audio", "."],
    env: { ...process.env, WILEYAI_TEST: "1", WILEYAI_DATA_DIR: data },
  });
  try {
    const page = await app.firstWindow();
    await expect(
      page.getByRole("heading", { name: "Привет, я Уайли." }),
    ).toBeVisible();
    await page.evaluate(async (port) => {
      const { url, token } = await window.wiley.connection();
      const headers = {
        Authorization: "Bearer " + token,
        "Content-Type": "application/json",
      };
      const settings = await (
        await fetch(url + "/settings", { headers })
      ).json();
      const response = await fetch(url + "/settings", {
        method: "PUT",
        headers,
        body: JSON.stringify({
          ...settings,
          model: "loop-test",
          provider: "ollama",
          base_url: `http://127.0.0.1:${port}`,
          speak_answers: false,
        }),
      });
      if (!response.ok) throw new Error("Fixture settings failed");
    }, address.port);
    await page.reload();
    await page
      .getByLabel("Сообщение", { exact: true })
      .fill("Как ты сегодня себя чувствуешь?");
    await page.getByRole("button", { name: "Отправить", exact: true }).click();
    await expect(
      page.getByText("Остановила ответ: модель начала повторяться.", {
        exact: false,
      }),
    ).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Отправить", exact: true }),
    ).toBeVisible();
    const content = await page
      .locator(".message.assistant .message-text")
      .textContent();
    expect(content!.length).toBeLessThan(sentence.length * 10);
    expect(content!.length).toBeGreaterThan(100);
    await expect(
      page.getByRole("button", { name: "Продолжить ответ", exact: true }),
    ).toHaveCount(0);
  } finally {
    await app.close();
    await new Promise<void>((resolve) => model.close(() => resolve()));
  }
});

test("answer length, visible truncation, explicit continuation and independent persona gender", async () => {
  const prompts: {
    messages: { role: string; content: string }[];
    options: { num_predict: number };
  }[] = [];
  const partial =
    Array.from(
      { length: 200 },
      (_, i) => `Событие ${i}: параметр ${i * 3}, значение ${i * 7}.`,
    ).join(" ") + " Конец ответа: нужно ли";
  const model = createServer(async (req, res) => {
    if (req.method === "GET") {
      res.end(JSON.stringify({ models: [{ name: "completion-test", size: 1 }] }));
      return;
    }
    const chunks = [];
    for await (const chunk of req) chunks.push(chunk);
    prompts.push(JSON.parse(Buffer.concat(chunks).toString()));
    res.setHeader("Content-Type", "application/x-ndjson");
    const content = prompts.length === 1 ? partial : "Продолжение без обрыва.";
    res.end(JSON.stringify({
      message: { content },
      done: true,
      done_reason: prompts.length === 1 ? "length" : "stop",
    }) + "\n");
  });
  await new Promise<void>((resolve) => model.listen(0, "127.0.0.1", resolve));
  const address = model.address();
  if (!address || typeof address === "string")
    throw new Error("No server port");
  const data = await mkdtemp(join(tmpdir(), "wiley-completion-"));
  const modelUrl = `http://127.0.0.1:${address.port}`;
  const modelEnv = await localModelEnvironment(data, modelUrl);
  const launch = () =>
    electron.launch({
      args: ["."],
      env: { ...process.env, WILEYAI_TEST: "1", WILEYAI_DATA_DIR: data, ...modelEnv },
    });
  let app = await launch();
  try {
    const page = await app.firstWindow();
    await expect(
      page.getByRole("heading", { name: "Привет, я Уайли." }),
    ).toBeVisible();
    await page
      .getByRole("button", { name: "⚙ Настройки", exact: true })
      .click();
    await expect(
      page.getByLabel("Род речи персонажа", { exact: true }),
    ).toHaveValue("feminine");
    await expect(
      page.getByLabel("Максимальная длина ответа, токенов", { exact: true }),
    ).toHaveValue("2048");
    await page.getByRole("tab", { name: "Мозг", exact: true }).click();
    await page.getByLabel("Движок", { exact: true }).selectOption("ollama");
    await page
      .getByLabel("Адрес сервера", { exact: true })
      .fill(modelUrl);
    await page
      .getByLabel("Идентификатор модели", { exact: true })
      .fill("completion-test");
    await page.getByRole("button", { name: "Сохранить", exact: true }).click();
    await expect(page.getByRole("status")).toContainText("Настройки сохранены");
    await page.getByRole("button", { name: "◈ Общение", exact: true }).click();
    await page
      .getByLabel("Сообщение", { exact: true })
      .fill("Подробно опиши сюжет");
    await page.getByRole("button", { name: "Отправить", exact: true }).click();
    await expect(page.locator(".message.assistant .message-text")).toHaveText(
      partial,
    );
    await expect(
      page.getByRole("status").filter({ hasText: "достиг лимита" }),
    ).toBeVisible();
    expect(prompts).toHaveLength(1);
    expect(prompts[0].options.num_predict).toBe(2048);
    expect(prompts[0].messages[0].content).toContain("женском роде");
    await page
      .getByRole("button", { name: "Продолжить ответ", exact: true })
      .click();
    await expect(
      page.locator(".message.assistant .message-text").last(),
    ).toHaveText("Продолжение без обрыва.");
    expect(prompts).toHaveLength(2);
    expect(JSON.stringify(prompts[1])).toContain("Конец ответа: нужно ли");
    expect(JSON.stringify(prompts[1])).toContain("Подробно опиши сюжет");
    await expect(
      page.getByText("Ответ достиг лимита длины.", { exact: false }),
    ).toHaveCount(0);
    await page
      .getByRole("button", { name: "⚙ Настройки", exact: true })
      .click();
    await page.getByRole("tab", { name: "Личность", exact: true }).click();
    await page
      .getByLabel("Род речи персонажа", { exact: true })
      .selectOption("masculine");
    await page.getByRole("tab", { name: "Мозг", exact: true }).click();
    await page
      .getByLabel("Максимальная длина ответа, токенов", { exact: true })
      .fill("1024");
    await page.getByRole("button", { name: "Сохранить", exact: true }).click();
    await expect(page.getByRole("status")).toContainText("Настройки сохранены");
  } finally {
    await app.close();
  }
  app = await launch();
  try {
    const page = await app.firstWindow();
    await expect(page.locator(".message.assistant")).toHaveCount(2);
    await page
      .getByRole("button", { name: "⚙ Настройки", exact: true })
      .click();
    await expect(
      page.getByLabel("Род речи персонажа", { exact: true }),
    ).toHaveValue("masculine");
    await expect(
      page.getByLabel("Максимальная длина ответа, токенов", { exact: true }),
    ).toHaveValue("1024");
    await page.getByRole("button", { name: "◈ Общение", exact: true }).click();
    await page
      .getByRole("button", { name: "Продолжить ответ", exact: true })
      .click();
    await expect.poll(() => prompts.length).toBe(3);
    expect(prompts[2].options.num_predict).toBe(1024);
    expect(prompts[2].messages[0].content).toContain("мужском роде");
    await expect(page.getByRole("alert")).toBeHidden();
  } finally {
    await app.close();
    await new Promise<void>((resolve) => model.close(() => resolve()));
  }
});
