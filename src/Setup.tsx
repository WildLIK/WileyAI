import { useEffect, useRef, useState } from "react";
import {
  audioRequest,
  restartSetupBackend,
  cloudOptions,
  errorText,
  request,
  type CatalogItem,
  type Job,
  type Settings,
  type VoiceInfo,
} from "./api";
import { poll } from "./polling";
import { SetupReadiness } from "./SetupReadiness";
import { StoragePanel } from "./StoragePanel";
import { DownloadsPanel } from "./DownloadsPanel";
import { AudioDevices } from "./voice/AudioDevices";
import { CloudSpeechSettings } from "./voice/CloudSpeech";
import { playAudio } from "./voice/devices";

export interface SetupProgress {
  active: boolean;
  completed: boolean;
  step: number;
  mode: "local" | "cloud" | "skip";
  voice_mode: Settings["tts_engine"] | "text" | "keep";
  microphone: boolean;
}

type Brain = {
  connected: boolean;
  model_available: boolean;
  models: { id: string; size: number }[];
  error: string;
};
type Components = {
  free_bytes: number;
  busy: boolean;
  items: {
    id: string;
    available: boolean;
    installed: boolean;
    restart: boolean;
    reserve_mib: number;
  }[];
  job: {
    component: string;
    kind?: string;
    state: string;
    stage: string;
    progress: number | null;
  } | null;
};
type Health = { ram_total: number; ram_available: number };
type Step = 0 | 1 | 2 | 3 | 4;
type Tts = Settings["tts_engine"];

const steps = ["Начало", "Интеллект", "Распознавание", "Озвучка", "Проверка"];
const services = {
  openrouter: { name: "OpenRouter", url: "https://openrouter.ai/api/v1" },
  routerai: { name: "RouterAI", url: "https://routerai.ru/api/v1" },
  compatible: { name: "Другой совместимый API", url: "" },
};
const speechModels = {
  tiny: ["Whisper tiny", "Пробный вариант для слабого ПК · 75 МБ"],
  base: ["Whisper base", "Лёгкий вариант для коротких фраз · 145 МБ"],
  small: [
    "Whisper small",
    "Для повседневной речи на нескольких языках · 485 МБ",
  ],
  "gigaam-v3": ["GigaAM v3", "Рекомендуется для русского языка · 854 МиБ"],
} as const;
const ttsOptions: Record<Tts, string> = {
  sapi: "Системные голоса Windows (SAPI)",
  silero: "Silero 5 · русские голоса",
  silero_v5_6: "Silero 5.6 · русские голоса",
  piper: "Piper · лёгкая локальная озвучка",
  qwen3: "Qwen3-TTS · локальные голоса",
  cloud: "Облачная озвучка",
};
const ttsComponents: Partial<Record<Tts, string>> = {
  silero: "silero",
  silero_v5_6: "silero",
  piper: "piper",
  qwen3: "qwen",
};
const sileroVoices = [
  { name: "xenia", label: "Ксения" },
  { name: "baya", label: "Бая" },
  { name: "aidar", label: "Айдар" },
  { name: "eugene", label: "Евгений" },
];
const gib = 1024 ** 3;

