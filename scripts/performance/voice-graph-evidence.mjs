/** A switch must have happened before at least one full retained observation. */
export function qualifyGraphPair(turns, cadence) {
  let retainedLag = 0;
  let detached = 0;
  for (let i = 2; i < turns.length; i++) {
    const { graph: before, phase: previous } = turns[i - 1];
    const { graph: after, phase } = turns[i];
    if (!before || !after || !Number.isInteger(before.graphId) || !Number.isFinite(before.firstFrame) ||
        before.graphId !== after.graphId || before.firstFrame !== after.firstFrame || previous !== phase ||
        before.inputState !== "live" || after.inputState !== "live" ||
        !Number.isInteger(before.pcmFrames) || !Number.isInteger(after.pcmFrames) ||
        after.pcmFrames <= before.pcmFrames ||
        before.outputState !== after.outputState) continue;
    if (phase === "legacy" && before.outputState === "connected" &&
        before.outputDisconnects === 0 && after.outputDisconnects === 0 &&
        Number.isFinite(before.driftAt) && cadence[i]?.captured - cadence[i]?.rendered > 120)
      retainedLag++;
    if (phase === "capture" && before.outputState === "detached" &&
        before.outputDisconnects === 1 && after.outputDisconnects === 1 &&
        Number.isFinite(before.detachedAt) && before.inputAtDetach === "live" &&
        before.pcmFrames > before.pcmAtDetach && cadence[i]?.captureFrames > 0)
      detached++;
  }
  return { retainedLag, detached, qualified: retainedLag > 0 && detached > 0 };
}
