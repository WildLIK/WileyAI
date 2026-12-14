import { microphoneConstraints, microphoneError } from "./devices.ts";
import { watchCaptureClock } from "./capture-clock.ts";

export interface Capture {
  sampleRate: number;
  start(
    onFrame: (frame: Float32Array) => void,
    onError: (error: Error) => void,
  ): Promise<void>;
  stop(): Promise<void>;
}

export class Microphone implements Capture {
  sampleRate = 16000;
  private stream: MediaStream | null = null;
  private pendingInput: Promise<MediaStream | null> | null = null;
  private context: AudioContext | null = null;
  private source: MediaStreamAudioSourceNode | null = null;
  private node: AudioWorkletNode | null = null;
  private filters: BiquadFilterNode[] = [];
  private generation = 0;
  private deviceId: string;
  constructor(
    deviceId = "",
    private music = false,
    private rawDiagnostic = false,
  ) {
    this.deviceId = deviceId;
  }
  captureInfo() {
    const track = this.stream?.getAudioTracks()[0];
    return (
      track && {
        label: track.label,
        muted: track.muted,
        enabled: track.enabled,
        matchesSelection:
          !this.deviceId || track.getSettings().deviceId === this.deviceId,
        deviceRate: track.getSettings().sampleRate,
        pcmRate: this.sampleRate,
        context: this.context?.state,
      }
    );
  }

  async start(
    onFrame: (frame: Float32Array) => void,
    onError: (error: Error) => void,
  ) {
    const generation = ++this.generation;
    try {
      const constraints = this.rawDiagnostic
        ? {
            audio: {
              ...(this.deviceId ? { deviceId: { exact: this.deviceId } } : {}),
              channelCount: 1,
              echoCancellation: false,
              noiseSuppression: false,
              autoGainControl: false,
            },
          }
        : microphoneConstraints(this.deviceId, this.music);
      const input = navigator.mediaDevices.getUserMedia(constraints).then((stream) => {
        if (generation !== this.generation) {
          stream.getTracks().forEach((track) => track.stop());
          return null;
        }
        this.stream = stream;
        return stream;
      });
      this.pendingInput = input;
      const stream = await input.finally(() => {
        if (this.pendingInput === input) this.pendingInput = null;
      });
      if (!stream || generation !== this.generation) return;
      stream.getAudioTracks().forEach((track) =>
        track.addEventListener(
          "ended",
          () => {
            if (generation === this.generation)
              onError(
                new Error(
                  "Микрофон отключён. Подключите его и начните разговор заново.",
                ),
              );
          },
          { once: true },
        ),
      );
      const context = new AudioContext({ sampleRate: 16000 });
      this.context = context;
      await context.audioWorklet.addModule(
        new URL("./microphone-worklet.js", import.meta.url).href,
      );
      if (generation !== this.generation) return;
      this.sampleRate = context.sampleRate;
      const node = new AudioWorkletNode(context, "wiley-microphone");
      this.node = node;
      const source = context.createMediaStreamSource(stream);
      this.source = source;
      // If Chromium slowed its silent sink, keep the same input, processor
      // and partial frame. An unconnected worklet is pulled automatically.
      const checkClock = watchCaptureClock(context, () => node.disconnect(context.destination));
      node.port.onmessage = (event) => {
        if (generation !== this.generation) return;
        checkClock();
        onFrame(event.data as Float32Array);
      };
      node.onprocessorerror = () =>
        onError(
          new Error("Аудиопроцессор остановился. Начните разговор заново."),
        );
      if (this.music) {
        const high = context.createBiquadFilter();
        high.type = "highpass";
        high.frequency.value = 100;
        const low = context.createBiquadFilter();
        low.type = "lowpass";
        low.frequency.value = 6500;
        this.filters = [high, low];
        source.connect(high).connect(low).connect(node);
      } else source.connect(node);
      // The worklet outputs silence. The microphone is never monitored to speakers.
      node.connect(context.destination);
      await context.resume();
    } catch (error) {
      if (generation === this.generation) await this.stop();
      throw microphoneError(error);
    }
  }

  async stop() {
    this.generation++;
    const pendingInput = this.pendingInput;
    this.stream?.getTracks().forEach((track) => track.stop());
    this.stream = null;
    this.source?.disconnect();
    this.source = null;
    this.filters.forEach((filter) => filter.disconnect());
    this.filters = [];
    if (this.node) {
      this.node.port.onmessage = null;
      this.node.onprocessorerror = null;
      this.node.disconnect();
      this.node.port.close();
      this.node = null;
    }
    const context = this.context;
    this.context = null;
    try {
      if (context && context.state !== "closed") await context.close();
    } finally {
      await pendingInput?.catch(() => {});
    }
  }
}
