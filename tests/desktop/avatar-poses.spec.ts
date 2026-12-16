import { test, expect, _electron as electron } from "@playwright/test";
import { mkdtemp, mkdir, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { tmpdir } from "node:os";
import { createServer } from "node:http";
import { avatarPresets } from "../../src/avatarBehavior";
import { openAvatarTest } from "./avatar-test-helper";

test("fairy poses: real chat cues, shared hover poses and global pointer including click-through", async () => {
  test.skip(
    !process.env.WILEYAI_VRM_TEST_PATH,
    "Requires the local VRM fixture",
  );
  test.setTimeout(180000);
  const server = createServer(async (req, res) => {
    res.setHeader("Content-Type", "application/json");
    if (req.method === "GET")
      res.end(JSON.stringify({ models: [{ name: "fixture" }] }));
    else {
      const chunks = [];
      for await (const chunk of req) chunks.push(chunk);
      const body = JSON.parse(Buffer.concat(chunks).toString());
      const semantic = body.messages
        ?.at(-1)
        ?.content?.includes("северное сияние");
      res.end(
        JSON.stringify({
          message: {
            content: semantic
              ? "[[avatar:surprised:joy]]\nОбсудим это подробнее."
              : "Хорошо.",
          },
          done: true,
        }) + "\n",
      );
    }
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  const address = server.address();
  if (!address || typeof address === "string")
    throw new Error("Fixture port missing");
  const data = await mkdtemp(join(tmpdir(), "wiley-avatar-poses-"));
  const app = await electron.launch({
    args: ["--mute-audio", "."],
    env: { ...process.env, WILEYAI_TEST: "1", WILEYAI_DATA_DIR: data },
  });
  try {
    await app.evaluate(() => {
      const errors: string[] = [];
      (
        globalThis as typeof globalThis & { avatarErrors: string[] }
      ).avatarErrors = errors;
      process.on("uncaughtException", (error) =>
        errors.push(error.stack || error.message),
      );
    });
    const page = await app.firstWindow();
    await expect(
      page.getByRole("heading", { name: "Привет, я Уайли." }),
    ).toBeVisible();
    await page.evaluate(
      async ({ path, port }) => {
        const { url, token } = await window.wiley.connection(),
          headers = {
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
            avatar_path: path,
            model: "fixture",
            base_url: `http://127.0.0.1:${port}`,
            speak_answers: false,
            avatar_motion: true,
            avatar_gaze: true,
            ui_motion: "full",
          }),
        });
        if (!response.ok) throw new Error("Fixture settings failed");
      },
      { path: process.env.WILEYAI_VRM_TEST_PATH!, port: address.port },
    );
    await page.reload();
    const opened = app.waitForEvent("window");
    await page
      .getByRole("button", { name: "Показать аватара", exact: true })
      .click();
    const avatar = await opened;
    await avatar.setViewportSize({ width: 480, height: 900 });
    const stage = avatar.locator(".avatar-stage");
    await expect(stage).toHaveAttribute("data-ready", "true", {
      timeout: 20000,
    });
    const errors: string[] = [];
    avatar.on("pageerror", (error) => errors.push(error.message));
    // Bound the sender's monotonic clock to one second per turn. The actual
    // conversation, IPC and avatar render still run, even on a slow runner.
    const activityClock = await page.evaluateHandle(() => {
      const own = Object.getOwnPropertyDescriptor(performance, "now");
      const now = performance.now.bind(performance);
      let ceiling = now();
      Object.defineProperty(performance, "now", {
        configurable: true,
        value: () => Math.min(now(), ceiling),
      });
      return {
        next() { ceiling += 1000; },
        restore() {
          if (own) Object.defineProperty(performance, "now", own);
          else Reflect.deleteProperty(performance, "now");
        },
      };
    });
    try {
      for (const preset of avatarPresets.slice(0, 7)) {
        await activityClock.evaluate((clock) => clock.next());
        await page.locator("textarea").fill(preset.example);
        await page
          .getByRole("button", { name: "Отправить", exact: true })
          .click();
        await expect(stage).toHaveAttribute("data-pose", preset.gesture);
        await expect(
          page.getByRole("button", { name: "Отправить", exact: true }),
        ).toBeVisible({ timeout: 20000 });
      }
      await expect.poll(async () => Number(await stage.getAttribute("data-energy"))).toBeGreaterThan(0.5);
    } finally {
      await activityClock.evaluate((clock) => clock.restore());
      await activityClock.dispose();
    }
    await page.locator("textarea").fill("Что скажешь про северное сияние?");
    await page.getByRole("button", { name: "Отправить", exact: true }).click();
    await expect(stage).toHaveAttribute("data-emotion", "surprised", { timeout: 20000 });
    await expect(stage).toHaveAttribute("data-pose", "joy");
    await expect(
      page.locator(".message.assistant .message-text").last(),
    ).toHaveText("Обсудим это подробнее.");
    expect(
      await page.evaluate(async () => {
        const { url, token } = await window.wiley.connection();
        const messages = await (
          await fetch(url + "/messages", {
            headers: { Authorization: "Bearer " + token },
          })
        ).json();
        return messages.at(-1).content;
      }),
    ).toBe("Обсудим это подробнее.");
    const tool = await openAvatarTest(app, page);
    const preview = page.locator(".companion-panel .avatar-stage");
    await expect(preview).toHaveAttribute("data-ready", "true", {
      timeout: 20000,
    });
    tool.on("pageerror", (error) => errors.push(error.message));
    const panel = tool.getByRole("region", {
      name: "Проверка эмоций и жестов",
      exact: true,
    });
    await panel.getByRole("tab", { name: "Позы феи", exact: true }).click();
    await stage
      .getByRole("button", { name: "Сбросить вид аватара", exact: true })
      .click();
    await mkdir("local/review", { recursive: true });
    for (const preset of avatarPresets) {
      await panel
        .getByRole("button", { name: preset.label, exact: true })
        .click();
      await expect(stage).toHaveAttribute("data-pose", preset.gesture);
      await expect(preview).toHaveAttribute("data-pose", preset.gesture);
      await avatar.waitForTimeout(900);
      await stage.locator("canvas").screenshot({
        path: `local/review/avatar-pose-${preset.gesture}.png`,
        omitBackground: true,
      });
      if (
        ["think", "surprise", "shy", "listen", "tired", "thumbsup"].includes(
          preset.gesture,
        )
      ) {
        const canvas = stage.locator("canvas");
        await canvas.dispatchEvent("wheel", { deltaY: -200 });
        await expect(stage).toHaveAttribute("data-zoom", "1.49");
        await canvas.dispatchEvent("wheel", { deltaY: -150 });
        await expect(stage).toHaveAttribute("data-zoom", "2.01");
        await avatar.waitForTimeout(150);
        await canvas.screenshot({
          path: `local/review/avatar-pose-detail-${preset.gesture}.png`,
          omitBackground: true,
        });
        await stage
          .getByRole("button", { name: "Сбросить вид аватара", exact: true })
          .click();
      }
    }
    await tool.screenshot({
      path: "local/review/avatar-pose-controls.png",
      omitBackground: true,
    });
    await panel.getByRole("button", { name: "Авто", exact: true }).click();
    await expect.poll(() => tool.isClosed()).toBe(true);
    await expect(stage).toHaveAttribute("data-testing", "false");
    // Isolate the pointer's contribution to head yaw from animated idle poses
    // using the real motion switch. Gaze remains enabled in this mode.
    await page.getByRole("button", { name: "⚙ Настройки", exact: true }).click();
    await page.getByRole("tab", { name: "Аватар", exact: true }).click();
    await page.getByLabel("Дыхание, движения в покое и жесты", { exact: true }).uncheck();
    const [saved, avatarSettings] = await Promise.all([
      page.waitForResponse((response) =>
        new URL(response.url()).pathname === "/settings" &&
        response.request().method() === "PUT",
      ),
      avatar.waitForResponse(async (response) =>
        new URL(response.url()).pathname === "/settings" &&
        response.request().method() === "GET" &&
        response.ok() &&
        (await response.json()).avatar_motion === false,
      ),
      page.getByRole("button", { name: "Сохранить", exact: true }).click(),
    ]);
    expect(saved.ok()).toBe(true);
    expect(await saved.json()).toMatchObject({ avatar_motion: false, avatar_gaze: true });
    expect(await avatarSettings.json()).toMatchObject({ avatar_motion: false, avatar_gaze: true });
    await expect(stage.locator(".avatar-music-status")).toContainText("движения выключены");
    await stage
      .getByRole("button", { name: "Крупный план лица", exact: true })
      .click();
    // Mock only the test Electron's cursor provider; do not move the real cursor.
    const gaze: number[] = [];
    const heads: number[] = [];
    const eyes: number[] = [];
    const canvasBounds = (await stage.locator("canvas").boundingBox())!;
    for (const [side, distance] of [
      ["left", -2],
      ["right", 2],
      ["near-right", 0.58],
      ["far-right", 0.82],
    ] as const) {
      await app.evaluate(
        ({ screen, BrowserWindow }, { canvasBounds, distance }) => {
          const window = BrowserWindow.getAllWindows().find((row) =>
            row.webContents.getURL().includes("view=avatar"),
          )!;
          const bounds = window.getContentBounds();
          const area = screen.getDisplayMatching(bounds).workArea;
          // Keep the right-side probes outside the canvas and below saturation.
          const span = Math.max(canvasBounds.width * 0.65, area.width * 0.6);
          const centerX = bounds.x + canvasBounds.x + canvasBounds.width / 2;
          const centerY = bounds.y + canvasBounds.y + canvasBounds.height / 2;
          screen.getCursorScreenPoint = () => ({
            x: centerX + distance * span,
            y: centerY,
          });
        },
        { canvasBounds, distance },
      );
      const expected = Math.max(-1, Math.min(1, distance));
      await expect
        .poll(async () =>
          Math.abs(Number(await stage.getAttribute("data-gaze-x")) - expected),
        )
        .toBeLessThan(0.12);
      // Read one actual renderer probe at a time. With idle movement off, the
      // normalized head targets 0.48 rad at full gaze.
      let sample = { gaze: 0, head: 0, eyes: 0 };
      await expect.poll(async () => {
        sample = await stage.evaluate((node) => {
          const { gazeX, headYaw, eyeYaw } = (node as HTMLElement).dataset;
          return { gaze: Number(gazeX), head: Number(headYaw), eyes: Number(eyeYaw) };
        });
        return Math.abs(sample.head - sample.gaze * 0.48);
      }).toBeLessThan(0.02);
      gaze.push(sample.gaze);
      heads.push(sample.head);
      eyes.push(sample.eyes);
      await stage.locator("canvas").screenshot({
        path: `local/review/avatar-gaze-${side}.png`,
        omitBackground: true,
      });
    }
    expect(gaze[0]).toBe(-1);
    expect(gaze[1]).toBe(1);
    expect(gaze[2]).toBeLessThan(gaze[3]);
    expect(gaze[3]).toBeLessThan(1);
    expect(heads[1] - heads[0]).toBeGreaterThan(0.7);
    expect(Math.abs(eyes[1] - eyes[0])).toBeGreaterThan(5);
    expect(heads[3] - heads[2]).toBeGreaterThan(0.03);
    await writeFile(
      "local/review/avatar-gaze-verified.json",
      JSON.stringify({ gaze, heads, eyes }),
    );
    await avatar.evaluate(() => window.wiley.clickThrough(true));
    await app.evaluate(({ screen }) => {
      screen.getCursorScreenPoint = () => ({ x: -20000, y: -20000 });
    });
    await expect(stage).toHaveAttribute("data-gaze-x", "-1.00");
    await expect(stage).toHaveAttribute("data-render", "running");
    await avatar.evaluate(() => window.wiley.clickThrough(false));
    expect(errors).toEqual([]);
    await avatar.close();
    expect(
      await app.evaluate(
        () =>
          (globalThis as typeof globalThis & { avatarErrors: string[] })
            .avatarErrors,
      ),
    ).toEqual([]);
    await writeFile(
      "local/review/avatar-poses-verified.json",
      JSON.stringify(
        avatarPresets.map(({ gesture, example }) => ({ gesture, example })),
        null,
        2,
      ),
    );
  } finally {
    await app.close();
    await new Promise<void>((resolve) => server.close(() => resolve()));
  }
});
