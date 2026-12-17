// Run only on a disposable Windows VM after a real NSIS install.
import { _electron as electron } from "@playwright/test";
import assert from "node:assert/strict";
import { cp, mkdir, mkdtemp, readFile, rename, rm, writeFile } from "node:fs/promises";
import { join, resolve, dirname } from "node:path";
import { cpus, tmpdir } from "node:os";
import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
import { randomBytes, createHash } from "node:crypto";
import { once } from "node:events";

const [binary, work, mode, pairsArgument] = process.argv.slice(2);
const pairs = Number(pairsArgument);
const root = resolve(work);
const application = resolve(binary);
const exeDirectory = dirname(application);
const project = resolve(import.meta.dirname, "..");
const unpacked = mode === "unpacked" || mode === "unpacked-bench";
assert.equal(application, unpacked
  ? join(project, "local", "releases", "win-unpacked", "WileyAI.exe")
  : join(root, "Установка Уайли", "WileyAI.exe"));
assert.ok(root.startsWith(resolve(unpacked ? tmpdir() : process.env.RUNNER_TEMP) + "\\"));
const marker = "WileyAI N07.1 upgrade fixture";
const profile = join(root, "Стенд Уайли");
const worker = join(exeDirectory, "resources", "backend", "mcp-worker", "wiley-mcp-research.exe");
const savedWorker = worker + ".qa";
const python = join(project, ".venv", "Scripts", "python.exe");

async function launch(data, rust) {
  await mkdir(data, { recursive: true });
  const clean = Object.fromEntries(Object.entries(process.env)
    .filter(([name]) => !/^WILEYAI_/i.test(name)));
  const env = {
    ...clean, WILEYAI_TEST: "1", WILEYAI_DATA_DIR: data,
    WILEYAI_PACKAGED_MCP_RUST: rust ? "1" : "0",
    PATH: join(process.env.SystemRoot, "System32"),
    TEMP: data, TMP: data, TMPDIR: data,
  };
  return electron.launch({
    executablePath: application, cwd: data, env, args: ["--mute-audio"], timeout: 60000,
  });
}

async function connection(app) {
  const page = await app.firstWindow({ timeout: 30000 });
  await page.waitForFunction(async () => Boolean(await window.wiley?.connection()),
    null, { timeout: 45000 });
  const { url, token } = await page.evaluate(() => window.wiley.connection());
  assert.equal(new URL(url).hostname, "127.0.0.1");
  return async (route, method = "GET", data, binary = false) => {
    const headers = { Authorization: "Bearer " + token };
    if (data && !(data instanceof FormData)) headers["Content-Type"] = "application/json";
    const label = method + " " + route.split("?")[0];
    let response;
    try {
      response = await fetch(url + route, {
        method, headers, body: data instanceof FormData ? data : JSON.stringify(data),
        signal: AbortSignal.timeout(20000),
      });
    } catch (error) {
      throw new Error(label + " failed: " + error.name, { cause: error });
    }
    if (!response.ok) throw new Error(label + " failed: " + response.status);
    return binary ? response.arrayBuffer() : response.json();
  };
}

async function monitor(pid) {
  const sensor = spawn(python, [join(project, "scripts", "performance", "installed-process-tree.py"), String(pid)],
    { stdio: ["pipe", "pipe", "inherit"], windowsHide: true });
  const ended = once(sensor, "close");
  const lines = createInterface({ input: sensor.stdout })[Symbol.asyncIterator]();
  assert.equal((await lines.next()).value, "ready");
  return async () => {
    sensor.stdin.end("x");
    const { value } = await lines.next();
    assert.equal((await ended)[0], 0);
    return JSON.parse(value);
  };
}

async function docs(api) {
  const chat = (await api("/conversations", "POST", { title: "Synthetic document comparison" })).id;
  const search = "?conversation_id=" + encodeURIComponent(chat);
  const ids = [];
  for (const [file, value] of [["roof.txt", 24], ["yard.txt", 18], ["lab.txt", 20]]) {
    const form = new FormData();
    form.set("file", new Blob(["Solar panels produced " + value + " kWh."], { type: "text/plain" }), file);
    ids.push((await api("/documents" + search, "POST", form)).id);
  }
  return { ids, search };
}

