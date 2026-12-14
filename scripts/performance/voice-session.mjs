// Run after npm run build. File-backed Chromium microphone, isolated real core and muted output.
// Only known synthetic input is allowed through, with app and media control explicitly disabled.
import { _electron as electron } from "playwright";
import { createHash } from "node:crypto";
import { spawn } from "node:child_process";
import { cp, mkdtemp, readdir, readFile, writeFile } from "node:fs/promises";
import { join, resolve } from "node:path";
import { setTimeout as sleep } from "node:timers/promises";

const [root, wavDir, n = "30"] = process.argv.slice(2);
if (wavDir === "--graph-preflight") {
  const { graphPreflight } = await import("./voice-worklet-probe.mjs");
  await graphPreflight(root, Number(n), process.argv.includes("--coarse-clock"));
  process.exit(0);
}
// Explicit device check only. No conversation, transcription, playback, model,
// level, device label or sample export. Both graphs consume the same live track.
if (wavDir === "--device-clock") {
  const folder = await mkdtemp(join(resolve(root), "clock-"));
  const modules = (await readdir("dist/assets")).filter(name => /^microphone-worklet-.*\.js$/.test(name));
  if (modules.length !== 1) throw new Error("Build the app before the clock check");
  const app = await electron.launch({
    args: ["."],
    env: { ...process.env, WILEYAI_TEST: "1", WILEYAI_DATA_DIR: folder, HF_HUB_OFFLINE: "1",
      WILEYAI_TEST_PROFILE_DIR: join(folder, "electron"), WILEYAI_PYTHON: resolve(".venv/Scripts/python.exe") },
  });
  try {
    const page = await app.firstWindow();
    await page.getByRole("heading", { name: "Привет, я Уайли." }).waitFor();
    const permitted = await app.evaluate(({ systemPreferences }) =>
      systemPreferences.getMediaAccessStatus("microphone") === "granted");
    if (!permitted) throw new Error("No existing microphone access");
    const result = await page.evaluate(async module => {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: {
        channelCount: 1, autoGainControl: false, echoCancellation: false, noiseSuppression: false,
      } });
      const graphs = [];
      try {
        for (const outputs of [1, 0]) {
          const context = new AudioContext({ sampleRate: 16000 });
          const graph = { context, outputs, frames: 0, times: [] };
          graphs.push(graph);
          await context.audioWorklet.addModule("/assets/" + module);
          const node = new AudioWorkletNode(context, "wiley-microphone", { numberOfOutputs: outputs });
          graph.node = node;
          graph.source = context.createMediaStreamSource(stream);
          graph.source.connect(node);
          if (outputs) node.connect(context.destination); // Original worklet writes silence only.
          node.port.onmessage = () => {
            if (++graph.frames % 29 === 0) graph.times.push([performance.now(), context.currentTime]);
          };
          await context.resume();
        }
        await new Promise(resolve => setTimeout(resolve, 70000));
        if (stream.getAudioTracks()[0].readyState !== "live" || graphs.some(g => g.frames < 1500))
          throw new Error("Incomplete capture");
        return { visibility: document.visibilityState,
          graphs: graphs.map(({ outputs, frames, times }) => ({ outputs, frames, times })) };
      } finally {
        stream.getTracks().forEach(track => track.stop());
        await Promise.all(graphs.map(g => g.context.close()));
      }
    }, modules[0]);
    await writeFile(join(folder, "clock.json"), JSON.stringify(result), { flag: "wx" });
    console.log(folder, result.graphs.map(g => g.frames));
  } finally {
    await app.close();
  }
  process.exit(0);
}
const both = process.argv.includes("--compare");
const withAvatar = both || process.argv.includes("--avatar-only");
const withMusic = both || process.argv.includes("--music-only");
const compare = withAvatar || withMusic;
const dialog = process.argv.includes("--dialog");
const cadence = process.argv.includes("--cadence");
const trackClock = process.argv.includes("--track-clock");
const coarseClock = process.argv.includes("--coarse-clock");
const legacyOutput = process.argv.includes("--legacy-output");
const inputOnly = process.argv.includes("--input-only");
const paired = process.argv.includes("--paired-graphs");
const requireDetach = process.argv.includes("--require-detach");
if (requireDetach && (!paired || inputOnly || !trackClock))
  throw new Error("--require-detach needs paired blocks with an adaptive output");