export function SetupWizard({
  initial,
  initialSettings,
  onSaved,
  onClose,
}: {
  initial: SetupProgress;
  initialSettings: Settings;
  onSaved: (config: Settings) => void;
  onClose: () => void;
}) {
  const [progress, setProgress] = useState(initial);
  const [config, setConfig] = useState(initialSettings);
  const [health, setHealth] = useState<Health>();
  const [components, setComponents] = useState<Components>();
  const [voice, setVoice] = useState<VoiceInfo>();
  const [catalog, setCatalog] = useState<CatalogItem[]>([]);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [brain, setBrain] = useState<Brain>();
  const localChoice =
    initial.mode === "local" && initialSettings.provider !== "ollama";
  const cloudChoice =
    initial.mode === "cloud" && initialSettings.provider !== "compatible";
  const [model, setModel] = useState(
    localChoice ? "qwen3.5:4b" : cloudChoice ? "" : initialSettings.model,
  );
  const [address, setAddress] = useState(
    localChoice
      ? "http://127.0.0.1:11434"
      : cloudChoice
        ? services.openrouter.url
        : initialSettings.base_url,
  );
  const [service, setService] = useState<keyof typeof services>(
    initialSettings.base_url === services.routerai.url
      ? "routerai"
      : initialSettings.base_url === services.openrouter.url ||
          initialSettings.provider === "ollama"
        ? "openrouter"
        : "compatible",
  );
  const [key, setKey] = useState("");
  const [pending, setPending] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [previewing, setPreviewing] = useState(false);
  const preview = useRef<AbortController | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const alive = useRef(true);
  const lastPull = useRef("");
  const lastWeights = useRef("");
  const [startingOllama, setStartingOllama] = useState(false);
  const [ollamaError, setOllamaError] = useState("");
  const [voiceInstalling, setVoiceInstalling] = useState<string>();
  const voiceSequence = useRef<AbortController | undefined>(undefined);
  const voiceQueue = useRef<
    { id: string; runtime: string; filesPresent: boolean }[]
  >([]);
  const [queued, setQueued] = useState<string[]>([]);
  const [backendRestarting, setBackendRestarting] = useState(false);

  async function refreshVoice() {
    const next = await request<VoiceInfo>("/voice");
    if (alive.current) setVoice(next);
  }
  useEffect(() => {
    alive.current = true;
    void Promise.all([
      refreshVoice(),
      request<CatalogItem[]>("/catalog").then(setCatalog),
      request<Health>("/health").then(setHealth),
    ]).catch((reason) => {
      if (alive.current) setError(errorText(reason));
    });
    const stop = () => preview.current?.abort();
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape") stop();
    };
    const unsubscribe = window.wiley.onStop(stop);
    window.addEventListener("keydown", escape);
    return () => {
      alive.current = false;
      stop();
      voiceSequence.current?.abort();
      unsubscribe();
      window.removeEventListener("keydown", escape);
    };
  }, []);
  useEffect(() => {
    heading.current?.focus({ preventScroll: true });
    if (scroller.current) scroller.current.scrollTop = 0;
  }, [progress.step]);
  useEffect(() => {
    if (progress.step !== 1 || progress.mode !== "local") return;
    setOllamaError("");
    return poll(async (signal) => {
      try {
        const result = await request<Brain>(
          "/setup/ollama",
          "POST",
          { base_url: address.trim(), model: model.trim() },
          signal,
        );
        if (!signal.aborted) setBrain(result);
      } catch (reason) {
        if (!signal.aborted)
          setBrain({
            connected: false,
            model_available: false,
            models: [],
            error: errorText(reason),
          });
      }
    }, 3500);
  }, [progress.step, progress.mode, address, model]);

  useEffect(
    () =>
      poll(async (signal) => {
        const next = await request<Components>(
          "/components",
          "GET",
          undefined,
          signal,
        );
        if (signal.aborted) return;
        setComponents(next);
        const completed = next.job?.state === "done" ? next.job.component : "";
        if (lastWeights.current !== completed) {
          lastWeights.current = completed;
          if (completed) await refreshVoice();
        }
      }, 1500),
    [],
  );
  useEffect(() => {
    if (progress.step !== 1 && progress.step !== 4) return;
    return poll(async (signal) => {
      const next = await request<Job[]>("/jobs", "GET", undefined, signal);
      if (!signal.aborted) setJobs(next);
    }, 1500);
  }, [progress.step]);

  const job = [...jobs].reverse().find((item) => item.model === model);
  const pulling = job?.status === "queued" || job?.status === "running";
  useEffect(() => {
    if (
      job?.status !== "done" ||
      lastPull.current === job.id ||
      progress.mode !== "local"
    )
      return;
    lastPull.current = job.id;
    void verify(true).catch((reason) => {
      if (alive.current) setError(errorText(reason));
    });
  }, [job?.id, job?.status, progress.mode]);

  async function action(label: string, work: () => Promise<unknown>) {
    setPending(label);
    setError("");
    setNotice("");
    preview.current?.abort();
    try {
      await work();
    } catch (reason) {
      if (alive.current) setError(errorText(reason));
    } finally {
      if (alive.current) setPending("");
    }
  }
  async function persist(patch: Partial<SetupProgress>) {
    const next = await request<SetupProgress>("/setup", "PUT", patch);
    if (alive.current) setProgress(next);
  }
  async function save(patch: object) {
    const next = await request<Settings>("/setup/settings", "PATCH", patch);
    if (alive.current) {
      setConfig(next);
      onSaved(next);
    }
  }
  async function verify(withBrain: boolean) {
    const next = await request<{
      brain: Brain;
      speech: { synthesis: boolean; error: string };
      config: Settings;
    }>("/setup/check?brain=" + withBrain, "POST");
    if (!alive.current) return;
    if (withBrain) setBrain(next.brain);
    await refreshVoice();
  }
  const selectedAddress =
    progress.mode === "cloud" && service !== "compatible"
      ? services[service].url
      : address;
  async function saveBrain() {
    if (!model.trim())
      throw new Error("Укажите модель или выберите «Продолжить без модели»");
    await save({
      provider: progress.mode === "local" ? "ollama" : "compatible",
      base_url: selectedAddress.trim(),
      model: model.trim(),
      llm_enabled: true,
      ...(key ? { api_key: key } : {}),
    });
    setKey("");
  }
  async function pullModel(importFile = false, trustedGguf = false) {
    const path = importFile ? await window.wiley.pickFile("model") : undefined;
    if (importFile && !path) return;
    await saveBrain();
    const next = await request<Job>(
      "/models/pull?setup_download=true" +
        (trustedGguf ? "&trusted_gguf=true" : ""),
      "POST",
      {
        model: model.trim(),
        ...(path ? { path } : {}),
      },
    );
    setJobs((current) => [
      ...current.filter((item) => item.id !== next.id),
      next,
    ]);
  }
  async function startOllama() {
    setStartingOllama(true);
    setOllamaError("");
    try {
      await window.wiley.startOllama();
      const result = await request<Brain>("/setup/ollama", "POST", {
        base_url: address.trim(),
        model: model.trim(),
      });
      setBrain(result);
      if (!result.connected)
        setOllamaError(result.error || "Сервер Ollama не ответил");
    } catch (reason) {
      setOllamaError(errorText(reason));
    } finally {
      if (alive.current) setStartingOllama(false);
    }
  }
  async function waitComponent(
    component: string,
    state: Components,
    signal: AbortSignal,
  ) {
    for (;;) {
      signal.throwIfAborted();
      const job = state.job;
      if (job?.component !== component)
        throw new Error("Состояние установки изменилось. Повторите проверку.");
      if (job.state === "done" && !state.busy) return state;
      if (job.state !== "running" && job.state !== "done")
        throw new Error(job.stage);
      await new Promise((resolve) => setTimeout(resolve, 650));
      state = await request<Components>(
        "/components",
        "GET",
        undefined,
        signal,
      );
      if (alive.current) setComponents(state);
    }
  }
  async function installVoice(
    id: string,
    runtime: string,
    filesPresent: boolean,
  ) {
    if (voiceSequence.current) {
      if (
        voiceInstalling !== id &&
        !voiceQueue.current.some((item) => item.id === id) &&
        voiceQueue.current.length < 2
      ) {
        voiceQueue.current.push({ id, runtime, filesPresent });
        setQueued(voiceQueue.current.map((item) => item.id));
      }
      return;
    }
    const sequence = new AbortController();
    voiceSequence.current = sequence;
    setVoiceInstalling(id);
    setError("");
    setNotice("");
    try {
      const space = await request<{ required_mib: number; available: number }>(
        "/setup/voice/space?" +
          new URLSearchParams({
            model: id,
            runtime,
            weights: String(!filesPresent),
          }),
        "GET",
        undefined,
        sequence.signal,
      );
      if (space.available < space.required_mib * 1024 ** 2)
        throw new Error(
          `На диске хранилища нужно около ${space.required_mib} МиБ. Измените расположение хранилища на шаге «Начало».`,
        );
      let state = await request<Components>(
        "/components",
        "GET",
        undefined,
        sequence.signal,
      );
      if (!state.items.find((item) => item.id === runtime)?.installed) {
        state = await request<Components>(
          `/components/${runtime}/install`,
          "POST",
          undefined,
          sequence.signal,
        );
        setComponents(state);
        state = await waitComponent(runtime, state, sequence.signal);
      }
      if (state.items.find((item) => item.id === runtime)?.restart) {
        for (;;) {
          const modelJobs = await request<Job[]>(
            "/jobs",
            "GET",
            undefined,
            sequence.signal,
          );
          if (
            !modelJobs.some(
              (job) => job.status === "running" || job.status === "queued",
            )
          )
            break;
          setNotice(
            "Перезапуск голосового движка продолжится после текущей загрузки модели.",
          );
          await new Promise((resolve) => setTimeout(resolve, 900));
        }
        setBackendRestarting(true);
        try {
          await restartSetupBackend();
        } finally {
          setBackendRestarting(false);
        }
        state = await request<Components>(
          "/components",
          "GET",
          undefined,
          sequence.signal,
        );
        setComponents(state);
      }
      if (!state.items.find((item) => item.id === runtime)?.available)
        throw new Error(
          "Движок не загрузился. Повторите установку или выберите другой.",
        );
      if (!filesPresent) {
        state = await request<Components>(
          "/setup/voice/download",
          "POST",
          { model: id },
          sequence.signal,
        );
        setComponents(state);
        await waitComponent(id, state, sequence.signal);
      }
      await refreshVoice();
      setNotice("Готово к проверке");
    } catch (reason) {
      if (!sequence.signal.aborted && alive.current)
        setError(errorText(reason));
    } finally {
      if (voiceSequence.current === sequence) voiceSequence.current = undefined;
      if (alive.current) {
        setVoiceInstalling(undefined);
        const next = voiceQueue.current.shift();
        setQueued(voiceQueue.current.map((item) => item.id));
        if (next) void installVoice(next.id, next.runtime, next.filesPresent);
      }
    }
  }

  async function go(step: Step) {
    if (progress.step === 1 && step > 1) {
      if (progress.mode === "skip") await save({ llm_enabled: false });
      else await saveBrain();
    }
    await persist({ step });
    if (step === 4)
      void verify(progress.mode === "local").catch((reason) => {
        if (alive.current) setError(errorText(reason));
      });
  }
  const recommendation =
    health &&
    (health.ram_total < 12 * gib ||
      health.ram_available < 8 * gib ||
      (components && components.free_bytes < 5 * gib))
      ? "qwen3:0.6b"
      : "qwen3.5:4b";
  const localModels = catalog.filter((item) => item.kind === "llm");
  const knownModels = Array.from(
    new Set([
      ...(brain?.models ?? []).map((item) => item.id),
      ...(progress.mode === "local" ? localModels.map((item) => item.id) : []),
    ]),
  );
  const pickedModel = localModels.find((item) => item.id === model);
  const loopback = [
    "http://127.0.0.1:11434",
    "http://localhost:11434",
  ].includes(selectedAddress.replace(/\/$/, ""));
  const installing = components?.job?.state === "running";
  const locked = Boolean(pending || backendRestarting || startingOllama);
  const ollamaInstalled = components?.items.some(
    (item) => item.id === "ollama" && item.installed,
  );
  const localEndpoint =
    /^http:\/\/(127\.0\.0\.1|localhost|\[::1\])(?::\d+)?\/?$/.test(
      address.trim(),
    );
  const ollamaLabel = startingOllama
    ? "Запускается"
    : brain?.connected
      ? "Запущен и доступен"
      : ollamaError
        ? "Ошибка запуска"
        : !brain || !components
          ? "Проверяем подключение…"
          : !loopback
            ? "Сервер недоступен"
            : ollamaInstalled
              ? "Установлен, но не запущен"
              : "Движок не установлен";
  const sttReady = Boolean(
    voice?.installed_stt.includes(config.stt_model) &&
    (config.stt_model === "gigaam-v3"
      ? voice.gigaam_available
      : voice.available),
  );
  const tts = config.tts_engine;
  const voiceChoices =
    tts === "sapi"
      ? voice?.voices.map((entry) => ({
          name: entry.name,
          label: `${entry.name} · ${entry.language}`,
        }))
      : tts === "piper"
        ? voice?.piper_voices
        : tts === "qwen3"
          ? voice?.qwen3_voices.map((entry) => ({
              name: entry.name,
              label: entry.name,
            }))
          : sileroVoices;
  const ttsWeights =
    tts === "silero"
      ? "silero-v5-ru"
      : tts === "silero_v5_6"
        ? "silero-v5.6-ru"
        : tts === "piper"
          ? "piper-" + (config.tts_voice || "irina")
          : tts === "qwen3"
            ? "qwen3-tts-0.6b"
            : "";
  const ttsInstalled =
    tts === "silero"
      ? voice?.silero_installed
      : tts === "silero_v5_6"
        ? voice?.silero_v5_6_installed
        : tts === "piper"
          ? voice?.piper_voices.some(
              (entry) =>
                entry.installed && entry.name === (config.tts_voice || "irina"),
            )
          : voice?.qwen3_installed;
  async function changeMode(mode: SetupProgress["mode"], chosen?: string) {
    if (progress.mode !== mode && mode !== "skip") {
      const sameProvider =
        mode === "local"
          ? config.provider === "ollama"
          : config.provider === "compatible";
      setAddress(
        sameProvider
          ? config.base_url
          : mode === "local"
            ? "http://127.0.0.1:11434"
            : services[service].url,
      );
      setModel(
        sameProvider ? config.model : mode === "local" ? recommendation : "",
      );
      setKey("");
    }
    if (chosen) setModel(chosen);
    setBrain(undefined);
    if (mode !== progress.mode) await persist({ mode });
  }
  async function selectVoice(value: Tts | "text") {
    if (value === "text") await save({ speak_answers: false });
    else
      await save({
        speak_answers: true,
        tts_engine: value,
        ...(tts === value ? {} : { tts_voice: "", openvoice_enabled: false }),
      });
    await persist({ voice_mode: value });
  }
  async function transcribeSample(blob: Blob, signal?: AbortSignal) {
    const form = new FormData();
    form.append("file", blob, "setup-test.wav");
    const result = await request<{ text: string }>(
      "/voice/transcribe",
      "POST",
      form,
      signal,
    );
    return result.text;
  }
  async function speechSample(blob: Blob) {
    await action("Распознаю локально…", async () => {
      const text = await transcribeSample(blob);
      setNotice(
        text
          ? "Распознано: " + text
          : "Речь не распознана. Проверьте сигнал и повторите пробу.",
      );
    });
  }
  async function playVoiceSample(
    signal: AbortSignal,
    onPhase?: (phase: string) => void,
  ) {
    const systemVoice = voice?.voices.find(
      (item) => item.name === config.tts_voice,
    );
    const phrase =
      tts === "sapi" && !systemVoice?.language.toLowerCase().startsWith("ru")
        ? "1, 2, 3."
        : "Привет! Я Вайли. Проверяем мой голос.";
    const audio = await audioRequest(
      phrase,
      config.tts_voice,
      signal,
      tts,
      config.tts_device,
      undefined,
      undefined,
      cloudOptions(config),
      {
        openvoice_enabled: config.openvoice_enabled,
        openvoice_voice: config.openvoice_voice,
      },
      onPhase,
    );
    if (audio.type === "audio/wav" && audio.size <= 64) {
      throw new Error(
        tts === "sapi"
          ? "Системный голос вернул пустую запись. Выберите другой голос или язык Windows."
          : "Движок озвучки вернул пустую запись. Проверьте голос и повторите.",
      );
    }
    onPhase?.("playing");
    await playAudio(audio, config.audio_output_device_id, signal);
  }
  async function sample() {
    if (preview.current) {
      preview.current.abort();
      return;
    }
    const controller = new AbortController();
    preview.current = controller;
    setPreviewing(true);
    setError("");
    const timeout = window.setTimeout(
      () =>
        controller.abort(
          new DOMException(
            "Пробная фраза не завершилась вовремя. Повторите или выберите другой голос.",
            "TimeoutError",
          ),
        ),
      120_000,
    );
    try {
      await playVoiceSample(controller.signal);
      if (!controller.signal.aborted && alive.current)
        setNotice("Пробная фраза воспроизведена");
    } catch (reason) {
      if (
        alive.current &&
        (!controller.signal.aborted ||
          controller.signal.reason?.name === "TimeoutError")
      )
        setError(
          errorText(
            controller.signal.aborted ? controller.signal.reason : reason,
          ),
        );
    } finally {
      window.clearTimeout(timeout);
      if (preview.current === controller) preview.current = null;
      if (alive.current) setPreviewing(false);
    }
  }
  function voiceInstall(
    id: string,
    runtime: string,
    filesPresent: boolean,
    size: string,
  ) {
    const item = components?.items.find((row) => row.id === runtime);
    const job = components?.job;
    const active = voiceInstalling === id;
    const ready = filesPresent && item?.available && !item.restart;
    return (
      <div className="setup-download">
        <small>{ready ? "Готово к проверке" : size}</small>
        {!ready && item && !item.installed && (
          <small className="help">
            Дополнительно около {item.reserve_mib} МиБ свободного места для
            движка, зависимостей и установки.
          </small>
        )}
        {!ready && !active && (
          <button
            className="primary"
            disabled={
              locked ||
              (!voiceInstalling && installing) ||
              !components ||
              queued.includes(id)
            }
            onClick={() => void installVoice(id, runtime, filesPresent)}
          >
            {queued.includes(id) ? "В очереди" : "Установить и настроить"}
          </button>
        )}
        {active && (
          <>
            <span role="status">
              {backendRestarting
                ? "Переподключаю голосовой движок…"
                : job?.stage || "Подготовка…"}
            </span>
            <progress
              aria-label="Установка голосового компонента"
              max={100}
              value={
                job?.state === "running"
                  ? (job.progress ?? undefined)
                  : undefined
              }
            />
            {job?.state === "running" && !pending && (
              <button
                className="outline"
                onClick={() => {
                  voiceSequence.current?.abort();
                  void action("Останавливаю загрузку…", async () =>
                    setComponents(await request("/components/cancel", "POST")),
                  );
                }}
              >
                Отменить загрузку
              </button>
            )}
          </>
        )}
      </div>
    );
  }
  function audioDevices(direction: "input" | "output") {
    return (
      <AudioDevices
        key={direction}
        settings={config}
        disabled={locked || previewing}
        direction={direction}
        saveImmediately
        onSpeechSample={
          direction === "input" && sttReady && progress.microphone
            ? speechSample
            : undefined
        }
        onChange={(next) => {
          const field =
            direction === "input"
              ? "audio_input_device_id"
              : "audio_output_device_id";
          void action("Сохраняю устройство…", () =>
            save({ [field]: next[field] }),
          );
        }}
      />
    );
  }

  return (
    <main className="setup-page">
      <div className="setup-shell">
        <header className="setup-header">
          <div className="logo-mark">W</div>
          <div>
            <span className="eyebrow">WILEYAI · ПЕРВЫЙ ЗАПУСК</span>
            <h1 ref={heading} tabIndex={-1}>
              {progress.step === 0
                ? "Давайте познакомимся"
                : steps[progress.step]}
            </h1>
          </div>
          <button
            className="subtle"
            disabled={locked}
            onClick={() =>
              void action("Сохраняю шаг…", async () => {
                await persist({ active: false });
                onClose();
              })
            }
          >
            Настроить позже
          </button>
        </header>
        <ol className="setup-steps" aria-label="Этапы первоначальной настройки">
          {steps.map((label, index) => (
            <li
              key={label}
              aria-current={index === progress.step ? "step" : undefined}
              aria-label={label}
            >
              <span>{index + 1}</span>
              <span className="setup-step-label">{label}</span>
            </li>
          ))}
        </ol>
        <div className="setup-scroll" ref={scroller}>
          {error && (
            <p className="error" role="alert">
              {error}
            </p>
          )}
          {notice && (
            <p className="notice" role="status">
              {notice}
            </p>
          )}
          {pending && (
            <div className="setup-progress" role="status">
              {pending}
              <progress aria-label="Выполнение настройки" />
            </div>
          )}
          <section className="setup-content" aria-label={steps[progress.step]}>
            {progress.step > 0 && <DownloadsPanel compact />}
            {progress.step === 0 && (
              <>
                <h2>Ваш помощник на Windows</h2>
                <ul className="setup-intro">
                  <li>Общайтесь голосом и текстом.</li>
                  <li>
                    Запускайте приложения и управляйте компьютером командами.
                  </li>
                  <li>
                    Работайте без интернета после установки локальных
                    компонентов или подключите облачную модель.
                  </li>
                  <li>Вызывайте анимированного персонажа на рабочий стол.</li>
                </ul>
                <p className="help">
                  Любой компонент можно настроить позже. Загрузка начинается по
                  вашей команде.
                </p>
                <StoragePanel compact />
              </>
            )}
            {progress.step === 1 && (
              <>
                <h2>Модель для общения</h2>
                <p className="help">
                  {health &&
                    `ОЗУ: ${(health.ram_available / gib).toFixed(1)} ГиБ доступно из ${(health.ram_total / gib).toFixed(1)} ГиБ. `}
                  {components &&
                    `Диск WileyAI: ${(components.free_bytes / gib).toFixed(1)} ГиБ свободно.`}
                </p>
                <div className="button-row" aria-label="Варианты интеллекта">
                  <button
                    className="outline"
                    disabled={locked || pulling}
                    onClick={() =>
                      void action("Выбираю модель…", () =>
                        changeMode("local", recommendation),
                      )
                    }
                  >
                    Рекомендуемая · {recommendation}
                  </button>
                  <button
                    className="outline"
                    disabled={locked || pulling}
                    onClick={() =>
                      void action("Выбираю локальный режим…", () =>
                        changeMode("local"),
                      )
                    }
                  >
                    Другая локальная модель
                  </button>
                  <button
                    className="outline"
                    aria-pressed={progress.mode === "cloud"}
                    disabled={locked || pulling}
                    onClick={() =>
                      void action("Выбираю облачный режим…", () =>
                        changeMode("cloud"),
                      )
                    }
                  >
                    Облачный API
                  </button>
                  <button
                    className="outline"
                    aria-pressed={progress.mode === "skip"}
                    disabled={locked || pulling}
                    onClick={() =>
                      void action("Сохраняю выбор…", () => changeMode("skip"))
                    }
                  >
                    Продолжить без модели
                  </button>
                </div>
                {progress.mode === "skip" ? (
                  <p className="help">
                    Системные команды останутся доступны. Для свободного общения
                    можно позже подключить модель.
                  </p>
                ) : (
                  <>
                    {progress.mode === "local" && (
                      <div className="setup-engine">
                        <span role="status">Ollama · {ollamaLabel}</span>
                        {ollamaError && (
                          <p className="device-error">{ollamaError}</p>
                        )}
                        {loopback &&
                          components &&
                          brain &&
                          !brain.connected &&
                          !startingOllama &&
                          (ollamaInstalled ? (
                            <button
                              className="outline"
                              disabled={locked || installing}
                              onClick={() => void startOllama()}
                            >
                              {ollamaError
                                ? "Повторить запуск"
                                : "Запустить движок"}
                            </button>
                          ) : (
                            <button
                              className="outline"
                              disabled={locked || installing}
                              onClick={() =>
                                void action("Готовлю установку…", async () =>
                                  setComponents(
                                    await request(
                                      "/components/ollama/install",
                                      "POST",
                                    ),
                                  ),
                                )
                              }
                            >
                              Установить Ollama
                            </button>
                          ))}
                        {components?.job?.component === "ollama" && (
                          <div className="setup-download">
                            <small>{components.job.stage}</small>
                            {installing && (
                              <>
                                <progress
                                  max={100}
                                  value={components.job.progress ?? undefined}
                                />
                                <button
                                  className="outline"
                                  onClick={() =>
                                    void action(
                                      "Останавливаю загрузку…",
                                      async () =>
                                        setComponents(
                                          await request(
                                            "/components/cancel",
                                            "POST",
                                          ),
                                        ),
                                    )
                                  }
                                >
                                  Отменить установку
                                </button>
                              </>
                            )}
                          </div>
                        )}
                      </div>
                    )}
                    {progress.mode === "cloud" && (
                      <label>
                        Сервис модели
                        <select
                          aria-label="Сервис модели"
                          value={service}
                          disabled={locked}
                          onChange={(event) => {
                            const nextService = event.target
                              .value as keyof typeof services;
                            setService(nextService);
                            setAddress(services[nextService].url);
                            setKey("");
                            setModel("");
                            setBrain(undefined);
                          }}
                        >
                          {Object.entries(services).map(([id, item]) => (
                            <option key={id} value={id}>
                              {item.name}
                            </option>
                          ))}
                        </select>
                      </label>
                    )}
                    {(progress.mode === "local" ||
                      service === "compatible") && (
                      <details
                        className="settings-help"
                        open={progress.mode === "cloud" || undefined}
                      >
                        <summary>Адрес сервера модели</summary>
                        <label>
                          Адрес сервера модели
                          <input
                            aria-label="Адрес сервера модели"
                            value={address}
                            disabled={locked}
                            onChange={(event) => {
                              setAddress(event.target.value);
                              setBrain(undefined);
                            }}
                          />
                        </label>
                      </details>
                    )}
                    {progress.mode === "cloud" && (
                      <label>
                        Ключ API для мозга
                        <input
                          aria-label="Ключ API для мозга"
                          type="password"
                          autoComplete="off"
                          value={key}
                          disabled={locked}
                          onChange={(event) => setKey(event.target.value)}
                          placeholder={
                            config.has_api_key &&
                            config.base_url === selectedAddress
                              ? "Ключ сохранён в Windows"
                              : "Введите ключ сервиса"
                          }
                        />
                      </label>
                    )}
                    <label>
                      Модель для общения
                      <input
                        aria-label="Модель для общения"
                        value={model}
                        list="setup-model-list"
                        disabled={locked || pulling}
                        onChange={(event) => {
                          setModel(event.target.value);
                          setBrain(undefined);
                        }}
                      />
                      <datalist id="setup-model-list">
                        {knownModels.map((id) => (
                          <option key={id} value={id} />
                        ))}
                      </datalist>
                    </label>
                    {pickedModel && progress.mode === "local" && (
                      <p className="help">
                        {pickedModel.name} · {pickedModel.size} ·{" "}
                        {pickedModel.id === "qwen3:0.6b"
                          ? "рекомендуется от 2 ГиБ свободной ОЗУ"
                          : "для Qwen 4B рекомендуется от 8 ГиБ свободной ОЗУ"}
                      </p>
                    )}
                    <div className="button-row">
                      <button
                        className="outline"
                        disabled={locked || !model.trim()}
                        onClick={() =>
                          void action("Проверяю подключение…", async () => {
                            await saveBrain();
                            await verify(true);
                          })
                        }
                      >
                        Проверить подключение
                      </button>
                      {progress.mode === "local" && (
                        <button
                          className="outline"
                          disabled={
                            locked ||
                            pulling ||
                            !model.trim() ||
                            !brain?.connected ||
                            Boolean(brain?.model_available)
                          }
                          onClick={() =>
                            void action("Готовлю загрузку…", () =>
                              pullModel(
                                false,
                                job?.trusted_gguf === true &&
                                  job.status === "paused",
                              ),
                            )
                          }
                        >
                          {job?.status === "paused"
                            ? "Возобновить загрузку модели"
                            : job?.status === "error" ||
                                job?.status === "cancelled"
                              ? "Повторить загрузку модели"
                              : "Скачать выбранную модель"}
                        </button>
                      )}
                      {progress.mode === "local" && (
                        <button
                          className="outline"
                          disabled={
                            locked ||
                            pulling ||
                            !model.trim() ||
                            !brain?.connected ||
                            Boolean(brain?.model_available)
                          }
                          onClick={() =>
                            void action("Импортирую модель…", () =>
                              pullModel(true),
                            )
                          }
                        >
                          Импортировать GGUF
                        </button>
                      )}
                    </div>
                    {localEndpoint &&
                      job?.status === "error" &&
                      ["qwen3:0.6b", "qwen3.5:4b"].includes(model.trim()) && (
                        <button
                          className="primary"
                          disabled={locked || pulling || !brain?.connected}
                          onClick={() =>
                            void action("Готовлю проверенный GGUF…", () =>
                              pullModel(false, true),
                            )
                          }
                        >
                          {job.trusted_gguf
                            ? "Повторить загрузку GGUF"
                            : "Скачать и импортировать проверенный GGUF"}
                        </button>
                      )}
                    {brain && (
                      <p
                        className={brain.connected ? "help" : "device-error"}
                        role="status"
                      >
                        {brain.model_available
                          ? "Модель готова к работе"
                          : brain.connected
                            ? "Выбранная модель не скачана"
                            : brain.error}
                      </p>
                    )}
                    {job && (
                      <div className="setup-model-job" role="status">
                        {job.detail}
                        {pulling && (
                          <>
                            <progress
                              aria-label="Загрузка модели мозга"
                              max={100}
                              value={
                                job.total
                                  ? Math.min(
                                      100,
                                      (job.completed / job.total) * 100,
                                    )
                                  : undefined
                              }
                            />
                            <button
                              className="outline"
                              disabled={locked}
                              onClick={() =>
                                void action(
                                  "Приостанавливаю загрузку…",
                                  async () => {
                                    await request(
                                      `/jobs/${job.id}?pause=true`,
                                      "DELETE",
                                    );
                                    setJobs(await request("/jobs"));
                                  },
                                )
                              }
                            >
                              Пауза
                            </button>
                            <button
                              className="outline"
                              disabled={locked}
                              onClick={() =>
                                void action(
                                  "Останавливаю загрузку…",
                                  async () => {
                                    await request(`/jobs/${job.id}`, "DELETE");
                                    setJobs(await request("/jobs"));
                                  },
                                )
                              }
                            >
                              Отменить загрузку модели
                            </button>
                          </>
                        )}
                      </div>
                    )}
                  </>
                )}
              </>
            )}
            {progress.step === 2 && (
              <>
                <h2>Распознавание на компьютере</h2>
                <label className="setup-toggle">
                  <input
                    type="checkbox"
                    checked={progress.microphone}
                    disabled={locked}
                    onChange={(event) => {
                      const enabled = event.target.checked;
                      void action("Сохраняю выбор…", () =>
                        persist({ microphone: enabled }),
                      );
                    }}
                  />{" "}
                  Настроить голосовой ввод
                </label>
                <label>
                  Движок распознавания
                  <select
                    aria-label="Движок распознавания"
                    value={config.stt_model}
                    disabled={locked}
                    onChange={(event) => {
                      const value = event.target.value;
                      void action("Сохраняю распознавание…", async () => {
                        await save({ stt_model: value });
                        await persist({ microphone: true });
                      });
                    }}
                  >
                    {Object.entries(speechModels).map(
                      ([id, [name, detail]]) => (
                        <option key={id} value={id}>
                          {name} · {detail}
                          {voice?.installed_stt.includes(id)
                            ? " · установлено"
                            : ""}
                        </option>
                      ),
                    )}
                  </select>
                </label>
                {progress.microphone && (
                  <>
                    {voiceInstall(
                      config.stt_model,
                      config.stt_model === "gigaam-v3" ? "gigaam" : "whisper",
                      Boolean(voice?.installed_stt.includes(config.stt_model)),
                      speechModels[config.stt_model][1],
                    )}
                  </>
                )}
                {audioDevices("input")}
                {progress.microphone && (
                  <details className="settings-help">
                    <summary>Голосовой вызов и режим разговора</summary>
                    <label>
                      Режим разговора
                      <select
                        aria-label="Режим разговора"
                        disabled={locked}
                        value={config.conversation_endpoint_mode}
                        onChange={(event) => {
                          const value = event.target.value;
                          void action("Сохраняю режим…", () =>
                            save({ conversation_endpoint_mode: value }),
                          );
                        }}
                      >
                        <option value="auto">Автоматический</option>
                        <option value="commands">Короткие команды</option>
                        <option value="conversation">Разговор</option>
                        <option value="dictation">Диктовка</option>
                      </select>
                    </label>
                    <label className="setup-toggle">
                      <input
                        type="checkbox"
                        checked={config.conversation_wake_required}
                        disabled={locked}
                        onChange={(event) => {
                          const value = event.target.checked;
                          void action("Сохраняю голосовой вызов…", () =>
                            save({ conversation_wake_required: value }),
                          );
                        }}
                      />{" "}
                      Ожидать слово вызова во время разговора
                    </label>
                    {config.conversation_wake_required && (
                      <label>
                        Слово вызова
                        <input
                          key={config.conversation_wake_word}
                          defaultValue={config.conversation_wake_word}
                          maxLength={40}
                          onBlur={(event) => {
                            const value = event.target.value.trim();
                            if (value !== config.conversation_wake_word)
                              void action("Сохраняю слово…", () =>
                                save({ conversation_wake_word: value }),
                              );
                          }}
                        />
                      </label>
                    )}
                  </details>
                )}
              </>
            )}
            {progress.step === 3 && (
              <>
                <h2>Как будут звучать ответы</h2>
                <label>
                  Движок озвучки
                  <select
                    aria-label="Движок озвучки"
                    value={config.speak_answers ? tts : "text"}
                    disabled={locked || previewing}
                    onChange={(event) => {
                      const value = event.target.value as Tts | "text";
                      void action("Сохраняю озвучку…", () =>
                        selectVoice(value),
                      );
                    }}
                  >
                    <option value="text">Без озвучки</option>
                    {Object.entries(ttsOptions).map(([id, name]) => (
                      <option key={id} value={id}>
                        {name}
                      </option>
                    ))}
                  </select>
                </label>
                {config.speak_answers && (
                  <>
                    {tts === "cloud" ? (
                      <>
                        <CloudSpeechSettings
                          settings={config}
                          onChange={save}
                          flush={async () => {}}
                          onError={(reason) => setError(errorText(reason))}
                          onNotice={setNotice}
                          disabled={locked || previewing}
                        />
                        <p className="help">
                          При прослушивании пробная фраза отправляется
                          выбранному сервису и может расходовать его квоту.
                        </p>
                      </>
                    ) : (
                      <label>
                        Голос
                        <select
                          aria-label="Голос"
                          value={config.tts_voice}
                          disabled={locked || previewing}
                          onChange={(event) => {
                            const value = event.target.value;
                            void action("Сохраняю голос…", () =>
                              save({ tts_voice: value }),
                            );
                          }}
                        >
                          <option value="">По умолчанию</option>
                          {config.tts_voice &&
                            !voiceChoices?.some(
                              (entry) => entry.name === config.tts_voice,
                            ) && (
                              <option value={config.tts_voice}>
                                {config.tts_voice} · недоступен
                              </option>
                            )}
                          {voiceChoices?.map((entry) => (
                            <option key={entry.name} value={entry.name}>
                              {entry.label}
                            </option>
                          ))}
                        </select>
                      </label>
                    )}
                    {ttsWeights &&
                      ttsComponents[tts] &&
                      voiceInstall(
                        ttsWeights,
                        ttsComponents[tts],
                        Boolean(ttsInstalled),
                        catalog.find((item) => item.id === ttsWeights)?.size ||
                          "Веса выбранного голоса",
                      )}
                    <button
                      className="outline"
                      disabled={locked || Boolean(ttsWeights && !ttsInstalled)}
                      onClick={() => void sample()}
                    >
                      {previewing ? "Остановить пробу" : "Прослушать голос"}
                    </button>
                  </>
                )}
                {audioDevices("output")}
              </>
            )}
            {progress.step === 4 && (
              <SetupReadiness
                settings={config}
                microphone={progress.microphone}
                recognition={sttReady}
                disabled={locked}
                configure={(step) =>
                  void action("Открываю настройку…", () => go(step))
                }
                changeDevice={(next) =>
                  void action("Сохраняю устройство…", () =>
                    save({
                      audio_input_device_id: next.audio_input_device_id,
                      audio_output_device_id: next.audio_output_device_id,
                    }),
                  )
                }
                transcribe={transcribeSample}
                playVoice={playVoiceSample}
              />
            )}
          </section>
        </div>
        <footer className="setup-footer">
          <button
            className="outline"
            disabled={locked || progress.step === 0}
            onClick={() =>
              void action("Возвращаюсь…", () => go((progress.step - 1) as Step))
            }
          >
            Назад
          </button>
          <span>
            Шаг {progress.step + 1} из {steps.length}
          </span>
          {progress.step < 4 ? (
            <button
              className="primary"
              disabled={locked}
              onClick={() =>
                void action("Сохраняю настройку…", () =>
                  go((progress.step + 1) as Step),
                )
              }
            >
              {progress.step === 0
                ? "Начать настройку"
                : "Сохранить и продолжить"}
            </button>
          ) : (
            <button
              className="primary"
              disabled={locked}
              onClick={() =>
                void action("Завершаю настройку…", async () => {
                  await persist({ active: false, completed: true });
                  onClose();
                })
              }
            >
              Начать общение
            </button>
          )}
        </footer>
      </div>
    </main>
  );
}
