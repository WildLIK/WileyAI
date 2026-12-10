import { useEffect, useRef, useState } from "react";
import { errorText, request } from "./api";
import { poll } from "./polling";
import { formatBytes } from "./StoragePanel";

type Transfer = {
  id: string;
  component?: string;
  kind?: "voice" | "runtime";
  model?: string;
  state?: string;
  status?: string;
  stage?: string;
  detail?: string;
  progress?: number;
  phase?: string;
  completed?: number;
  total?: number;
  started?: number;
  ended?: number;
  file?: string;
  source?: string;
  destination?: string;
  minimum_mib?: number;
};
type Queue = { components: Transfer[]; models: Transfer[] };
const names: Record<string, string> = {
  ollama: "Движок Ollama",
  gigaam: "Движок GigaAM",
  "gigaam-v3": "GigaAM v3",
  whisper: "Движок Whisper",
  tiny: "Whisper tiny",
  base: "Whisper base",
  small: "Whisper small",
  silero: "Движок Silero и Torch CPU",
  "silero-v5-ru": "Silero 5",
  "silero-v5.6-ru": "Silero 5.6",
};
function seconds(ms: number) {
  const value = Math.max(0, Math.floor(ms / 1000));
  return value >= 60
    ? Math.floor(value / 60) + " мин " + (value % 60) + " с"
    : value + " с";
}

export function DownloadsPanel({ compact = false }: { compact?: boolean }) {
  const [items, setItems] = useState<Transfer[]>([]);
  const [open, setOpen] = useState(!compact);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const sampled = useRef(
    new Map<string, { bytes: number; at: number; rate: number }>(),
  );
  const state = (item: Transfer) => item.state ?? item.status;
  const running = (item: Transfer) =>
    ["running", "queued"].includes(state(item) ?? "");
  const load = async (signal?: AbortSignal) => {
    const data = await request<Queue>("/downloads", "GET", undefined, signal);
    if (signal?.aborted) return;
    const time = Date.now();
    const entries = [...data.components, ...data.models].sort(
      (a, b) =>
        Number(running(b)) - Number(running(a)) ||
        (b.started ?? 0) - (a.started ?? 0),
    );
    const samples = new Map<
      string,
      { bytes: number; at: number; rate: number }
    >();
    for (const job of entries) {
      if (!running(job) || !job.completed) continue;
      const prev = sampled.current.get(job.id);
      const rate =
        prev && job.completed >= prev.bytes && time > prev.at
          ? ((job.completed - prev.bytes) * 1000) / (time - prev.at)
          : 0;
      samples.set(job.id, { bytes: job.completed, at: time, rate });
    }
    sampled.current = samples;
    setItems(entries);
  };
  useEffect(
    () =>
      poll(
        async (signal) => {
          try {
            await load(signal);
          } catch (reason) {
            if (!signal.aborted) setError(errorText(reason));
          }
        },
        open ? 1100 : 2500,
      ),
    [open],
  );
  async function action(id: string, work: () => Promise<unknown>) {
    if (busy) return;
    setBusy(id);
    setError("");
    try {
      await work();
      await load();
    } catch (reason) {
      setError(errorText(reason));
    } finally {
      setBusy("");
    }
  }
  return (
    <details
      className="card downloads-panel"
      open={open}
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary>
        Центр загрузок
        {items.some(running)
          ? " · " + items.filter(running).length + " в работе"
          : ""}
      </summary>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {!items.length && <p className="help">Загрузок пока нет.</p>}
      {items.map((job) => {
        const active = running(job);
        const status = state(job);
        const done = job.completed ?? 0;
        const percent =
          status === "done"
            ? 100
            : job.total
              ? Math.min(100, Math.floor((done * 100) / job.total))
              : (job.progress ?? undefined);
        const rate = sampled.current.get(job.id)?.rate ?? 0;
        const remaining =
          job.total && active && rate > 0
            ? ((job.total - done) / rate) * 1000
            : 0;
        const canPause = Boolean(
          job.model ||
          [
            "gigaam-v3",
            "tiny",
            "base",
            "small",
            "silero-v5-ru",
            "silero-v5.6-ru",
          ].includes(job.component ?? ""),
        );
        const cancel = (pause: boolean) =>
          job.model
            ? request(
                "/jobs/" + job.id + (pause ? "?pause=true" : ""),
                "DELETE",
              )
            : request(
                "/components/cancel" + (pause ? "?pause=true" : ""),
                "POST",
              );
        const title = job.model ?? names[job.component ?? ""] ?? job.component;
        return (
          <article key={job.id} className="transfer-card">
            <strong>
              {title}
              {percent !== undefined ? " · " + percent + "%" : ""}
            </strong>
            <p role="status">{job.stage ?? job.detail}</p>
            {active && (
              <progress
                aria-label={`Загрузка ${title}`}
                max={100}
                value={percent}
              />
            )}
            {job.started && (
              <small>
                {done > 0
                  ? formatBytes(done) +
                    (job.total ? " из " + formatBytes(job.total) : "") +
                    " · "
                  : ""}
                {rate > 0 && active ? formatBytes(rate) + "/с · " : ""}
                {remaining > 0
                  ? "осталось около " + seconds(remaining) + " · "
                  : ""}
                прошло {seconds((job.ended ?? Date.now()) - job.started)}
              </small>
            )}
            <p className="help storage-path">
              {job.destination ?? "Каталог моделей задаёт сервер Ollama"}
            </p>
            {(job.file || job.source || job.minimum_mib) && (
              <details>
                <summary>Сведения о загрузке</summary>
                {job.file && <p className="storage-path">Файл {job.file}</p>}
                {job.source && <p>Источник {job.source}</p>}
                {job.minimum_mib && (
                  <p>
                    Резерв на диске для этого этапа{" "}
                    {formatBytes(job.minimum_mib * 1024 ** 2)}
                  </p>
                )}
              </details>
            )}
            <div className="button-row">
              {job.destination && (
                <button
                  className="outline"
                  onClick={() =>
                    void action(job.id, () =>
                      window.wiley.openStorage(job.destination),
                    )
                  }
                >
                  Открыть папку загрузки
                </button>
              )}
              {active && canPause && (
                <button
                  disabled={Boolean(busy)}
                  className="outline"
                  onClick={() => void action(job.id, () => cancel(true))}
                >
                  Приостановить
                </button>
              )}
              {active && (
                <button
                  disabled={Boolean(busy)}
                  className="outline"
                  onClick={() => void action(job.id, () => cancel(false))}
                >
                  Отменить
                </button>
              )}
              {["paused", "interrupted", "cancelled", "error"].includes(
                status ?? "",
              ) && (
                <button
                  disabled={Boolean(busy)}
                  className="outline"
                  onClick={() =>
                    void action(job.id, () =>
                      request("/downloads/retry/" + job.id, "POST"),
                    )
                  }
                >
                  {status === "paused" || status === "interrupted"
                    ? "Продолжить"
                    : "Повторить"}
                </button>
              )}
            </div>
          </article>
        );
      })}
    </details>
  );
}