const physical = process.argv.includes("--physical");
if (physical && (process.platform !== "win32" || dialog || withMusic || !cadence || !trackClock))
  throw new Error("Physical output requires Windows, --cadence --track-clock and command mode");
const bench = physical && await import("./voice-physical.mjs");
// Allow headroom for packet/ambient exclusions in the external microphone arm.
const blockSize = process.argv.includes("--long-blocks") ? (physical ? 18 : 16) : 8;
if (!paired && blockSize !== 8) throw new Error("--long-blocks requires --paired-graphs");
if ((trackClock || coarseClock || legacyOutput || inputOnly || paired) && !cadence)
  throw new Error("Clock measurement requires --cadence");
if (coarseClock && (process.platform !== "win32" || dialog))
  throw new Error("Timer comparison is for Windows synthetic commands only");
if (!paired && inputOnly && legacyOutput) throw new Error("Select one capture graph");
const port = Number(process.env.WILEYAI_QA_LOCAL_PORT);
if (dialog && (compare || !Number.isInteger(port) || port < 1024 || port > 65535))
  throw new Error("Run voice_local.py --voice-clips with an isolated Ollama process");
const repeats = Number(n);
if (!root || !wavDir || !Number.isInteger(repeats) || repeats < 1 || repeats > 200)
  throw new Error("Specify QA directory, synthetic WAV directory of voice-turn.py and 1..200 cycles");
if (paired && (compare || dialog || repeats % blockSize !== 0))
  throw new Error("Use --paired-graphs without avatar, music or dialogue and a whole number of blocks");
const phases = paired ? ["capture", "legacy"] : compare ? [withAvatar ? "hidden" : "suspended",
  ...withAvatar ? ["avatar"] : [], ...withMusic ? ["music"] : []] : ["normal"];
const count = 1 + repeats * phases.length;
const folder = await mkdtemp(join(resolve(root), "session-"));
console.log(folder);
const source = await readFile(join(wavDir, dialog ? "local.wav" : "music.wav"));
const hash = createHash("sha256").update(source).digest("hex");
if (physical && hash !== "9d64ae0ad3b888b97bdd421ff85abcdaeea4f44341feff907d1d8e0c6cdd3e6c")
  throw new Error("Physical trials require the verified N01 synthetic command fixture");
if (source.toString("ascii", 0, 4) !== "RIFF" || source.readUInt32LE(24) !== 16000 ||
    source.readUInt16LE(22) !== 1 || source.readUInt16LE(34) !== 16 || source.length > 96044)
  throw new Error("Expected short 16 kHz mono s16le WAV from voice-turn.py");
const period = dialog ? 17 : 5.2;
const mic = Buffer.alloc(44 + period * 32000);
source.copy(mic, 0, 0, 44);
source.copy(mic, 44 + 32000, 44);
mic.writeUInt32LE(mic.length - 8, 4);
mic.writeUInt32LE(mic.length - 44, 40);
const file = join(folder, "stimulus.wav");
if (!physical) await writeFile(file, mic, { flag: "wx" });
for (const model of ["gigaam/v3-e2e-rnnt", "piper/irina"])
  await cp(resolve("data/models", model), join(folder, "models", model), { recursive: true, errorOnExist: true, force: false });
