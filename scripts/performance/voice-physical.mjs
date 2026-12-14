// Opt-in Windows bench. No real microphone track ever reaches the recognizer.
// Chromium's fake-device switch also virtualizes the loudspeaker.
import { cp, readFile } from "node:fs/promises";
import { join, resolve, delimiter } from "node:path";

export async function memoryProfile(folder) {
  await cp(resolve("scripts/performance/physical-core.py"), join(folder, "sitecustomize.py"),
    { force: false, errorOnExist: true });
  return { PYTHONPATH: [folder, resolve(".")].join(delimiter), PYTHONDONTWRITEBYTECODE: "1" };
}

export async function selectSpeakers(page, folder) {
  if (await readFile(join(folder, "memory.ready"), "ascii") !== "2")
    throw new Error("Missing ephemeral databases");
  await page.evaluate(async () => {
    const devices = await navigator.mediaDevices.enumerateDevices();
    const speakers = devices.filter(d => d.kind === "audiooutput" &&
      /^(Динамики|Speakers) \(Realtek High Definition Audio\)$/i.test(d.label) &&
      !["", "default", "communications"].includes(d.deviceId));
    if (speakers.length !== 1) throw new Error("Expected one explicit Realtek speaker endpoint");
    window.qaSink = speakers[0].deviceId;
  });
}

export async function feedFixture(page, mic) {
  await page.evaluate(async b64 => {
    const { url, token } = await window.wiley.connection();
    const { audio_output_device_id: sink } = await (await fetch(url + "/settings",
      { headers: { Authorization: "Bearer " + token } })).json();
    if (!sink || !(await navigator.mediaDevices.enumerateDevices()).some(d =>
      d.deviceId === sink && d.kind === "audiooutput" &&
      /^(Динамики|Speakers) \(Realtek High Definition Audio\)$/i.test(d.label)))
      throw new Error("Wrong speaker route");
    const play = HTMLMediaElement.prototype.play;
    window.qaPlayer = [];
    HTMLMediaElement.prototype.play = function () {
      if (this.sinkId !== sink) throw new Error("Unexpected playback endpoint");
      const request = performance.now();
      const started = play.call(this);
      started.then(() => window.qaPlayer.push({ request, playing: performance.now() }), () => {});
      return started;
    };
    const pcm = new Int16Array(Uint8Array.from(atob(b64), c => c.charCodeAt(0)).buffer);
    navigator.mediaDevices.getUserMedia = async constraints => {
      if (!constraints.audio || constraints.video) throw new Error("Audio fixture only");
      const track = new MediaStreamTrackGenerator({ kind: "audio" });
      const writer = track.writable.getWriter();
      const epoch = performance.now();
      let frame = 0;
      const pump = async () => {
        while (track.readyState === "live" && frame * 10 <= performance.now() - epoch) {
          const index = (frame * 160) % pcm.length;
          const block = new AudioData({ format: "s16", sampleRate: 16000, numberOfChannels: 1,
            numberOfFrames: 160, timestamp: frame++ * 10000, data: pcm.subarray(index, index + 160) });
          try { await writer.write(block); } finally { block.close(); }
        }
        if (track.readyState === "live") setTimeout(pump, Math.max(1, epoch + frame * 10 - performance.now()));
      };
      void pump();
      return new MediaStream([track]);
    };
  }, mic.subarray(44).toString("base64"));
}

// Windows Node hrtime and IAudioCaptureClient both use QueryPerformanceCounter.
// Bound the renderer offset by bracketing its timestamp with two host reads.
export async function clockPair(page) {
  let best;
  const now = () => Number(process.hrtime.bigint()) / 1e6;
  for (let n = 0; n < 7; ++n) {
    const a = now();
    const renderer = await page.evaluate(() => performance.now());
    const b = now();
    if (!best || b - a < best.rtt) best = { offset: (a + b) / 2 - renderer, rtt: b - a, renderer };
  }
  return best;
}
