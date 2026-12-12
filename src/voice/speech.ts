export type SpeechOptions = {
  threshold?: number;
  silenceMs?: number;
  minimumSpeechMs?: number;
  maximumSpeechMs?: number;
  preRollMs?: number;
  noiseCalibrationMs?: number;
};

export type SpeechHandover = {
  frames: Float32Array[];
  speaking: boolean;
  voicedMs: number;
  silenceMs: number;
};
export type SpeechFinalization = {
  sequence: number; accepted: boolean; durationMs: number; voicedMs: number;
  reason: "pause" | "maximum" | "smart_complete" | "silence_limit";
};

export function rms(samples: Float32Array): number {
  let sum = 0;
  for (let i = 0; i < samples.length; ++i) sum += samples[i] * samples[i];
  return Math.sqrt(sum / Math.max(samples.length, 1));
}

/** Legacy bounded RMS gate, retained as the explicit and failure fallback. */
export class SpeechSegmenter {
  readonly sampleRate: number;
  readonly options: Required<SpeechOptions>;
  private preRoll: Float32Array[] = [];
  private frames: Float32Array[] = [];
  private duration = 0;
  private speechDuration = 0;
  private silence = 0;
  private noiseFloor = 0.002;
  private calibratedMs = 0;
  private calibration: number[] = [];
  /** Recent frame levels (about 3 s), kept while speaking too: a minimum statistic of noise. */
  private levels: number[] = [];
  isSpeaking = false;
  lastLevel = 0;
  lastEndPauseMs = 0;
  finalization: SpeechFinalization | null = null;
  get durationMs() { return this.duration; }
  get pauseMs() { return this.silence; }

  /** Continue an already verified phrase; do not re-detect its quiet beginning. */
  resume(value: SpeechHandover) {
    this.reset();
    if (value.speaking) {
      this.frames = [...value.frames];
      this.duration = this.frames.reduce((sum, frame) => sum + frame.length, 0) / this.sampleRate * 1000;
      this.speechDuration = value.voicedMs;
      this.silence = value.silenceMs;
      this.isSpeaking = true;
      this.calibratedMs = this.options.noiseCalibrationMs;
    } else this.preRoll = [...value.frames];
  }

  get calibrating() {
    return this.calibratedMs < this.options.noiseCalibrationMs;
  }

  constructor(sampleRate: number, options: SpeechOptions = {}) {
    this.sampleRate = sampleRate;
    this.options = {
      threshold: options.threshold ?? 0.015,
      silenceMs: options.silenceMs ?? 1000,
      minimumSpeechMs: options.minimumSpeechMs ?? 160,
      maximumSpeechMs: options.maximumSpeechMs ?? 25000,
      preRollMs: options.preRollMs ?? 320,
      noiseCalibrationMs: options.noiseCalibrationMs ?? 0,
    };
  }

  reset() {
    this.frames = [];
    this.preRoll = [];
    this.duration = this.speechDuration = this.silence = 0;
    this.isSpeaking = false;
  }