async function turn(api, { ids, search: query }, confirm = true) {
  const id = randomBytes(16).toString("hex");
  const path = "/plans/research/" + id;
  const start = performance.now();
  const goal = await api("/plans/research" + query, "POST", {
    id, document_ids: ids, topic: "solar panels", allow_comparison: true,
  });
  assert.equal(goal.status, "ready");
  const review = await api(path + "/run" + query, "POST");
  assert.equal(review.status, "confirmation", review.reason);
  const reviewMs = performance.now() - start;
  for (const expected of ["24 kWh", "18 kWh", "20 kWh"]) {
    assert.ok(review.preview.text.includes(expected));
  }
  const semanticDigest = createHash("sha256").update(review.preview.text).digest("hex");
  if (!confirm) return { id, semanticDigest, reviewMs };
  const confirmation = { digest: review.preview.digest };
  const receipt = await api(path + "/confirm" + query, "POST", confirmation);
  const receiptMs = performance.now() - start;
  assert.equal(receipt.status, "completed");
  assert.deepEqual(await api(path + "/confirm" + query, "POST", confirmation), receipt);
  return { receiptMs, reviewMs, semanticDigest };
}

async function preservation(write) {
  const app = await launch(profile, false);
  try {
    const api = await connection(app);
    if (write) {
      await api("/settings", "PUT", { ui_theme: "ice" });
      await api("/memories", "POST", { text: marker, category: "fact" });
      await api("/notes", "POST", { title: marker, content: marker });
    }
    assert.equal((await api("/settings")).ui_theme, "ice");
    assert.ok(JSON.stringify(await api("/memories")).includes(marker));
    assert.ok(JSON.stringify(await api("/notes")).includes(marker));
    const health = await api("/health");
    console.log("Installed version and preserved fixture:", health.version);
    if (write) assert.equal(health.version, "0.14.59");
    else {
      const expected = JSON.parse(await readFile(join(project, "release-version.json"), "utf8"));
      assert.equal(health.version, expected.version);
      const built = JSON.parse(await readFile(join(exeDirectory, "resources", "build-info.json"), "utf8"));
      assert.equal(built.git_commit, process.env.GITHUB_SHA);
      assert.equal(built.git_dirty, false);
    }
  } finally {
    await app.close();
  }
}

async function smoke() {
  const data = await mkdtemp(join(root, "restart-"));
  let app = await launch(data, true);
  try {
    const api = await connection(app);
    const scope = await docs(api);
    const draft = await turn(api, scope, false);
    assert.deepEqual(await api("/notes" + scope.search), []);
    await app.close();
    app = await launch(data, true);
    const after = await connection(app);
    const target = "/plans/research/" + draft.id;
    const run = await after(target + scope.search);
    assert.equal(run.status, "confirmation");
    const receipt = await after(target + "/confirm" + scope.search, "POST", { digest: run.preview.digest });
    assert.equal(receipt.status, "completed");
    assert.equal((await after("/notes" + scope.search)).length, 1);
  } finally {
    await app.close();
  }

  await rename(worker, savedWorker);
  try {
    const fixture = await mkdtemp(join(root, "fallback-"));
    const victim = await launch(fixture, true);
    try {
      const api = await connection(victim);
      const scope = await docs(api);
      await turn(api, scope);
      assert.equal((await api("/notes" + scope.search)).length, 1);
    } finally {
      await victim.close();
    }
  } finally {
    await rename(savedWorker, worker);
  }
}

async function speech(api, engine = "sapi") {
  const started = performance.now();
  const data = Buffer.from(await api("/voice/synthesize", "POST", {
    text: engine === "piper"
      ? "Уайли проверяет голосовой отклик. Это короткая фраза для локальной озвучки."
      : "Wiley voice integration. This is a fixed local test sentence for speech synthesis.",
    engine, voice: engine === "piper" ? "dmitri" : "",
  }, true));
  assert.equal(data.subarray(0, 4).toString("ascii"), "RIFF");
  assert.ok(data.length > 44);
  return performance.now() - started;
}

