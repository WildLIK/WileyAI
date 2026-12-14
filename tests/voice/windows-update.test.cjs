const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const { createHash } = require("node:crypto");
const fs = require("node:fs/promises");
const os = require("node:os");
const path = require("node:path");
const { test } = require("node:test");
const {
  createInstallerHandoff,
  launchWindowsInstaller,
} = require("../../desktop/windows-update.cjs");

const digest = "a".repeat(64);

function controller(override = {}) {
  const calls = [];
  return {
    calls,
    begin: createInstallerHandoff({
      available: () => true,
      verify: async () => { calls.push("verify"); return digest; },
      confirm: async () => { calls.push("confirm"); return true; },
      launch: async (sha) => { calls.push(["launch", sha]); return 123; },
      quit: () => { calls.push("quit"); },
      ...override,
    }),
  };
}

test("quits only after the actual installer PID is confirmed", async () => {
  let release;
  const confirmation = new Promise((resolve) => { release = resolve; });
  const c = controller({ launch: () => confirmation });
  const pending = c.begin();
  await new Promise(setImmediate);
  assert.deepEqual(c.calls, ["verify", "confirm", "verify"]);
  await assert.rejects(c.begin(), /уже/);
  release(453);
  await pending;
  assert.deepEqual(c.calls, ["verify", "confirm", "verify", "quit"]);
});

test("confirmation cancellation leaves the app running and permits a retry", async () => {
  let confirmed = false;
  const c = controller({ confirm: async () => confirmed });
  await c.begin();
  assert.deepEqual(c.calls, ["verify"]);
  confirmed = true;
  await c.begin();
  assert.deepEqual(c.calls, ["verify", "verify", "verify", ["launch", digest], "quit"]);
});

test("a refreshed offer cannot inherit an open installer confirmation", async () => {
  let current = digest, launched = false;
  const c = controller({
    verify: async () => current,
    confirm: async () => { current = "b".repeat(64); return true; },
    launch: async () => { launched = true; return 123; },
  });
  const result = await c.begin();
  assert.match(result.error, /Обновление изменилось/);
  assert.equal(launched, false);
  assert.deepEqual(c.calls, []);
});

test("launch failure after confirmation leaves the app running and permits a retry", async () => {
  let blocked = true;
  const c = controller({
    launch: (sha) => blocked
      ? launchWindowsInstaller("C:/QA", sha, async () => { throw Object.assign(new Error("spawn"), { code: "ENOENT" }); })
      : Promise.resolve(145),
  });
  const failure = await c.begin();
  assert.match(failure.error, /запустить/);
  assert.equal(failure.manual, false);
  assert.deepEqual(c.calls, ["verify", "confirm", "verify"]);
  blocked = false;
  await c.begin();
  assert.equal(c.calls.at(-1), "quit");
});

test("missing or malformed launcher acknowledgement cannot close WileyAI", async () => {
  const c = controller({ launch: () => launchWindowsInstaller("C:/QA", digest, async () => ({ stdout: "" })) });
  assert.match((await c.begin()).error, /подтвердить запуск/);
  assert.equal(c.calls.includes("quit"), false);
});

for (const [status, verified, message] of [
  ["missing", false, /не найден/],
  ["hash", false, /сумма/],
  ["access", true, /доступ/],
  ["uac", true, /UAC/],
  ["exited", true, /завершился/],
]) {
  test(`launcher reports ${status} without quitting`, async () => {
    const c = controller({ launch: () => launchWindowsInstaller("C:/QA", digest, async () => ({
      stdout: JSON.stringify({ status, verified }),
    })) });
    const failure = await c.begin();
    assert.match(failure.error, message);
    assert.equal(failure.manual, verified);
    assert.equal(failure.redownload, status === "missing" || status === "hash");
    assert.equal(c.calls.includes("quit"), false);
  });
}

const compiler = path.join(process.env.SystemRoot || "C:/Windows", "Microsoft.NET", "Framework64", "v4.0.30319", "csc.exe");

test("Windows hashes the fixed installer path, retains rejected files, and starts the verified EXE", {
  skip: process.platform !== "win32",
}, async () => {
  const base = await fs.realpath(os.tmpdir());
  const root = await fs.mkdtemp(path.join(base, "WileyAI QA кириллица "));
  try {
    const directory = path.join(root, "updates-cache");
    const installer = path.join(directory, "WileyAI-Update.exe");
    const marker = path.join(directory, "installer.started");
    await fs.mkdir(directory);
    await assert.rejects(launchWindowsInstaller(root, digest), /не найден/);
    const program = path.join(root, "probe.cs");
    await fs.writeFile(program, `
      using System.IO;
      using System.Threading;
      public static class Probe {
        public static void Main() {
          File.WriteAllText("installer.started", "started");
          Thread.Sleep(1500);
        }
      }`);
    execFileSync(compiler, ["/nologo", "/target:winexe", `/out:${installer}`, program], { cwd: root, windowsHide: true });
    const original = await fs.readFile(installer);
    let quit = false;
    const begin = createInstallerHandoff({
      available: () => true,
      verify: async () => createHash("sha256").update(original).digest("hex"),
      confirm: async () => {
        // Simulate bytes changing between backend verification and user confirmation.
        await fs.appendFile(installer, "stale download");
        return true;
      },
      launch: (sha) => launchWindowsInstaller(root, sha),
      quit: () => { quit = true; },
    });
    const rejected = await begin();
    assert.match(rejected.error, /сумма/);
    assert.equal(rejected.redownload, true);
    assert.equal(quit, false);
    assert.deepEqual(await fs.readFile(installer), Buffer.concat([original, Buffer.from("stale download")]));
    await fs.writeFile(installer, original);
    await assert.rejects(launchWindowsInstaller(root, digest), /сумма/);
    assert.deepEqual(await fs.readFile(installer), original);
    await assert.rejects(fs.stat(marker), { code: "ENOENT" });
    const pid = await launchWindowsInstaller(root, createHash("sha256").update(original).digest("hex"));
    assert.ok(pid > 0);
    for (let i = 0; i < 50; i++) {
      try { await fs.stat(marker); break; }
      catch { await new Promise((resolve) => setTimeout(resolve, 50)); }
    }
    assert.equal(await fs.readFile(marker, "utf8"), "started");
    await new Promise((resolve) => setTimeout(resolve, 1600));
  } finally {
    assert.equal(path.dirname(await fs.realpath(root)), base);
    await fs.rm(root, { recursive: true, force: true, maxRetries: 4, retryDelay: 100 });
  }
});
