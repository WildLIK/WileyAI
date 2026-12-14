import assert from "node:assert/strict";
import test from "node:test";
import { watchCaptureClock } from "../../src/voice/capture-clock.ts";

function probe() {
  const context: Pick<AudioContext, "currentTime" | "state"> = {
    currentTime: 0,
    state: "running",
  };
  let audio = 0, wall = 0, switches = 0;
  const tick = watchCaptureClock(context, () => switches++, () => wall);
  tick();
  return {
    window(wallMs: number, graphMs = 500, state: AudioContextState = "running") {
      wall += wallMs;
      audio += graphMs;
      Object.assign(context, { currentTime: audio / 1000, state });
      for (let frame = 0; frame < 25; frame++) tick();
      return switches;
    },
  };
}

test("capture keeps its graph when the renderer stalls but audio time advances", () => {
  const clock = probe();
  for (let i = 0; i < 80; i++) assert.equal(clock.window(500), 0);
  assert.equal(clock.window(775, 775), 0);
  assert.equal(clock.window(225, 225), 0);
  assert.equal(clock.window(3000, 0, "suspended"), 0);
  assert.equal(clock.window(500), 0);
});

test("capture detaches a silent output only after sustained clock drift, once per opening", () => {
  const clock = probe();
  for (const delta of [765, 755, 500, 760, 745]) assert.equal(clock.window(delta), 0);
  assert.equal(clock.window(770), 1);
  for (let i = 0; i < 10; i++) assert.equal(clock.window(770), 1);
  const reopened = probe();
  for (const delta of [770, 770, 500, 500]) assert.equal(reopened.window(delta), 0);
});
