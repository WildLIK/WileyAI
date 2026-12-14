const { test } = require("node:test");
const assert = require("node:assert/strict");

const graph = { graphId: 1, inputState: "live", firstFrame: 10, pcmFrames: 200,
  outputState: "connected", outputDisconnects: 0 };
const moved = { graphId: 2, inputState: "live", inputAtDetach: "live", pcmAtDetach: 75,
  firstFrame: 42, pcmFrames: 250, detachedAt: 48, outputState: "detached", outputDisconnects: 1 };
const baseline = { phase: "legacy", graph: { ...graph, driftAt: 12 } };
const capture = { phase: "capture", graph: moved };
const points = [{}, {}, { captured: 900, rendered: 584 }, {}, { captureFrames: 29 }];
const turns = [{ phase: "cold" }, baseline, { ...baseline, graph: { ...baseline.graph, pcmFrames: 310 } },
  capture, { ...capture, graph: { ...moved, pcmFrames: 455 } }];

test("paired evidence requires both retained lag and a native detach with later frames", async () => {
  const { qualifyGraphPair } = await import("../../scripts/performance/voice-graph-evidence.mjs");
  const check = (entries, timings = points) => qualifyGraphPair(entries, timings).qualified;
  assert.ok(check(turns));
  assert.equal(check([...turns.slice(0, 3), ...Array(2).fill({ phase: "capture", graph })]), false);
  assert.equal(check([...turns.slice(0, 4), { phase: "capture", graph: { ...moved, firstFrame: 49 } }]), false);
  assert.equal(check([...turns.slice(0, 4), { phase: "capture", graph: { ...moved, pcmFrames: 455, inputState: "ended" } }]), false);
  assert.equal(check([...turns.slice(0, 4), capture]), false);
  assert.equal(check([...turns.slice(0, 2), { ...baseline, graph: { ...graph, pcmFrames: undefined } },
    ...turns.slice(3)]), false);
  assert.equal(check(turns, points.map((p, i) => i === 2 ? { captured: 581, rendered: 584 } : p)), false);
  assert.equal(check(turns, points.map((p, i) => i === 4 ? { captureFrames: 0 } : p)), false);
});
