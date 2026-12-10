import { _electron as electron } from "@playwright/test";
import { mkdir, readFile, readdir, writeFile } from "node:fs/promises";
import { join, resolve } from "node:path";

const [binary, target, ollama, gguf] = process.argv.slice(2);
if (!binary || !target)
  throw new Error(
    "Usage: node scripts/test-packaged-setup.mjs WileyAI.exe new-QA-directory [http://127.0.0.1:PORT] [verified.gguf]",
  );
if (ollama && !/^http:\/\/127\.0\.0\.1:\d+$/.test(ollama))
  throw new Error("Supply an isolated loopback Ollama");
const root = resolve(target);
await mkdir(root, { recursive: true });
if ((await readdir(root)).length)
  throw new Error("Use a new, empty test directory");
const profile = join(root, "profile"),
  pictures = join(root, "screenshots"),
  cache = join(root, "uv-cache");
await mkdir(profile);
await mkdir(pictures);
const env = {
  ...process.env,
  WILEYAI_TEST: "1",
  WILEYAI_DATA_DIR: profile,
  UV_CACHE_DIR: process.env.WILEYAI_QA_UV_CACHE || cache,
  HF_HOME: join(profile, "hf-cache"),
  HF_HUB_DISABLE_IMPLICIT_TOKEN: "1",
};
delete env.UV_OFFLINE;
delete env.PYTHONPATH;
delete env.WILEYAI_DEV;
const results = [];
let app, page, connection;
const record = (step, detail) => {
  results.push({ step, detail });
  console.log(step, JSON.stringify(detail));
};
async function launch() {
  app = await electron.launch({
    executablePath: resolve(binary),
    cwd: profile,
    env,
    timeout: 45000,
  });
  page = await app.firstWindow();
  page.on("pageerror", (error) => record("renderer-error", error.message));
  connection = await page.evaluate(() => window.wiley.connection());
}
async function api(route) {
  const reply = await fetch(connection.url + route, {
    headers: { Authorization: "Bearer " + connection.token },
  });
  if (!reply.ok) throw new Error(route + ": HTTP " + reply.status);
  return reply.json();
}
async function chat(text) {
  const response = await fetch(connection.url + "/chat", {
    method: "POST",
    headers: {
      Authorization: "Bearer " + connection.token,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ text }),
  });
  return { ok: response.ok, events: await response.text() };
}
const click = (name) =>
  page.getByRole("button", { name, exact: true }).click({ timeout: 20000 });
const heading = (name) =>
  page.getByRole("heading", { name, exact: true }).waitFor();
const next = () => click("Сохранить и продолжить");
const screenshot = (name) =>
  page.screenshot({ path: join(pictures, name + ".png"), timeout: 30000 });
