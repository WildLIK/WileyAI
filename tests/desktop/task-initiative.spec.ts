import { expect, test, _electron as electron } from "@playwright/test";
import { mkdtemp } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

test("passive overdue-task suggestions are opt-in and suppression survives a new window", async () => {
  const data = await mkdtemp(join(tmpdir(), "wileyai-task-initiative-"));
  const app = await electron.launch({
    args: ["."],
    env: { ...process.env, WILEYAI_TEST: "1", WILEYAI_DATA_DIR: data },
  });
  try {
    const page = await app.firstWindow();
    await expect(
      page.getByRole("heading", { name: "Привет, я Уайли." }),
    ).toBeVisible();
    const seeded = await page.evaluate(async () => {
      const { token, url } = await window.wiley.connection();
      const headers = {
        Authorization: "Bearer " + token,
        "Content-Type": "application/json",
      };
      const past = new Date(Date.now() - 3_600_000).toISOString();
      const seed = [
        {
          title: "Проверить синтетическую задачу",
          kind: "todo",
          done: false,
          due: past,
        },
        { title: "Завершённая проверка", kind: "todo", done: true, due: past },
        {
          title: "Будущая проверка",
          kind: "todo",
          done: false,
          due: new Date(Date.now() + 3_600_000).toISOString(),
        },
        {
          title: "Отдельное напоминание",
          kind: "reminder",
          done: true,
          due: past,
        },
      ];
      for (const body of seed) {
        const response = await fetch(url + "/tasks", {
          method: "POST",
          headers,
          body: JSON.stringify(body),
        });
        if (!response.ok) throw new Error("QA task could not be seeded");
      }
      return (await fetch(url + "/tasks", { headers })).json();
    });
    const openTasks = () =>
      page.getByRole("button", { name: "◷ Задачи", exact: true }).click();
    const switcher = page.getByRole("checkbox", {
      name: "Подсказывать о просроченных задачах",
    });
    const suggestion = page.getByRole("complementary", {
      name: "Просроченная задача",
    });
    await openTasks();
    await expect(
      page.getByText("Проверить синтетическую задачу", { exact: true }),
    ).toBeVisible();
    await expect(switcher).not.toBeChecked();
    await expect(suggestion).toHaveCount(0);
    await switcher.check();
    await expect(suggestion).toContainText("Проверить синтетическую задачу");
    await expect(suggestion).not.toContainText("Завершённая проверка");
    await switcher.uncheck();
    await expect(suggestion).toHaveCount(0);
    await switcher.check();
    await suggestion.getByRole("button", { name: "Скрыть на 24 часа" }).click();
    await expect(suggestion).toHaveCount(0);
    await page.reload();
    await openTasks();
    await expect(switcher).toBeChecked();
    await expect(suggestion).toHaveCount(0);
    const actual = await page.evaluate(async () => {
      const { token, url } = await window.wiley.connection();
      return (
        await fetch(url + "/tasks", {
          headers: { Authorization: "Bearer " + token },
        })
      ).json();
    });
    expect(actual).toEqual(seeded);
  } finally {
    await app.close();
  }
});
