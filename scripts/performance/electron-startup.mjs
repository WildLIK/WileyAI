import { _electron as electron } from "playwright";
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { join, resolve } from "node:path";
import { tmpdir } from "node:os";
import { performance } from "node:perf_hooks";

const output = process.argv[2];
if (!output) throw new Error("Pass the output JSON path");
const profile = await mkdtemp(join(tmpdir(), "wiley-perf-electron-"));
await mkdir(profile, { recursive: true });
const results = [];

for (const phase of ["fresh", "repeat"]) {
  const started = performance.now();
  const app = await electron.launch({
    args: ["--mute-audio", "."],
    env: {
      ...process.env,
      WILEYAI_TEST: "1",
      WILEYAI_DATA_DIR: profile,
      WILEYAI_PYTHON: resolve(".venv/Scripts/python.exe"),
    },
    timeout: 40000,
  });
  try {
    const attached = performance.now();
    const [page, firstWindow] = await Promise.all([
      app.firstWindow(),
      app.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows().length),
    ]);
    const seen = performance.now();
    const [ready, navigation] = await Promise.all([
      page.evaluate(async () => { await window.wiley.connection(); return performance.timeOrigin + performance.now(); }),
      page.waitForFunction(() => performance.getEntriesByName("first-contentful-paint").length > 0),
    ]);
    await navigation.dispose();
    const paint = await page.evaluate(() => performance.timeOrigin + performance.getEntriesByName("first-contentful-paint")[0].startTime);
    await page.getByRole("heading", { name: "Привет, я Уайли." }).waitFor({ timeout: 20000 });
    const interactive = performance.now();
    await new Promise((done) => setTimeout(done, 2500));
    const metrics = await app.evaluate(({ app }) => app.getAppMetrics().map(({type, cpu, memory}) =>
      ({type, percent_cpu:cpu.percentCPUUsage, rss_kib:memory?.workingSetSize, private_kib:memory?.privateBytes})));
    results.push({ phase, electron_attached_ms: attached-started, first_window_observed_ms: seen-started,
      ui_contentful_ms: paint-(performance.timeOrigin+started), ipc_ready_observed_ms:ready-(performance.timeOrigin+started),
      chat_visible_ms:interactive-started, window_count_when_attached:firstWindow, electron_processes:metrics });
  } finally {
    await app.close();
  }
}
await writeFile(output, JSON.stringify(results, null, 2) + "\n", "utf8");
// The perf profile is disposable: never leave wileyai.db copies in TEMP.
await rm(profile, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 });
