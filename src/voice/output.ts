/** Sentence buffering and bounded audio prefetch shared by chat and voice turns. */
export class SpeechText {
  private pending = "";
  private received = "";
  private firstRemaining: number;
  constructor(firstCharacters = 0) {
    this.firstRemaining = firstCharacters;
  }
  get pendingCharacters() {
    return this.pending.length;
  }
  push(delta: string, final = false, trackReceived = true): string[] {
    if (trackReceived) this.received += delta;
    this.pending += delta;
    const chunks: string[] = [];
    while (this.pending) {
      const limit =
        this.firstRemaining > 0 ? Math.max(40, this.firstRemaining) : 240;
      let end = 0;
      for (const match of this.pending.matchAll(
        /[.!?…]+["»”*)\]]*(?:\s+)|\n+/g,
      )) {
        const before = this.pending.slice(0, match.index);
        // A decimal, initial or common abbreviation should stay with its sentence.
        if (
          match[0].startsWith(".") &&
          /(?:^|\s)(?:\d+|[А-ЯЁа-яёA-Za-z]{1,2}|руб|рис|стр|им)$/u.test(before)
        )
          continue;
        end = match.index! + match[0].length;
        break;
      }
      if ((!end || end > limit) && this.pending.length > limit) {
        end = this.pending.lastIndexOf(" ", limit);
        if (end < Math.min(100, limit / 2)) end = limit;
      }
      if (!end && final) end = this.pending.length;
      if (!end) break;
      if (
        /[\uD800-\uDBFF]/.test(this.pending[end - 1]) &&
        /[\uDC00-\uDFFF]/.test(this.pending[end])
      )
        end--;
      const text = this.pending.slice(0, end).trim();
      this.pending = this.pending.slice(end);
      if (/[\p{L}\p{N}]/u.test(text)) {
        chunks.push(text);
        this.firstRemaining = Math.max(
          0,
          this.firstRemaining - text.length - 1,
        );
      }
    }
    return chunks;
  }
  finish(complete?: string): string[] {
    // Local commands can have a done event without deltas.
    return this.push(this.remaining(complete), true);
  }
  remaining(complete?: string): string {
    return complete?.startsWith(this.received)
      ? complete.slice(this.received.length)
      : "";
  }
  forgetReceived() {
    this.received = "";
  }
  discard() {
    this.pending = "";
    this.received = "";
  }
}

const privateSpeechMarkers = [
  "think",
  "analysis",
  "reasoning",
  "tool_call",
].flatMap((name) => [
  { name, open: true, text: `<${name}>` },
  { name, open: false, text: `</${name}>` },
]);
const markerLength = Math.max(
  ...privateSpeechMarkers.map((marker) => marker.text.length),
);

/** Hold only a possible split marker. The hidden text is never queued for TTS. */
class SpokenContent {
  private tail = "";
  private blocks: string[] = [];
  private suppressed = false;

