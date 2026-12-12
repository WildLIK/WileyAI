// Isolated Electron session. No real capture, playback, credentials or user settings.
import { _electron as electron } from "playwright";
import { mkdtemp, writeFile } from "node:fs/promises";
import { join, resolve } from "node:path";
import { spawn } from "node:child_process";
import { once } from "node:events";

const root = process.argv[2];
if (!root) throw new Error("Specify an existing QA directory");
const profile = await mkdtemp(join(resolve(root), "desktop-"));
console.log(profile);
const python = resolve(".venv/Scripts/python.exe");
const started = performance.now();
const app = await electron.launch({
  args: ["--mute-audio", "--use-fake-device-for-media-stream", "."],
  env: { ...process.env, WILEYAI_TEST: "1", WILEYAI_DATA_DIR: profile,
    WILEYAI_TEST_PROFILE_DIR: join(profile, "electron"), WILEYAI_PYTHON: python },
});
const data = { attached_ms: performance.now() - started };
async function sample(name, length, interval) {
  const sampler = spawn(python, ["scripts/performance/voice_resources_probe.py",
    String(app.process().pid), String(length), join(profile, name + ".jsonl"),
    "--interval", String(interval)], { stdio: "inherit", windowsHide: true });
  const [code] = await once(sampler, "exit");
  if (code !== 0) throw new Error("Sampler failed");
}
try {
  const chat = await app.firstWindow();
  await chat.evaluate(async () => { await window.wiley.connection(); });
  data.connection_ms = performance.now() - started;
  await chat.getByRole("heading", { name: "Привет, я Уайли." }).waitFor({ timeout: 30000 });
  data.visible_ms = performance.now() - started;
  console.log(data);
  if (process.argv.includes("--idle")) {
    await app.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows().forEach(w => w.hide()));
    await sample("idle", 900, 5);
  } else {
    await chat.evaluate(async path => {
      const { url, token } = await window.wiley.connection();
      const headers = { Authorization: "Bearer " + token, "Content-Type": "application/json" };
      const config = await (await fetch(url + "/settings", { headers })).json();
      const response = await fetch(url + "/settings", { method: "PUT", headers,
        body: JSON.stringify({ ...config, avatar_path: path }) });
      if (!response.ok) throw new Error("QA settings rejected");
    }, resolve("assets/avatars/Fairy_Assistant.vrm"));
    const opening = app.waitForEvent("window");
    await chat.evaluate(() => window.wiley.showWindow("avatar"));
    const avatar = await opening;
    await avatar.waitForFunction(() => Number(document.querySelector(".avatar-stage")?.dataset.renderFrames) > 5);
    for (const phase of ["visible", "hidden", "resumed"]) {
      await app.evaluate(({ BrowserWindow }, hide) => {
        const w = BrowserWindow.getAllWindows().find(w => w.webContents.getURL().includes("view=avatar"));
        if (hide) w.hide(); else w.showInactive();
      }, phase === "hidden");
      await new Promise(done => setTimeout(done, 800));
      const frames = () => avatar.locator(".avatar-stage").evaluate(el => Number(el.dataset.renderFrames));
      const first = await frames();
      await sample(phase, 30, 1);
      data[phase] = { frames: (await frames()) - first };
    }
  }
} finally {
  await writeFile(join(profile, "desktop.json"), JSON.stringify(data, null, 2));
  await app.close();
}
