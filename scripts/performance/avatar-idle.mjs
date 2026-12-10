import { _electron as electron } from "playwright";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { join, resolve } from "node:path";
import { tmpdir } from "node:os";
import { performance } from "node:perf_hooks";

const output = process.argv[2];
const stats = process.argv.includes("--stats");
if (!output) throw new Error("Pass the output JSON path");
const data = await mkdtemp(join(tmpdir(), "wiley-perf-avatar-"));
const app = await electron.launch({
  args: ["--mute-audio", "."],
  env: { ...process.env, WILEYAI_TEST:"1", WILEYAI_DATA_DIR:data },
});
const results = {errors: [], intervals: []};
try {
  const chat = await app.firstWindow();
  await chat.getByRole("heading", {name:"Привет, я Уайли."}).waitFor();
  await chat.evaluate(async (path) => {
    const {url,token}=await window.wiley.connection();
    const headers={Authorization:"Bearer "+token,"Content-Type":"application/json"};
    const settings=await (await fetch(url+"/settings",{headers})).json();
    const saved=await fetch(url+"/settings",{method:"PUT",headers,body:JSON.stringify({...settings,avatar_path:path})});
    if(!saved.ok)throw new Error("Probe profile refused avatar settings");
  }, resolve("assets/avatars/Fairy_Assistant.vrm"));
  const opening = performance.now();
  const next = app.waitForEvent("window");
  await chat.evaluate(() => window.wiley.showWindow("avatar"));
  const page = await next;
  page.on("pageerror", e => results.errors.push(e.message));
  page.on("requestfailed", req => results.errors.push([new URL(req.url()).pathname, req.failure()?.errorText]));
  const stage = page.locator(".avatar-stage");
  await page.waitForFunction(() => Number(document.querySelector(".avatar-stage")?.dataset.renderFrames) > 5,
                             null, { timeout: 18000 });
  results.first_frames_ms = performance.now() - opening;
  if (stats) await page.getByRole("button", {name:"Статистика 3D"}).click();
  async function interval(phase) {
    const read = () => stage.evaluate(e=>Number(e.dataset.renderFrames));
    const start = await read();
    await new Promise(resolve => setTimeout(resolve, 2500));
    const end = await read();
    const process = await app.evaluate(({app, BrowserWindow}) => {
      const window = BrowserWindow.getAllWindows().find(w => w.webContents.getURL().includes("view=avatar"));
      return app.getAppMetrics().filter(p => p.pid === window.webContents.getOSProcessId() || p.type === "GPU")
        .map(({type,cpu,memory})=>({type,cpu_percent:cpu.percentCPUUsage,rss_kib:memory?.workingSetSize}));
    });
    const frameStats = stats ? await stage.locator(".avatar-statistics").textContent() : undefined;
    results.intervals.push({phase, frames:end-start, process, frame_stats: frameStats});
  }
  await interval("visible");
  await app.evaluate(({BrowserWindow}) => BrowserWindow.getAllWindows().find(w=>w.webContents.getURL().includes("view=avatar")).hide());
  await new Promise(resolve => setTimeout(resolve, 400));
  await interval("hidden");
  await app.evaluate(({BrowserWindow}) => BrowserWindow.getAllWindows().find(w=>w.webContents.getURL().includes("view=avatar")).show());
  await interval("shown_again");
} catch (error) {
  results.errors.push(error.message);
  process.exitCode = 1;
} finally {
  await app.close();
  // The perf profile is disposable: never leave wileyai.db copies in TEMP.
  await rm(data, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 });
  await writeFile(output, JSON.stringify(results,null,2)+"\n", "utf8");
}
