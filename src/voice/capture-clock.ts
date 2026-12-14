// The capture worklet posts one block every 20 ms of graph time. Compare
// clocks twice per audio second, independently of message delivery jitter.
export function watchCaptureClock(
  context: Pick<AudioContext, "currentTime" | "state">,
  detachOutput: () => void,
  now: () => number = () => performance.now(),
) {
  let frames = 0, slow = 0;
  let previousAudio: number | undefined;
  let previousWall = 0;
  return () => {
    if (slow === 3 || frames++ % 25 !== 0) return;
    const audio = context.currentTime * 1000;
    const wall = now();
    const elapsed = previousAudio === undefined ? 0 : audio - previousAudio;
    // During a renderer stall the graph keeps advancing. Ignore suspends,
    // a burst of queued callbacks, and isolated late observations.
    const running = context.state === "running";
    slow = running && elapsed >= 350 && elapsed <= 650 && wall - previousWall - elapsed > 120
      ? slow + 1 : 0;
    previousAudio = running ? audio : undefined;
    previousWall = wall;
    if (slow === 3) detachOutput();
  };
}
