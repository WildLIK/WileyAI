// Node --experimental-strip-types. Compare a saved, unmodified speech.ts with this checkout.
import assert from "node:assert/strict";
import { writeFile } from "node:fs/promises";
import { pathToFileURL } from "node:url";
import { resolve } from "node:path";
import * as current from "../../src/voice/speech.ts";

const [source, output] = process.argv.slice(2);
if (!source || !output) throw new Error("Specify baseline speech.ts and output JSON");
const baseline = await import(pathToFileURL(resolve(source)));
const results = [];
let guard = 0;
for (const seconds of [2, 25, 60]) {
  const count = seconds * 16000, end = count - 7201, tail = 8 * 16000;
  const frames = Array.from({ length: seconds * 50 }, (_, i) =>
    Float32Array.from({ length: 320 }, (_, j) => Math.sin((i * 320 + j) / 5) * 1.1));
  const jobs = {
    endpoint: [() => baseline.joinFrames(frames).slice(0, end),
      () => current.joinFrames(frames, 0, end)],
    smart: [() => baseline.joinFrames(frames).slice(-tail),
      () => current.joinFrames(frames, -tail)],
    wav: [() => new Uint8Array(baseline.wav(samples, 16000)),
      () => new Uint8Array(current.wav(samples, 16000))],
    rms: [() => frames.map(f => [baseline.rms(f), Math.sqrt(f.reduce((a,x) => a+x*x, 0)/f.length)]),
      () => frames.map(f => { const level = current.rms(f); return [level,level]; })],
  };
  const samples = baseline.joinFrames(frames).slice(0, end);
  for (const [key, variants] of Object.entries(jobs)) {
    assert.deepEqual(variants[0](), variants[1]());
    const rows = [[], []];
    for (let i = -10; i < (seconds === 2 ? 240 : 60); i++) {
      for (const j of i % 2 ? [1, 0] : [0, 1]) {
        const begin = performance.now();
        const value = variants[j]();
        const ms = performance.now() - begin;
        guard += value.length;
        if (i >= 0) rows[j].push(ms);
      }
    }
    results.push({ seconds, key, legacy_ms: rows[0], current_ms: rows[1] });
    console.log(key, seconds, rows.map(row => {
      const sorted = [...row].sort((a,b) => a-b);
      return [.5,.95].map(p => sorted[Math.ceil(p * row.length)-1].toFixed(4));
    }));
  }
}
await writeFile(output, JSON.stringify({ node: process.version, guard, results }), { flag: "wx" });
