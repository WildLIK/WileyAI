import assert from "node:assert/strict";
import test from "node:test";
import { liveOrder, turnStatus, applyTurn } from "../../src/liveBarState.ts";

test("voice and music coexist and actionable failures take priority", () => {
  const voice = { stage: "recognizing", source: "GigaAM" } as const;
  const music = { stage: "unknownMusic", source: "Android" } as const;
  const failure = { stage: "permission", source: "Android" } as const;
  assert.deepEqual(liveOrder([music, null, voice, failure]), [failure, voice, music]);
  assert.match(turnStatus(music).why, /медиасесси/);
  assert.equal(turnStatus(voice).progress, undefined);
});

test("turn callbacks are scoped and terminal states cannot restart a request", () => {
  const initial = applyTurn(null, { id: "1", stage: "routing", source: "WileyAI" }, true);
  const next = applyTurn(initial, { id: "2", stage: "routing", source: "WileyAI" }, true);
  assert.equal(applyTurn(next, { id: "1", stage: "generating", source: "Ollama" }), next);
  const offline = applyTurn(next, { id: "2", stage: "disconnected", source: "WileyAI" });
  assert.equal(applyTurn(offline, { id: "2", stage: "generating", source: "Ollama" }), offline);
  assert.equal(turnStatus(offline!).priority > turnStatus(next!).priority, true);
  const cancelled = applyTurn(next, { id: "2", stage: "cancelled", source: "WileyAI" });
  assert.equal(applyTurn(cancelled, { id: "2", stage: "generating", source: "Ollama" }), cancelled);
});

test("fresh windows start empty and progress is grounded in an actual total", () => {
  const request = { id: "q", stage: "routing", source: "", startedAt: 10 } as const;
  const update = { id: "q", stage: "generating", source: "Qwen", startedAt: 20 } as const;
  assert.equal(applyTurn(null, update), null);
  const active = applyTurn(request, update);
  assert.equal(active?.startedAt, 10);
  const done = applyTurn(active, { id: "q", stage: "done", source: "" });
  assert.deepEqual(liveOrder([done]), []);
  assert.equal(applyTurn(done, update), done);
  assert.equal(turnStatus({ stage: "downloading", source: "Vosk", progress: { current: 2, total: 8 } }).progress, 25);
  assert.equal(turnStatus({ stage: "downloading", source: "Vosk", progress: { current: 2, total: 0 } }).progress, undefined);
});