async function waitFor(label, operation, timeout = 120000) {
  const end = Date.now() + timeout;
  do {
    const value = await operation();
    if (value) return value;
    await new Promise((resolve) => setTimeout(resolve, 750));
  } while (Date.now() < end);
  throw new Error("Timed out: " + label);
}
async function layout(stage, resize = false) {
  const cdp = await page.context().newCDPSession(page);
  try {
    for (const [width, height] of [
      [1280, 720],
      [1366, 768],
      [1920, 1080],
    ]) {
      for (const scale of [1, 1.25, 1.5, 2]) {
        const w = Math.floor(width / scale);
        // Keep space for the Windows caption and taskbar.
        const h = Math.floor(height / scale) - 56;
        await cdp.send("Emulation.setDeviceMetricsOverride", {
          width: w,
          height: h,
          deviceScaleFactor: scale,
          mobile: false,
        });
        const state = await page.evaluate(() => {
          const scroll = document.querySelector(".setup-scroll");
          const head = document.querySelector(".setup-header");
          const foot = document.querySelector(".setup-footer");
          const primary = foot.querySelector(".primary");
          const bounds = primary.getBoundingClientRect();
          const vertical = scroll.scrollHeight > scroll.clientHeight;
          scroll.scrollTop = scroll.scrollHeight;
          return {
            width: innerWidth,
            height: innerHeight,
            vertical,
            overflow: scroll.scrollWidth - scroll.clientWidth,
            head: head.getBoundingClientRect().top >= 0,
            footer:
              bounds.bottom <= innerHeight + 1 && bounds.right <= innerWidth,
            reachable: !vertical || scroll.scrollTop > 0,
          };
        });
        if (
          state.overflow > 1 ||
          !state.head ||
          !state.footer ||
          !state.reachable
        ) {
          throw new Error(JSON.stringify({ width, height, scale, ...state }));
        }
        record("layout", {
          stage,
          physicalWidth: width,
          physicalHeight: height,
          scale,
          ...state,
        });
      }
    }
  } finally {
    await cdp.send("Emulation.clearDeviceMetricsOverride");
    await cdp.detach();
  }
  if (!resize) return;
  const main = await app.browserWindow(page);
  for (const [width, height] of [
    [480, 310],
    [900, 650],
  ]) {
    const bounds = await main.evaluate(
      (window, size) => {
        window.setSize(...size);
        return window.getSize();
      },
      [width, height],
    );
    const client = await waitFor(
      "native layout settle",
      async () => {
        const state = await page.evaluate(() => ({
          width: innerWidth,
          height: innerHeight,
          footer:
            document.querySelector(".setup-footer").getBoundingClientRect()
              .bottom <=
            innerHeight + 1,
        }));
        return (
          state.width <= bounds[0] + 1 &&
          state.height <= bounds[1] + 1 &&
          state.footer &&
          state
        );
      },
      5000,
    );
    record("native-resize", { bounds, client });
  }
}

async function installRuntime(id) {
  const state = await api("/components");
  if (state.items.find((item) => item.id === id).available) return;
  await click("Скачать и установить");
  await waitFor(
    id + " runtime",
    async () => {
      const { job } = await api("/components");
      if (job?.state === "error") throw new Error(id + ": " + job.stage);
      return job?.state === "done";
    },
    Number(process.env.WILEYAI_QA_RUNTIME_TIMEOUT || 600000),
  );
  await app.close();
  await launch();
  if (
    !(await api("/components")).items.find((item) => item.id === id).available
  )
    throw new Error("Runtime did not load after restart: " + id);
  record(id + "-runtime", "installed and loaded after restart");
}

async function installWeights(path, output, interrupt = false) {
  await click("Скачать и установить модель");
  if (interrupt) {
    await click("Пауза");
    const paused = await waitFor(
      "pause response",
      async () => {
        const { job } = await api("/components");
        return job?.component === path && job.state !== "running" && job;
      },
      20000,
    );
    if (paused.state === "paused") {
      await click("Возобновить");
      record(path + "-pause", "paused and requested resume");
    } else if (paused.state !== "done") {
      throw new Error("Download did not pause: " + paused.stage);
    }
  }
  const state = await waitFor(
    path,
    async () => {
      const { job } = await api("/components");
      if (job?.component !== path) return false;
      if (job?.state === "error") throw new Error(path + ": " + job.stage);
      return job?.state === "done" && job;
    },
    480000,
  );
  record(path, state);
  if (!(await api("/voice"))[output])
    throw new Error("Voice result missing: " + output);
}