  push(delta: string, final = false) {
    if (this.suppressed) return "";
    const source = this.tail + delta;
    this.tail = "";
    let visible = "";
    let offset = 0;
    for (
      let start = source.indexOf("<");
      start >= 0;
      start = source.indexOf("<", offset)
    ) {
      if (!this.blocks.length) visible += source.slice(offset, start);
      const prefix = source.slice(start, start + markerLength).toLowerCase();
      const marker = privateSpeechMarkers.find((entry) =>
        prefix.startsWith(entry.text),
      );
      if (marker) {
        if (marker.open) {
          if (this.blocks.length >= 16) {
            this.suppressed = true;
            return visible;
          }
          this.blocks.push(marker.name);
        } else if (this.blocks.at(-1) === marker.name) {
          this.blocks.pop();
        }
        offset = start + marker.text.length;
      } else if (
        privateSpeechMarkers.some((entry) => entry.text.startsWith(prefix))
      ) {
        if (!final) this.tail = source.slice(start);
        else if (!this.blocks.length && (prefix === "<" || prefix === "</"))
          visible += prefix;
        return visible;
      } else {
        if (!this.blocks.length) visible += "<";
        offset = start + 1;
      }
    }
    return this.blocks.length ? visible : visible + source.slice(offset);
  }
}

export class SpeechOutput<T> {
  readonly controller = new AbortController();
  readonly done: Promise<void>;
  private text: SpeechText;
  private readonly content = new SpokenContent();
  private chunks: string[] = [];
  private chunkCharacters = 0;
  private readonly maxQueuedCharacters: number;
  private deferred = false;
  private finalTail = "";
  private tailOffset = 0;
  private closed = false;
  private wake = () => {};
  private synthesize: (text: string, signal: AbortSignal) => Promise<T>;
  private play: (audio: T, signal: AbortSignal, text: string) => Promise<void>;
  private batchCharacters = 0;
  private rendered = 0;
  private firstCharacters: number;
  private firstMinimum: number;
  private firstWaitMs: number;
  constructor(
    synthesize: (text: string, signal: AbortSignal) => Promise<T>,
    play: (audio: T, signal: AbortSignal, text: string) => Promise<void>,
    signal?: AbortSignal,
    options?: {
      batchCharacters?: number;
      firstCharacters?: number;
      firstMinimum?: number;
      firstWaitMs?: number;
      maxQueuedCharacters?: number;
    },
  ) {
    this.synthesize = synthesize;
    this.play = play;
    this.batchCharacters = options?.batchCharacters || 0;
    this.firstCharacters = options?.firstCharacters || 160;
    this.firstMinimum = options?.firstMinimum || 0;
    this.firstWaitMs = options?.firstWaitMs || 0;
    this.maxQueuedCharacters = Math.max(
      241,
      this.firstCharacters + 1,
      options?.maxQueuedCharacters ?? 8192,
    );
    this.text = new SpeechText(options?.firstCharacters);
    const cancel = () => this.cancel();
    this.controller.signal.addEventListener(
      "abort",
      () => {
        this.chunks = [];
        this.chunkCharacters = 0;
        this.finalTail = "";
        this.text.discard();
        this.wake();
      },
      { once: true },
    );
    signal?.addEventListener("abort", cancel, { once: true });
    if (signal?.aborted) this.cancel();
    this.done = this.consume().finally(() =>
      signal?.removeEventListener("abort", cancel),
    );
    // The owner can await completion later, after the text stream ends.
    void this.done.catch(() => {});
  }
  push(delta: string) {
    if (this.closed || this.deferred || this.controller.signal.aborted) return;
    const visible = this.content.push(delta);
    const room = this.maxQueuedCharacters - this.queuedCharacters;
    this.enqueue(this.text.push(visible.slice(0, room)));
    this.deferred = visible.length > room;
    this.wake();
  }
  finish(complete?: string) {
    if (this.closed || this.controller.signal.aborted) return;
    const visibleTail = this.content.push("", true);
    this.finalTail = complete
      ? this.text.remaining(new SpokenContent().push(complete, true))
      : visibleTail;
    this.text.forgetReceived();
    if (this.deferred && !this.finalTail) this.text.discard();
    this.closed = true;
    this.fillTail();
    this.wake();
  }
  whole(text: string) {
    if (this.closed || this.controller.signal.aborted) return;
    const visible = new SpokenContent().push(text, true);
    if (visible.length > this.maxQueuedCharacters) this.finish(text);
    else {
      this.text.discard();
      if (visible.trim()) this.enqueue([visible]);
      this.closed = true;
      this.wake();
    }
  }
  get queuedCharacters() {
    return this.chunkCharacters + this.text.pendingCharacters;
  }
  private enqueue(chunks: string[]) {
    this.chunks.push(...chunks);
    this.chunkCharacters += chunks.reduce(
      (sum, chunk) => sum + chunk.length,
      0,
    );
  }
  private shift() {
    const chunk = this.chunks.shift()!;
    this.chunkCharacters -= chunk.length;
    return chunk;
  }
  private fillTail() {
    if (!this.closed) return;
    // Let UI and generation continue if TTS lags. The saved final answer is
    // consumed by slices, so only a bounded amount is split into pending speech.
    const stop = Math.min(
      this.finalTail.length,
      this.tailOffset + this.maxQueuedCharacters - this.queuedCharacters,
    );
    const final = stop === this.finalTail.length;
    this.enqueue(
      this.text.push(this.finalTail.slice(this.tailOffset, stop), final, false),
    );
    if (final) {
      this.finalTail = "";
      this.tailOffset = 0;
    } else this.tailOffset = stop;
  }
  cancel() {
    this.controller.abort();
  }
  private wait<T>(operation: Promise<T>): Promise<T> {
    const signal = this.controller.signal;
    let cancel!: () => void;
    const stopped = new Promise<never>((_, reject) => {
      cancel = () => reject(signal.reason);
      if (signal.aborted) cancel();
      else signal.addEventListener("abort", cancel, { once: true });
    });
    return Promise.race([operation, stopped]).finally(() =>
      signal.removeEventListener("abort", cancel),
    );
  }
  private async consume() {
    const signal = this.controller.signal;
    let playing = Promise.resolve();
    let playbackError: unknown;
    try {
      while (true) {
        signal.throwIfAborted();
        this.fillTail();
        if (!this.chunks.length) {
          if (this.closed) break;
          await new Promise<void>((resolve) => {
            this.wake = resolve;
          });
          continue;
        }
        // Give a tiny acknowledgement a bounded chance to join the actual reply.
        // A complete short answer and a substantive first sentence never wait.
        if (
          !this.rendered &&
          !this.closed &&
          this.firstWaitMs &&
          this.firstMinimum
        ) {
          const until = performance.now() + this.firstWaitMs;
          while (
            !this.closed &&
            this.chunks.join(" ").length < this.firstMinimum
          ) {
            signal.throwIfAborted();
            const remaining = until - performance.now();
            if (remaining <= 0) break;
            await new Promise<void>((resolve) => {
              const ready = () => {
                clearTimeout(timer);
                resolve();
              };
              const timer = setTimeout(ready, remaining);
              this.wake = ready;
            });
          }
        }
        signal.throwIfAborted();
        let text = this.shift();
        // Coalesce an existing backlog without waiting for more text. The first
        // audio stays short; later phrases amortize model/API request overhead.
        const limit = this.rendered
          ? this.batchCharacters
          : Math.min(this.firstCharacters, this.batchCharacters);
        while (
          limit &&
          this.chunks.length &&
          text.length + this.chunks[0].length + 1 <= limit
        )
          text += " " + this.shift();
        this.rendered++;
        const audio = await this.wait(this.synthesize(text, signal));
        signal.throwIfAborted();
        await this.wait(playing);
        signal.throwIfAborted();
        playing = this.play(audio, signal, text);
        void playing.catch((error) => {
          playbackError = error;
          this.cancel();
        });
        // Prepare at most one next audio segment during playback.
      }
      await this.wait(playing);
      signal.throwIfAborted();
    } catch (error) {
      this.cancel();
      throw playbackError || error;
    }
  }
}