const python = resolve(".venv/Scripts/python.exe");
const app = await electron.launch({
  args: [...(physical ? ["--disable-http-cache"] :
    ["--mute-audio", "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
      "--use-file-for-fake-audio-capture=" + file]),
    ...(coarseClock ? ["--disable-highres-timer"] : []),
    "."],
  env: { ...process.env, WILEYAI_TEST: "1", WILEYAI_DATA_DIR: folder, HF_HUB_OFFLINE: "1",
    ...(physical && await bench.memoryProfile(folder)),
    WILEYAI_TEST_PROFILE_DIR: join(folder, "electron"), WILEYAI_PYTHON: python },
});
const log = { hash, period, count, withAvatar, withMusic, trackClock, coarseClock, legacyOutput, inputOnly, paired, blockSize,
  turns: [], blocked: 0, sent: 0, error: null };
const save = () => writeFile(join(folder, "session.json"), JSON.stringify(log, null, 2));
try {
  if (coarseClock && !await app.evaluate(({ app }) => app.commandLine.hasSwitch("disable-highres-timer")))
    throw new Error("Electron did not receive the requested timer switch");
  const page = await app.firstWindow();
  const ready = () => page.getByRole("heading", { name: "Привет, я Уайли." }).waitFor();
  await ready();
  if (physical) await bench.selectSpeakers(page, folder);
  await page.evaluate(async ({ path, modelUrl }) => {
    const { url, token } = await window.wiley.connection();
    const headers = { Authorization: "Bearer " + token, "Content-Type": "application/json" };
    const settings = await (await fetch(url + "/settings", { headers })).json();
    const response = await fetch(url + "/settings", { method: "PUT", headers, body: JSON.stringify({
      ...settings, voice_diagnostics: true, conversation_vad: "auto", stt_environment: "normal",
      ...(window.qaSink && { audio_output_device_id: window.qaSink }),
      conversation_wake_required: false, conversation_barge_in: false, conversation_listen_while_thinking: false,
      conversation_smart_turn: false, conversation_endpoint_mode: "commands", tts_voice: "irina",
      tts_engine: "piper", stt_model: "gigaam-v3", action_speech: "brief", music_player: "auto",
      llm_enabled: !!modelUrl, intent_gate: false, allow_app_open: false, allow_audio_control: false,
      ...(modelUrl ? { provider: "ollama", base_url: modelUrl, model: "qwen3:0.6b", context_tokens: 2048,
        response_tokens: 256, temperature: 0, search_enabled: false, fast_model: "",
        personality: "Ответь одним коротким предложением по-русски.", response_style: "concise",
        command_understanding: false, plan_understanding: false, task_understanding: false,
        semantic_commands: false } : {}),
      avatar_path: path, openvoice_enabled: false,
    }) });
    const check = await (await fetch(url + "/settings", { headers })).json();
    if (!response.ok || check.allow_audio_control !== false || check.allow_app_open !== false ||
        check.llm_enabled !== !!modelUrl || check.stt_model !== "gigaam-v3" || check.tts_engine !== "piper" ||
        (modelUrl && (check.provider !== "ollama" || check.base_url !== modelUrl || check.model !== "qwen3:0.6b")))
      throw new Error("Unsafe QA settings");
  }, { path: resolve("assets/avatars/Fairy_Assistant.vrm"), modelUrl: dialog ? "http://127.0.0.1:" + port : "" });
  await page.reload();
  await ready();
  if (physical) await bench.feedFixture(page, mic);
  // Optional, virtual device only. Observe scheduling without copying audio,
  // storing VAD probabilities, altering handlers or inferring acoustic onset.
  if (cadence) await page.evaluate(({ trackClock, legacyOutput, inputOnly }) => {
    const Worklet = window.AudioWorkletNode, WorkerClass = window.Worker;
    const rows = window.qaCadence = [];
    window.qaLegacy = legacyOutput;
    let tail, workletAt, scoredAt, lastEpoch;
    let trackMs = 0, sourceMs, contextMs = 0, posted = 0, activeTrack;
    const captureGraphs = window.qaGraphs = [];
    // Independent source clock. Opt in because a second reader may affect scheduling.
    // Close each AudioData immediately. Never send or persist its samples.
    if (trackClock) {
      const get = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
      navigator.mediaDevices.getUserMedia = async constraints => {
        const stream = await get(constraints);
        const [track] = stream.getAudioTracks();
        activeTrack = track;
        const reader = new MediaStreamTrackProcessor({ track }).readable.getReader();
        void (async () => {
          while (true) {
            const { value, done } = await reader.read();
            if (done) return;
            trackMs += value.numberOfFrames * 1000 / value.sampleRate;
            sourceMs = value.timestamp / 1000;
            value.close();
          }
        })();
        return stream;
      };
    }
    window.AudioWorkletNode = class extends Worklet {
      constructor(context, name, options) {
        const legacy = window.qaLegacy;
        const terminal = name === "wiley-microphone" && !legacy && inputOnly;
        super(context, name, terminal ? { ...options, numberOfOutputs: 0 } : options);
        if (name !== "wiley-microphone") return;
        if (this.numberOfOutputs !== Number(!terminal)) throw new Error("Unexpected graph");
        tail = workletAt = scoredAt = lastEpoch = undefined;
        contextMs = posted = 0;
        const track = activeTrack;
        const prior = captureGraphs.at(-1);
        const ready = window.qaReadiness = { prepare: window.qaReadiness.prepare,
          graphId: captureGraphs.length + 1, reopenedAt: prior ? performance.now() : undefined,
          outputs: this.numberOfOutputs, legacy, terminal, pcmFrames: 0, pcmSamples: 0,
          inputState: track?.readyState ?? "unobserved",
          outputState: terminal ? "terminal" : "unconnected", outputDisconnects: 0 };
        captureGraphs.push(ready);
        context.addEventListener("statechange", () => {
          ready.contextState = context.state;
          if (context.state === "closed") {
            ready.closedAt = performance.now();
            ready.inputState = track?.readyState ?? "unobserved";
          }
        });
        // Reproduce the fixed terminal graph or retain the N01 connection.
        // The default arm runs the actual microphone's own clock check.
        const connect = this.connect.bind(this);
        const disconnect = this.disconnect.bind(this);
        this.connect = (...args) => {
          const toOutput = args[0] === context.destination;
          if (toOutput && terminal) return args[0];
          const result = connect(...args);
          if (toOutput) {
            ready.connected = true;
            ready.connectedAt = performance.now();
            ready.outputState = "connected";
          }
          return result;
        };
        this.disconnect = (...args) => {
          if (args[0] === context.destination) {
            ready.driftAt = performance.now();
            if (legacy || terminal) return;
            const result = disconnect(...args);
            ready.detachedAt = performance.now();
            ready.pcmAtDetach = ready.pcmFrames;
            ready.inputAtDetach = track?.readyState ?? "unobserved";
            ready.outputState = "detached";
            ready.outputDisconnects++;
            return result;
          }
          return disconnect(...args);
        };
        let frameMs = 0, minimum = Infinity;
        this.port.addEventListener("message", ({ data }) => {
          const now = performance.now();
          ready.firstFrame ??= now;
          ready.lastFrame = now;
          ready.pcmFrames++;
          ready.pcmSamples += data.length;
          ready.inputState = track?.readyState ?? "unobserved";
          ready.contextState = context.state;
          contextMs = context.currentTime * 1000;
          ready.audioMs = contextMs;
          ready.sourceMs = sourceMs ?? null;
          frameMs += data.length * 1000 / context.sampleRate;
          // Relative queue age on the audio clock, not absolute capture latency.
          const ahead = contextMs - frameMs;
          minimum = Math.min(minimum, ahead);
          if (tail) {
            tail.captureFrames++;
            tail.workletBacklog = Math.max(tail.workletBacklog, ahead - minimum);
            if (workletAt !== undefined) tail.captureGap = Math.max(tail.captureGap, now - workletAt);
          }
          workletAt = now;
        });
      }
    };
    window.Worker = class extends WorkerClass {
      constructor(url, options) {
        super(url, options);
        if (!String(url).includes("vad-worker")) return;
        const pending = new Map();
        const post = this.postMessage.bind(this);
        this.postMessage = (data, ...rest) => {
          if (data.reset) pending.clear();
          if (data.audio) {
            pending.set(data.id, performance.now());
            posted = pending.size;
          }
          post(data, ...rest);
        };
        this.addEventListener("message", ({ data }) => {
          if (!Number.isFinite(data.score)) return;
          const now = performance.now();
          const sent = pending.get(data.id);
          pending.delete(data.id);
          if (data.epoch !== lastEpoch) tail = undefined;
          lastEpoch = data.epoch;
          // Same continuation threshold as EndpointDetector, restricted to this QA fixture.
          if (data.score >= .35) {
            tail = { at: now, contextMs, trackMs, sourceMs, captureFrames: 0, captureGap: 0,
              scoredFrames: 0, scoreGap: 0, inferenceMax: 0, queueMax: 0, pendingMax: 0,
              workletBacklog: 0, visibility: document.visibilityState, focused: document.hasFocus() };
          } else if (tail) {
            tail.scoredFrames++;
            tail.pendingMax = Math.max(tail.pendingMax, posted);
            tail.queueMax = Math.max(tail.queueMax, now - sent - data.milliseconds);
            tail.scoreGap = Math.max(tail.scoreGap, now - scoredAt);
            tail.inferenceMax = Math.max(tail.inferenceMax, data.milliseconds);
          }
          scoredAt = now;
        });
      }
    };
    window.qaReadiness = {};
    const send = window.fetch;
    window.fetch = function (...args) {
      const ready = window.qaReadiness;
      if (String(args[0]).endsWith("/voice/prepare")) ready.prepare = performance.now();
      if (String(args[0]).endsWith("/voice/prepare/piper")) {
        ready.prefetch = performance.now();
        return send.apply(this, args).then(response => {
          ready.completed = performance.now();
          response.clone().json().then(body => { ready.loaded = body.prepared === true; }).catch(() => {});
          return response;
        });
      }
      if (String(args[0]).endsWith("/voice/transcribe")) {
        if (tail) {
          const { at, ...stats } = tail, now = performance.now();
          rows.push({ ...stats, toSubmit: now - at, afterScore: now - scoredAt,
            rendered: contextMs - tail.contextMs, captured: trackMs - tail.trackMs,
            sourceDelta: trackClock ? sourceMs - tail.sourceMs : undefined });
        } else rows.push(null);
        tail = undefined;
      }
      return send.apply(this, args);
    };
  }, { trackClock, legacyOutput, inputOnly });
  let avatar;
  if (withAvatar) {
    const opening = app.waitForEvent("window");
    await page.evaluate(() => window.wiley.showWindow("avatar"));
    avatar = await opening;
    await avatar.waitForFunction(() => Number(document.querySelector(".avatar-stage")?.dataset.renderFrames) > 5);
  }
  if (withMusic) {
    // A looping, synthetic music bed on the muted output. It does not enter the mic WAV.
    await page.evaluate(async () => {
      const context = new AudioContext();
      const track = context.createBufferSource();
      const rate = context.sampleRate;
      const music = context.createBuffer(1, rate * 4, rate);
      const channel = music.getChannelData(0);
      for (let i = 0; i < channel.length; i++) {
        const time = i / rate;
        const pitch = [220, 196, 165, 196][Math.floor(time)];
        channel[i] = .025 * Math.sin(Math.PI * (time % 1)) *
          [1, 1.25, 1.5].reduce((v, k) => v + Math.sin(2 * Math.PI * pitch * time * k), 0);
      }
      track.buffer = music;
      track.loop = true;
      track.connect(context.destination);
      await context.suspend();
      track.start();
      window.qaMusic = context;
    });
  }
  const frames = async () => avatar && avatar.locator(".avatar-stage").evaluate(el => Number(el.dataset.renderFrames));
  // Rotate order every three trials to limit bias from thermal drift and growth of the QA history.
  const phaseAt = i => {
    if (i === 0) return "cold";
    if (paired) {
      // ABBA or BAAB with --legacy-output. The cold session uses the first graph.
      const block = Math.floor((i - 1) / blockSize) % 4;
      const useLegacy = block === 0 || block === 3 ? legacyOutput : !legacyOutput;
      return useLegacy ? "legacy" : "capture";
    }
    return phases[(i - 1 + Math.floor((i - 1) / phases.length)) % phases.length];
  };
  const prepare = async phase => {
    if (!compare) return;
    if (withAvatar) await app.evaluate(({ BrowserWindow }, visible) => {
      const w = BrowserWindow.getAllWindows().find(w => w.webContents.getURL().includes("view=avatar"));
      if (visible) w.showInactive(); else w.hide();
    }, phase === "avatar");
    if (withMusic) await page.evaluate(async active => {
      if (active) await window.qaMusic.resume(); else await window.qaMusic.suspend();
    }, phase === "music");
  };
  await prepare("cold");
  let lastFrames = await frames();
  await page.route("**/chat", route => {
    const message = route.request().postDataJSON();
    const allowed = dialog ? /^объясни,? что такое инерция[.!?]?$/iu : /^следующий трек[.!?]?$/iu;
    if (!allowed.test(message.text)) {
      log.blocked++;
      (log.rejectedLengths ??= []).push(String(message.text).length);
      return route.abort();
    }
    log.sent++;
    return route.continue();
  });
  // Full TTS playback can outlast the microphone fixture period by many seconds.
  const budgetMs = dialog ? count * 90000 : 30000 + count * (period * 1000 + 500);
  const sampler = spawn(python, ["scripts/performance/voice_resources_probe.py", String(app.process().pid),
    String(10 + budgetMs / 1000), join(folder, "resources.jsonl"), "--interval", "1"],
    { stdio: "inherit", windowsHide: true });
  sampler.on("exit", code => { if (code) console.error("Resource sampler failed", code); });
  if (physical) log.clocks = [await bench.clockPair(page)];
  await page.getByRole("button", { name: "Начать разговор", exact: true }).click();
  const turns = new Map(), finished = new Set();
  const terminal = ["turn_completed", "request_failed", "stt_empty", "stt_failed", "stt_rejected",
                    "activation_rejected", "utterance_rejected", "request_cancelled", "tts_failed"];
  const deadline = performance.now() + budgetMs;
  let progress = performance.now();
  while (log.turns.length < count && performance.now() < deadline) {
    await sleep(250);
    const events = await page.locator("li[data-voice-event]").evaluateAll(items => items.map(({ dataset: d }) => ({
      name: d.voiceEvent, id: d.voiceRequest, atMs: Number(d.atMs),
      endLagMs: d.endLagMs && Number(d.endLagMs), firstPcmMs: d.pcmMs && Number(d.pcmMs),
      core: d.core && JSON.parse(d.core),
    })));
    for (const e of events) {
      if (!e.id || finished.has(e.id)) continue;
      if (!turns.has(e.id)) turns.set(e.id, []);
      const row = turns.get(e.id);
      if (!row.some(x => e.atMs === x.atMs && e.name === x.name)) row.push(e);
      if (dialog && e.name === "tts_playing" && log.turns.length === 1 && log.stopAt === undefined) {
        log.stopAt = await page.evaluate(() => performance.now());
        await page.getByRole("button", { name: "■ Остановить озвучку", exact: true }).click({ timeout: 5000 });
        await page.waitForFunction(() => /Ожидаю|Слушаю|Жду/.test(document.querySelector(".conversation-phase")?.textContent || ""),
          null, { timeout: 5000 });
        log.stopToReadyMs = await page.evaluate(() => performance.now()) - log.stopAt;
      }
      if (!terminal.includes(e.name)) continue;
      const names = row.map(v => v.name);
      const interrupt = dialog && log.turns.length === 1;
      const valid = ["speech_started", "utterance_finalized", "stt_started", "stt_completed", "request_dispatched",
        "tts_requested", "tts_received", "play_requested", "tts_playing", interrupt ? "request_cancelled" : "turn_completed"]
        .every(name => names.includes(name)) && !names.includes("action_confirmed") &&
        (interrupt || row.some(e => e.core && (!dialog || e.core.model_first_ms >= e.core.model_begin_ms))) &&
        row.some(v => v.firstPcmMs !== undefined) && row.some(v => v.endLagMs !== undefined);
      const now = await frames();
      const musicSeconds = withMusic && await page.evaluate(() => window.qaMusic.currentTime);
      log.turns.push({ valid, phase: interrupt ? "interrupt" : phaseAt(log.turns.length), row, musicSeconds,
        frames: withAvatar ? now - lastFrames : undefined });
      if (cadence) Object.assign(log, await page.evaluate(() =>
        ({ cadence: window.qaCadence, readiness: window.qaReadiness })));
      if (physical) {
        log.clocks.push(await bench.clockPair(page));
        log.player = await page.evaluate(() => window.qaPlayer);
        if (log.player.length !== log.turns.length) throw new Error("Ambiguous player timing");
      }
      if (cadence) log.turns.at(-1).graph = log.readiness;
      const expectedLegacy = log.turns.length === 1 ? legacyOutput : phaseAt(log.turns.length - 1) === "legacy";
      if (cadence && (log.readiness.legacy !== (paired ? expectedLegacy : legacyOutput)
          || Boolean(log.readiness.connected) === log.readiness.terminal))
        throw new Error("Graph differs from assigned condition");
      lastFrames = now;
      if (paired && log.turns.length < count && (log.turns.length - 1) % blockSize === 0) {
        // Restart even at B/B boundaries. Both arms share the same warm core,
        // profile, WAV and renderer, and pay the same number of microphone opens.
        (log.sessions ??= []).push(log.readiness);
        await page.getByRole("button", { name: "Завершить разговор", exact: true }).click();
        await page.evaluate(legacy => { window.qaLegacy = legacy; }, phaseAt(log.turns.length) === "legacy");
        await page.getByRole("button", { name: "Начать разговор", exact: true }).click();
      }
      if (log.turns.length < count) await prepare(phaseAt(log.turns.length));
      if (!valid || log.turns.length === 1) console.log(log.turns.length, valid, names.join(" "));
      finished.add(e.id);
      progress = performance.now();
      await save();
    }
    if (performance.now() - progress > (dialog ? 90000 : 24000)) {
      log.incomplete = events;
      throw new Error("No completed turn. Events: " + events.map(e => e.name).join(" "));
    }
  }
  await page.getByRole("button", { name: "Завершить разговор", exact: true }).click();
  if (cadence) {
    log.cadence = await page.evaluate(() => window.qaCadence);
    log.graphs = await page.evaluate(() => window.qaGraphs);
    if (log.cadence.length !== count || log.cadence.some(row => !row))
      throw new Error("Missing VAD timing samples");
  }
  log.unfinished = [...turns.entries()].filter(([id]) => !finished.has(id)).map(([, row]) => row);
  if (log.blocked || log.sent !== count || log.turns.length !== count || log.turns.some(t => !t.valid))
    throw new Error("Incomplete turns, see session.json");
  if (requireDetach) {
    const { qualifyGraphPair } = await import("./voice-graph-evidence.mjs");
    log.graphQualification = qualifyGraphPair(log.turns, log.cadence);
    if (!log.graphQualification.qualified)
      throw new Error("No contrast between native detachment and a retained lagging graph");
  }
  console.log("Complete", log.turns.length);
} catch (error) {
  log.error = error.name;
  throw error;
} finally {
  await save();
  await app.close();
}
