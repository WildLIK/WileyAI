// Event bookkeeping in isolation. Excludes React, playback and server costs.
import { writeFile } from "node:fs/promises";
import assert from "node:assert/strict";
import { VoiceTrace, turnMetrics } from "../../src/voice/diagnostics.ts";

const sink = new VoiceTrace();
const stages = ["speech_started", "pause_detected", "utterance_finalized", "stt_started", "stt_completed",
  "activation_accepted", "request_dispatched", "core_timing", "action_confirmed", "tts_requested",
  "tts_received", "response_started", "play_requested", "tts_playing", "turn_completed"];
const rows = [];
for (let i = -100; i < 1000; i++) {
  const requestId = crypto.randomUUID();
  const t = performance.now();
  for (const stage of stages) {
    sink.add(stage, { requestId, endLagMs: stage === "utterance_finalized" ? 560 : undefined,
      core: stage === "core_timing" ? { action_begin_ms: 10, action_confirmed_ms: 14 } : undefined });
  }
  const metrics = turnMetrics(sink.events, requestId);
  const elapsed = performance.now() - t;
  assert.equal(metrics.actionMs, 4);
  assert.ok(metrics.playbackMs >= 560);
  if (i >= 0) rows.push(elapsed);
}
assert.equal(sink.events.length, 80);
await writeFile(process.argv[2], JSON.stringify({ node: process.version, stages, milliseconds: rows }), { flag: "wx" });
rows.sort((a, b) => a - b);
console.log("ms for one turn min/median/p95/p99/max", rows[0], (rows[499] + rows[500]) / 2, rows[949], rows[989], rows[999]);