  push(samples: Float32Array): Float32Array | null {
    if (!samples.length) return null;
    const ms = (samples.length / this.sampleRate) * 1000;
    const level = rms(samples);
    this.lastLevel = level;
    if (this.calibratedMs < this.options.noiseCalibrationMs) {
      this.calibratedMs += ms;
      this.calibration.push(level);
      // A median tolerates brief clicks during the initial background sample.
      const sorted = [...this.calibration].sort((a, b) => a - b);
      this.noiseFloor = sorted[Math.floor(sorted.length / 2)];
      if (this.calibratedMs >= this.options.noiseCalibrationMs)
        this.calibration = [];
      return null;
    }
    this.levels.push(level);
    const window = Math.round(3000 / ms);
    if (this.levels.length > window) this.levels.shift();
    // Steady sound that begins above the gate (music, a fan) would otherwise
    // count as one endless phrase. The quietest 10% of the last seconds is
    // background even during speech, which keeps short pauses between words.
    if (this.isSpeaking && this.levels.length >= window / 2) {
      const quiet = [...this.levels].sort((a, b) => a - b)[
        Math.floor(this.levels.length * 0.1)
      ];
      if (quiet > this.noiseFloor)
        this.noiseFloor += (quiet - this.noiseFloor) * 0.03;
    }
    const calibrated = this.options.noiseCalibrationMs > 0;
    // Hysteresis: a phrase starts above a higher gate than the one that keeps
    // it going, so quiet word endings do not count as the final pause.
    const threshold = this.isSpeaking
      ? Math.max(
          this.options.threshold * 0.7,
          this.noiseFloor * (calibrated ? 1.4 : 2.2),
        )
      : Math.max(
          this.options.threshold,
          this.noiseFloor * (calibrated ? 1.9 : 3),
        );
    const audible = level >= threshold;
    if (!this.isSpeaking) {
      this.preRoll.push(samples);
      while (
        this.preRoll.reduce((count, frame) => count + frame.length, 0) >
        (this.options.preRollMs / 1000) * this.sampleRate
      )
        this.preRoll.shift();
      if (!audible) {
        this.noiseFloor = this.noiseFloor * 0.98 + level * 0.02;
        return null;
      }
      this.isSpeaking = true;
      this.frames = this.preRoll;
      this.preRoll = [];
      this.duration =
        (this.frames.reduce((count, frame) => count + frame.length, 0) /
          this.sampleRate) *
        1000;
      this.speechDuration = ms;
      this.silence = 0;
      return null;
    }
    this.frames.push(samples);
    this.duration += ms;
    if (audible) {
      this.speechDuration += ms;
      this.silence = 0;
    } else this.silence += ms;
    if (
      this.silence < this.options.silenceMs &&
      this.duration < this.options.maximumSpeechMs
    )
      return null;
    const result =
      this.speechDuration >= this.options.minimumSpeechMs
        ? joinFrames(this.frames)
        : null;
    this.finalization = { sequence: (this.finalization?.sequence ?? 0) + 1, accepted: !!result, durationMs: this.duration, voicedMs: this.speechDuration, reason: this.silence >= this.options.silenceMs ? "pause" : "maximum" };
    this.lastEndPauseMs = this.silence;
    this.reset();
    return result;
  }
}

/** Owned copy of the requested sample interval, without a full-size intermediate. */
export function joinFrames(frames: Float32Array[], start = 0, end?: number): Float32Array {
  const size = frames.reduce((count, frame) => count + frame.length, 0);
  const bound = (i: number) => i < 0 ? Math.max(size + i, 0) : Math.min(i, size);
  let skip = bound(start);
  const result = new Float32Array(Math.max(0, bound(end ?? size) - skip));
  let offset = 0;
  for (const frame of frames) {
    if (offset >= result.length) break;
    if (skip >= frame.length) { skip -= frame.length; continue; }
    const take = Math.min(frame.length - skip, result.length - offset);
    result.set(take === frame.length ? frame : frame.subarray(skip, skip + take), offset);
    offset += take;
    skip = 0;
  }
  return result;
}

export function wav(samples: Float32Array, sampleRate: number): ArrayBuffer {
  const buffer = new ArrayBuffer(44 + samples.length * 2);
  const view = new DataView(buffer);
  const text = (offset: number, value: string) => {
    for (let index = 0; index < value.length; index++)
      view.setUint8(offset + index, value.charCodeAt(index));
  };
  text(0, "RIFF");
  view.setUint32(4, 36 + samples.length * 2, true);
  text(8, "WAVE");
  text(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  text(36, "data");
  view.setUint32(40, samples.length * 2, true);
  for (let index = 0; index < samples.length; ++index) {
    const value = Math.max(-1, Math.min(1, samples[index]));
    view.setInt16(44 + index * 2, value * (value < 0 ? 32768 : 32767), true);
  }
  return buffer;
}