async function closeDuringMcp() {
  const data = await mkdtemp(join(root, "close-"));
  const app = await launch(data, true);
  let hold;
  try {
    const api = await connection(app);
    const scope = await docs(api);
    const id = randomBytes(16).toString("hex");
    const goal = await api("/plans/research" + scope.search, "POST", {
      id, document_ids: scope.ids, topic: "solar panels", allow_comparison: true,
    });
    assert.equal(goal.status, "ready");

    hold = spawn(python, [join(project, "scripts", "performance", "installed-process-tree.py"),
      String(app.process().pid), worker], { stdio: ["pipe", "pipe", "inherit"], windowsHide: true });
    const ended = once(hold, "close");
    const timeline = createInterface({ input: hold.stdout })[Symbol.asyncIterator]();
    assert.equal((await timeline.next()).value, "ready");
    const pending = api("/plans/research/" + id + "/run" + scope.search, "POST").catch(() => null);
    assert.equal((await timeline.next()).value, "held");
    await app.close();
    hold.stdin.end("x");
    assert.equal(JSON.parse((await timeline.next()).value).worker_gone, true);
    assert.equal((await ended)[0], 0);
    await pending;

    const restarted = await launch(data, true);
    try {
      const backend = await connection(restarted);
      assert.deepEqual(await backend("/notes" + scope.search), []);
      const route = "/plans/research/" + id;
      const checkpoint = await backend(route + scope.search);
      assert.equal(checkpoint.status, "ready");
      assert.equal(checkpoint.steps[0].status, "verified");
      const draft = await backend(route + "/run" + scope.search, "POST");
      assert.equal(draft.status, "confirmation");
      const confirmation = { digest: draft.preview.digest };
      const receipt = await backend(route + "/confirm" + scope.search, "POST", confirmation);
      assert.equal(receipt.status, "completed");
      assert.deepEqual(await backend(route + "/confirm" + scope.search, "POST", confirmation), receipt);
      assert.equal((await backend("/notes" + scope.search)).length, 1);
    } finally {
      await restarted.close();
    }
    console.log("Closed with active MCP IPC. Worker exited and restart produced no duplicate note.");
  } finally {
    if (hold && !hold.stdin.destroyed) hold.stdin.end();
    await app.close().catch(() => {});
  }
}

function cpuTicks() {
  let total = 0, idle = 0;
  for (const { times } of cpus()) {
    total += Object.values(times).reduce((sum, value) => sum + value, 0);
    idle += times.idle;
  }
  return { total, idle };
}

async function voiceInstall(api, route, body) {
  await api(route, "POST", body);
  const end = performance.now() + 180000;
  do {
    const { job } = await api("/components");
    if (job?.state === "done") return;
    if (job?.state !== "running") throw new Error("Component job " + (job?.state || "missing"));
    await new Promise((done) => setTimeout(done, 1000));
  } while (performance.now() < end);
  await api("/components/cancel", "POST");
  throw new Error("Component job timed out");
}

async function preflightVoice() {
  const data = await mkdtemp(join(root, "speech-reference-"));
  let app = await launch(data, false);
  let sapiError;
  try {
    await speech(await connection(app));
    console.log("SAPI preflight returned WAV.");
    return { engine: "sapi" };
  } catch (error) {
    if (!String(error.message).startsWith("POST /voice/synthesize failed:")) throw error;
    sapiError = String(error.message);
    console.warn("Installed SAPI unavailable: " + sapiError);
  } finally {
    await app.close();
  }

  app = await launch(data, false);
  try {
    await voiceInstall(await connection(app), "/components/piper/install");
    await app.close();
    app = await launch(data, false);
    const api = await connection(app);
    await voiceInstall(api, "/setup/voice/download", { model: "piper-dmitri" });
    await speech(api, "piper");
    console.log("Piper preflight returned WAV with the catalogued dmitri model.");
    return { engine: "piper", assets: data, sapiError };
  } catch (error) {
    const blocked = sapiError + " | Piper: " + String(error.message);
    console.warn("BLOCKED: installed speech probe: " + blocked);
    return { blocked };
  } finally {
    await app.close();
  }
}

