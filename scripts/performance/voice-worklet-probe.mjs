// An isolated, silent check of the actual worklet and clock detector. No model or real microphone.
import { _electron as electron } from "playwright";
import { createHash } from "node:crypto";
import { mkdtemp, readdir, readFile, writeFile } from "node:fs/promises";
import { createServer } from "node:http";
import { join, resolve } from "node:path";
import { watchCaptureClock } from "../../src/voice/capture-clock.ts";

export async function graphPreflight(root, seconds, coarseClock = false) {
  if (!Number.isInteger(seconds) || seconds < 6 || seconds > 50)
    throw new Error("Specify a bounded 6..50 second window per mode");
  const folder = await mkdtemp(join(resolve(root), "graph-"));
  const names = (await readdir("dist/assets")).filter(name => /^microphone-worklet-.*\.js$/.test(name));
  if (names.length !== 1) throw new Error("Expected one built microphone worklet");
  const worklet = await readFile(join("dist/assets", names[0]));
  const server = createServer((request, response) => {
    if (request.url === "/worklet.js") {
      response.setHeader("Content-Type", "application/javascript");
      return response.end(worklet);
    }
    if (request.url === "/") {
      response.setHeader("Content-Type", "text/html");
      return response.end("<!doctype html><meta charset=utf-8><title>WileyAI graph QA</title>");
    }
    response.writeHead(404).end();
  });
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  const appJs = join(folder, "preflight.cjs");
  const address = "http://127.0.0.1:" + server.address().port;
  await writeFile(appJs, "const {app,BrowserWindow}=require('electron');\n" +
    "app.setPath('userData',__dirname+'/profile');\n" +
    "app.whenReady().then(()=>{const w=new BrowserWindow({show:false});" +
    "w.once('ready-to-show',()=>w.showInactive());w.loadURL(" + JSON.stringify(address) + ");});");
  let app;
  try {
    app = await electron.launch({
      args: [...(coarseClock ? ["--disable-highres-timer"] : []),
        "--autoplay-policy=no-user-gesture-required", appJs],
    });
    const page = await app.firstWindow();
    await page.waitForURL(address + "/");
    const result = await page.evaluate(async ({ seconds, source }) => {
      // Playwright evaluates this page without a CSP. Checked-in clock logic only.
      const watch = new Function("return (" + source + ")")();
      const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
      const rows = [];
      for (const [mode, injected] of [["legacy", true], ["adaptive", true],
                                     ["legacy", false], ["adaptive", false]]) {
        const ctx = new AudioContext({ sampleRate: 16000 });
        const track = new MediaStreamTrackGenerator({ kind: "audio" });
        const writer = track.writable.getWriter();
        const reader = new MediaStreamTrackProcessor({ track }).readable.getReader();
        let deliveredSource = 0;
        const graph = {
          mode, injected, events: [], clock: [], frames: 0, samples: 0,
          driftAt: null, detachAt: null, outputState: "unconnected",
          inputAtDetach: null, framesAtDetach: null, closed: null,
        };
        rows.push(graph);
        const event = name => graph.events.push([name, performance.now()]);
        const epoch = performance.now();
        const empty = new Int16Array(160);
        const source = ctx.createMediaStreamSource(new MediaStream([track]));
        let timer, done = false;
        try {
          await ctx.audioWorklet.addModule("/worklet.js");
          const node = new AudioWorkletNode(ctx, "wiley-microphone", { numberOfOutputs: 1 });
          const nativeTime = () => ctx.currentTime;
          const clock = {
            get currentTime() { return injected ? graph.frames * .0143 : nativeTime(); },
            get state() { return ctx.state; },
          };
          const check = watch(clock, () => {
            graph.driftAt = performance.now();
            event("requested");
            if (mode === "legacy") return;
            node.disconnect(ctx.destination); // Native call must return before classification.
            graph.detachAt = performance.now();
            graph.framesAtDetach = graph.frames;
            graph.inputAtDetach = track.readyState;
            graph.outputState = "detached";
            event("detached");
          });
          source.connect(node);
          node.connect(ctx.destination);
          graph.outputState = "connected";
          event("connected");
          node.port.onmessage = ({ data }) => {
            ++graph.frames;
            graph.samples += data.length;
            check();
            if (graph.frames % 25 === 1)
              graph.clock.push([performance.now(), nativeTime() * 1000, clock.currentTime * 1000,
                                deliveredSource, graph.frames]);
          };
          await ctx.resume();
          void (async () => {
            for (;;) {
              const { value, done } = await reader.read();
              if (done) return;
              deliveredSource += value.numberOfFrames;
              value.close();
            }
          })();
          let frame = 0;
          async function pump() {
            while (!done && frame * 10 <= performance.now() - epoch) {
              const block = new AudioData({ format: "s16", sampleRate: 16000, numberOfChannels: 1,
                numberOfFrames: 160, timestamp: frame++ * 10000, data: empty });
              try { await writer.write(block); } finally { block.close(); }
            }
            if (!done) timer = setTimeout(pump, Math.max(1, epoch + frame * 10 - performance.now()));
          }
          void pump().catch(() => { if (!done) event("writer_error"); });
          await sleep(injected ? 4500 : seconds * 1000);
          graph.input = track.readyState;
          graph.sourceSamples = deliveredSource;
          graph.contextState = ctx.state;
          if (!graph.frames || graph.input !== "live" || graph.events.some(e => e[0] === "writer_error"))
            throw new Error("Incomplete input");
          graph.framesAfterDetach = graph.framesAtDetach === null ? 0 : graph.frames - graph.framesAtDetach;
          node.port.close();
          source.disconnect();
          node.disconnect();
        } finally {
          done = true;
          clearTimeout(timer);
          track.stop();
          await reader.cancel();
          await ctx.close();
          graph.closed = performance.now();
          graph.inputAfterClose = track.readyState;
        }
      }
      return { rows, visibility: document.visibilityState };
    }, { seconds, source: watchCaptureClock.toString() });
    result.coarseClock = coarseClock;
    result.workletSha256 = createHash("sha256").update(worklet).digest("hex");
    await writeFile(join(folder, "preflight.json"), JSON.stringify(result, null, 2), { flag: "wx" });
    const injected = result.rows.filter(g => g.injected);
    if (!injected.every(g => g.driftAt) || injected[0].detachAt !== null ||
        injected[1].inputAtDetach !== "live" || injected[1].framesAfterDetach < 25)
      throw new Error("Injected graph control failed");
    console.log(folder, result.rows.map(g => ({
      mode: g.mode, injected: g.injected, frames: g.frames,
      requested: g.driftAt !== null, detached: g.detachAt !== null, after: g.framesAfterDetach,
    })));
  } finally {
    try { if (app) await app.close(); }
    finally { server.closeAllConnections(); server.close(); }
  }
}