try {
  await launch();
  await heading("Давайте познакомимся");
  await layout("welcome");
  await screenshot("01-welcome");
  const initial = await api("/voice");
  if (
    initial.installed_stt.length ||
    initial.silero_installed ||
    initial.piper_voices.some((voice) => voice.installed)
  )
    throw new Error("Fresh profile contains model weights");
  record("first-launch", { voiceWeights: initial.installed_stt.length });
  await click("Начать настройку");
  await heading("Интеллект");
  await layout("brain");
  await screenshot("02-brain");
  if (ollama) {
    await page.getByLabel("Адрес сервера модели", { exact: true }).fill(ollama);
    await page
      .getByLabel("Модель для общения", { exact: true })
      .fill("qwen3:0.6b");
    await click("Скачать выбранную модель");
    let completed = await waitFor(
      "real Ollama",
      async () => {
        const job = (await api("/jobs")).findLast(
          (job) => job.model === "qwen3:0.6b",
        );
        if (job?.status === "error") return job;
        return job?.status === "done" && job;
      },
      480000,
    ).catch((error) => ({ detail: error.message }));
    record("ollama", { status: completed.status, detail: completed.detail });
    if (completed.status !== "done" && gguf) {
      const file = resolve(gguf);
      await app.evaluate(({ dialog }, path) => {
        dialog.showOpenDialog = async () => ({
          canceled: false,
          filePaths: [path],
        });
      }, file);
      await page
        .getByLabel("Модель для общения", { exact: true })
        .fill("wiley-qa-qwen3:0.6b");
      await click("Импортировать GGUF");
      completed = await waitFor(
        "real GGUF import",
        async () => {
          const job = (await api("/jobs")).findLast(
            (job) => job.model === "wiley-qa-qwen3:0.6b",
          );
          return job && ["done", "error"].includes(job.status) && job;
        },
        240000,
      );
      record("gguf", { status: completed.status, detail: completed.detail });
    }
    if (completed.status === "done") {
      await page
        .getByText("Выбранная модель найдена.", { exact: true })
        .waitFor();
      await screenshot("02-brain");
      const reply = await chat("Ответь одним словом: проверка");
      record("local-generation", {
        finished: reply.ok && reply.events.includes('"type": "done"'),
        receivedTokens: reply.events.includes('"type": "delta"'),
      });
    }
  }
  await click("Продолжить без модели");
  await next();
  await heading("Распознавание");
  await page
    .getByLabel("Движок распознавания", { exact: true })
    .selectOption("tiny");
  await page
    .getByRole("checkbox", { name: "Настроить голосовой ввод" })
    .isChecked();
  await screenshot("03-recognition");
  await layout("recognition", true);
  if (process.env.WILEYAI_QA_LIVE === "1") {
    try {
      await installRuntime("whisper");
      await installWeights("tiny", "installed_stt", true);
      await waitFor("Whisper weights", async () =>
        (await api("/voice")).installed_stt.includes("tiny"),
      );
    } catch (error) {
      record("whisper-error", error.message);
      const cancel = page.getByRole("button", {
        name: "Отменить установку",
        exact: true,
      });
      if (await cancel.isVisible()) await cancel.click();
    }
  }
  await click("Проверить микрофон");
  await heading("Распознавание");
  let peak = 0;
  await waitFor("audio test", async () => {
    const meter = page.locator(".microphone-meter meter");
    const error = page.locator(".device-error");
    if (await error.isVisible()) {
      record("microphone", await error.innerText());
      return true;
    }
    if (await meter.isVisible()) {
      peak = await meter.evaluate((meter) => meter.value);
      return true;
    }
  });
  if (await page.locator(".microphone-meter meter").isVisible()) {
    const deadline = Date.now() + 12000;
    while (
      Date.now() < deadline &&
      (await page.locator(".microphone-meter meter").isVisible())
    ) {
      const value = await page
        .locator(".microphone-meter meter")
        .getAttribute("value", { timeout: 500 })
        .catch(() => null);
      peak = Math.max(peak, Number(value ?? 0));
      await new Promise((resolve) => setTimeout(resolve, 125));
    }
    const error = page.locator(".device-error");
    const captureFinished = !(await page
      .locator(".microphone-meter meter")
      .isVisible());
    if (!captureFinished) await click("Остановить проверку");
    record(
      "microphone-result",
      (await error.isVisible())
        ? await error.innerText()
        : { captureFinished, peak },
    );
  }
  await next();
  await heading("Озвучка");
  await page
    .getByLabel("Движок озвучки", { exact: true })
    .selectOption("silero");
  await layout("speech");
  await screenshot("04-speech");
  if (process.env.WILEYAI_QA_LIVE === "1") {
    try {
      await installRuntime("silero");
      await installWeights("silero-v5-ru", "silero_installed");
      await click("Прослушать голос");
      await page
        .getByText("Пробная фраза воспроизведена", { exact: true })
        .waitFor({ timeout: 90000 });
      record("silero-preview", "real synthesis and HTML audio completed");
      await screenshot("04-speech");
    } catch (error) {
      record("silero-error", error.message);
      const cancel = page.getByRole("button", {
        name: "Отменить установку",
        exact: true,
      });
      if (await cancel.isVisible()) await cancel.click();
    }
  }
  if ((await api("/voice")).voices.length) {
    await page
      .getByLabel("Движок озвучки", { exact: true })
      .selectOption("sapi");
    await click("Прослушать голос");
    const preview = await waitFor(
      "SAPI playback",
      async () => {
        if (
          await page
            .getByText("Пробная фраза воспроизведена", { exact: true })
            .isVisible()
        )
          return "Синтез и воспроизведение завершены";
        const error = page.locator(".setup-scroll > .error");
        return (await error.isVisible()) && error.innerText();
      },
      60000,
    );
    record("sapi", preview);
  } else record("sapi", "Windows did not enumerate system voices");
  await click("Проверить динамик");
  await waitFor(
    "output playback",
    async () =>
      await page
        .getByRole("button", { name: "Проверить динамик", exact: true })
        .isEnabled(),
  );
  await next();
  await heading("Проверка");
  const speakerStatus = page
    .locator(".setup-checklist > div")
    .filter({ has: page.getByText("Динамики", { exact: true }) })
    .locator("dd");
  record("speaker", await speakerStatus.innerText());
  await click("Назад");
  await heading("Озвучка");
  await click("Назад");
  await heading("Распознавание");
  await app.close();
  await launch();
  await heading("Распознавание");
  if (
    (await page
      .getByLabel("Движок распознавания", { exact: true })
      .inputValue()) !== "tiny"
  )
    throw new Error("ASR selection lost");
  record("relaunch", "restored step and selected model");
  await next();
  await heading("Озвучка");
  await page.getByLabel("Движок озвучки", { exact: true }).selectOption("text");
  await next();
  await heading("Проверка");
  await layout("readiness");
  await screenshot("05-readiness");
  await click("Начать общение");
  await page.locator(".setup-page").waitFor({ state: "detached" });
  await app.close();
  await launch();
  await page
    .getByRole("heading", { name: "Привет, я Уайли.", exact: true })
    .waitFor();
  const saved = JSON.parse(await readFile(join(profile, "setup.json"), "utf8"));
  const settings = await api("/settings");
  if (
    saved.active ||
    !saved.completed ||
    settings.llm_enabled ||
    settings.speak_answers
  )
    throw new Error("Optional selections were not retained");
  record("finished", {
    step: saved.step,
    model: settings.llm_enabled,
    tts: settings.speak_answers,
  });
  const message = await chat("Какая громкость?");
  const answer = message.events;
  if (
    !message.ok ||
    !answer.includes('"type": "done"') ||
    answer.includes("Модель для общения выключена")
  )
    throw new Error("Local command failed with LLM disabled");
  record("local-command", "completed with LLM disabled");
  await page
    .getByRole("button", { name: "⚙ Настройки", exact: true })
    .first()
    .click();
  await page.getByRole("tab", { name: "Данные и копии", exact: true }).click();
  await click("Открыть мастер настройки");
  await heading("Давайте познакомимся");
  record("reopen", "welcome shown after completion");
} catch (error) {
  record("failure", error.message);
  if (page && !page.isClosed()) await screenshot("failure").catch(() => {});
  process.exitCode = 1;
} finally {
  await writeFile(join(root, "results.json"), JSON.stringify(results, null, 2));
  if (app) await app.close().catch(() => {});
}