async function bench() {
  assert.ok(Number.isInteger(pairs) && pairs >= 1 && pairs <= 60);
  const results = [];
  const voice = await preflightVoice();
  for (let pair = 0; pair < pairs; pair++) {
    const block = {};
    for (const variant of pair % 2 ? ["rust", "python"] : ["python", "rust"]) {
      const data = await mkdtemp(join(root, "bench-"));
      if (voice.assets) {
        for (const relative of ["components/piper", "models/piper/dmitri"]) {
          await cp(join(voice.assets, relative), join(data, relative), { recursive: true });
        }
      }
      const t0 = performance.now();
      const app = await launch(data, variant === "rust");
      try {
        const api = await connection(app);
        const health = await api("/health");
        const startupMs = performance.now() - t0;
        const scope = await docs(api);
        // Keep the idle window and the settings identical in both modes.
        const idleStart = cpuTicks();
        await new Promise((done) => setTimeout(done, 1000));
        const idleEnd = cpuTicks();
        const systemBusy = 1 - (idleEnd.idle - idleStart.idle) / Math.max(1, idleEnd.total - idleStart.total);
        const stop = await monitor(app.process().pid);
        const start = performance.now();
        const rows = [];
        let tree, elapsedMs;
        try {
          for (let sample = 0; sample < 5; sample++) rows.push(await turn(api, scope));
          elapsedMs = performance.now() - start;
        } finally {
          tree = await stop();
        }
        assert.ok(tree.samples && tree.peak_rss_bytes);
        if (variant === "python") assert.deepEqual(tree.rust_images, []);
        else assert.ok(tree.rust_images.every((image) => image === worker.toLowerCase()));
        assert.equal((await api("/notes" + scope.search)).length, 5);
        const voiceRows = [];
        if (!voice.blocked) {
          await speech(api, voice.engine);
          for (let i = 0; i < 3; i++) {
            const aloneMs = await speech(api, voice.engine);
            const [concurrentMs, document] = await Promise.all([speech(api, voice.engine), turn(api, scope)]);
            voiceRows.push({ aloneMs, concurrentMs, document });
          }
          assert.equal((await api("/notes" + scope.search)).length, 8);
        }
        block[variant] = { startupMs, elapsedMs, systemBusy, tree, rows, voiceRows, voiceUnavailable: Boolean(voice.blocked), version: health.version };
      } finally {
        await app.close();
      }
      await rm(data, { recursive: true, force: true, maxRetries: 5 });
    }
    assert.deepEqual(block.python.rows.map((row) => row.semanticDigest), block.rust.rows.map((row) => row.semanticDigest));
    assert.deepEqual(block.python.voiceRows.map((row) => row.document.semanticDigest),
      block.rust.voiceRows.map((row) => row.document.semanticDigest));
    results.push(block);
    await writeFile(join(root, "installed-pairs.json"), JSON.stringify({
      cpu: cpus()[0]?.model, logical: cpus().length, revision: process.env.GITHUB_SHA,
      voiceEngine: voice.engine, voiceBlocked: voice.blocked, sapiError: voice.sapiError, pairs: results,
    }, null, 2));
    console.log("Paired installed block %d/%d, Rust observed in block: %s", pair + 1, pairs, block.rust.tree.rust_images.length > 0);
  }
  assert.ok(results.some((block) => block.rust.tree.rust_images.length));
}

if (mode === "unpacked-bench") await bench();
else if (unpacked) {
  await smoke();
  await closeDuringMcp();
} else if (mode === "clean") await smoke();
else if (mode === "seed") await preservation(true);
else if (mode === "probe") {
  await preservation(false);
  await smoke();
  await closeDuringMcp();
  await bench();
} else throw new Error("Specify seed or probe");
