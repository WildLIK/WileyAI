import { useEffect, useRef, useState } from "react";
import { request, type Settings } from "../api";
import { Microphone } from "./microphone";
import { playAudio } from "./devices";
import { rms, wav } from "./speech";

export function AudioDevices({
  settings,
  onChange,
  disabled: blocked,
  conversationActive = false,
  direction = "both",
  onTest,
  onSpeechSample,
  onActivity,
  saveImmediately = false,
  guide,
}: {
  settings: Settings;
  onChange: (settings: Settings) => void;
  disabled: boolean;
  conversationActive?: boolean;
  direction?: "input" | "output" | "both";
  onTest?: (direction: "input" | "output", state: string) => void;
  onSpeechSample?: (audio: Blob) => Promise<void>;
  onActivity?: (active: boolean) => void;
  saveImmediately?: boolean;
  guide?: "mic" | "recognition" | "speaker" | "wake";
}) {
  const [devices, setDevices] = useState<MediaDeviceInfo[]>([]);
  const [error, setError] = useState("");
  const [checking, setChecking] = useState(false);
  // The microphone check holds the same lease as a conversation.
  const disabled = blocked || (conversationActive && !checking);
  const [recording, setRecording] = useState(false);
  const [secondsLeft, setSecondsLeft] = useState(0);
  const countdown = useRef<ReturnType<typeof setInterval> | undefined>(
    undefined,
  );
  const [playing, setPlaying] = useState(false);
  const [level, setLevel] = useState(0);
  const [details, setDetails] = useState("");
  const [captureStatus, setCaptureStatus] = useState("");
  const [sample, setSample] = useState<Blob>();
  const [raw, setRaw] = useState(true);
  const microphone = useRef<Microphone | null>(null);
  const lease = useRef<string | undefined>(undefined);
  const output = useRef<AbortController | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const mounted = useRef(true);

  const fail = (error: unknown) => {
    if (
      !mounted.current ||
      (error instanceof DOMException && error.name === "AbortError")
    )
      return;
    setError(
      error instanceof Error ? error.message : "Не удалось проверить звук",
    );
  };
  async function refresh() {
    try {
      const items = await navigator.mediaDevices.enumerateDevices();
      if (mounted.current)
        setDevices(
          items.filter((item) =>
            ["audioinput", "audiooutput"].includes(item.kind),
          ),
        );
    } catch (error) {
      fail(error);
    }
  }
  function stopMicrophone() {
    const current = microphone.current;
    microphone.current = null;
    if (timer.current) clearTimeout(timer.current);
    clearInterval(countdown.current);
    timer.current = null;
    const held = lease.current;
    lease.current = undefined;
    void current
      ?.stop()
      .catch(fail)
      .finally(() => {
        if (held) void window.wiley.releaseConversation(held).catch(() => {});
      });
    if (mounted.current) {
      setChecking(false);
      setRecording(false);
      setLevel(0);
      setSecondsLeft(0);
    }
  }
  useEffect(() => {
    mounted.current = true;
    void refresh();
    const changed = () => {
      void refresh();
    };
    navigator.mediaDevices.addEventListener("devicechange", changed);
    const offStop = window.wiley.onStop(() => {
      stopMicrophone();
      output.current?.abort();
      onActivity?.(false);
    });
    return () => {
      mounted.current = false;
      offStop();
      navigator.mediaDevices.removeEventListener("devicechange", changed);
      stopMicrophone();
      output.current?.abort();
    };
  }, []);

  useEffect(() => {
    if (disabled) {
      stopMicrophone();
      output.current?.abort();
    }
  }, [disabled]);

  async function checkMicrophone(record = false) {
    if (microphone.current) {
      stopMicrophone();
      onActivity?.(false);
      return;
    }
    setError("");
    setDetails("");
    setCaptureStatus("");
    setSample(undefined);
    output.current?.abort();
    const current = new Microphone(settings.audio_input_device_id, false, raw);
    microphone.current = current;
    setChecking(true);
    setRecording(record);
    onActivity?.(true);
    const frames: Float32Array[] = [];
    let total = 0;
    let peak = 0,
      received = 0,
      maxRms = 0,
      framesCount = 0,
      squared = 0;
    let last = 0;
    try {
      const acquired = await window.wiley.acquireConversation();
      if (microphone.current !== current) {
        await window.wiley.releaseConversation(acquired);
        return;
      }
      lease.current = acquired;
      const permission = await navigator.permissions
        .query({ name: "microphone" as PermissionName })
        .catch(() => undefined);
      let windowsStatus = "";
      let windowsMuted = false;
      void request<{ available: boolean; muted?: boolean; volume?: number }>(
        "/setup/microphone",
      )
        .then((state) => {
          if (state.available) {
            windowsMuted =
              Boolean(state.muted) && !settings.audio_input_device_id;
            windowsStatus = `Вход Windows по умолчанию: уровень ${state.volume}% · ${state.muted ? "выключен" : "включён"}`;
          }
        })
        .catch(() => {});
      if (microphone.current !== current) return;
      const publish = () => {
        const info = current.captureInfo();
        setDetails(
          [
            info?.label || "Устройство без имени",
            info?.matchesSelection === false
              ? "ID не совпал с выбранным"
              : "Устройство соответствует выбору",
            `разрешение ${permission?.state ?? "неизвестно"} · дорожка ${info?.muted ? "без сигнала" : info?.enabled ? "включена" : "отключена"} · AudioContext ${info?.context ?? "—"}`,
            `поток ${info?.deviceRate ?? "?"} Гц → PCM ${current.sampleRate} Гц · ${framesCount} кадров · ${received} сэмплов`,
            `RMS ${received ? Math.sqrt(squared / received).toFixed(6) : "—"} · Peak ${received ? peak.toFixed(6) : "—"}`,
            windowsStatus,
          ].join("\n"),
        );
      };
      await current.start(
        (frame) => {
          if (microphone.current !== current) return;
          framesCount++;
          received += frame.length;
          for (const value of frame) {
            peak = Math.max(peak, Math.abs(value));
            squared += value * value;
          }
          const signal = rms(frame);
          maxRms = Math.max(maxRms, signal);
          if (record && total < current.sampleRate * 4) {
            frames.push(frame);
            total += frame.length;
          }
          if (performance.now() - last < 90) return;
          last = performance.now();
          setLevel(Math.min(1, maxRms * 8));
          maxRms = 0;
          publish();
        },
        (error) => {
          if (microphone.current !== current) return;
          onTest?.("input", "Микрофон отключился во время проверки");
          stopMicrophone();
          fail(error);
        },
      );
      if (microphone.current !== current) return;
      void refresh();
      publish();
      const seconds = record ? 4 : 7;
      const end = performance.now() + seconds * 1000;
      setSecondsLeft(seconds);
      countdown.current = setInterval(
        () =>
          setSecondsLeft(
            Math.max(0, Math.ceil((end - performance.now()) / 1000)),
          ),
        200,
      );
      timer.current = setTimeout(
        () => {
          publish();
          const status =
            peak > 0
              ? "Сигнал микрофона получен"
              : windowsMuted
                ? "Вход Windows выключен"
                : received
                  ? "PCM приходит с нулевым сигналом"
                  : "Микрофон открыт, PCM не поступает";
          setCaptureStatus(status);
          onActivity?.(false);
          onTest?.("input", status);
          stopMicrophone();
          if (record && total && peak > 0) {
            const samples = new Float32Array(total);
            let offset = 0;
            for (const frame of frames) {
              samples.set(frame, offset);
              offset += frame.length;
            }
            const audio = new Blob([wav(samples, current.sampleRate)], {
              type: "audio/wav",
            });
            setSample(audio);
            void onSpeechSample?.(audio).catch(fail);
          }
        },
        record ? 4000 : 7000,
      );
    } catch (error) {
      if (microphone.current !== current) return;
      onTest?.("input", "Не удалось открыть микрофон");
      stopMicrophone();
      fail(error);
    }
  }
  async function checkOutput(recording?: Blob) {
    if (output.current) {
      output.current.abort();
      return;
    }
    stopMicrophone();
    setError("");
    const controller = new AbortController();
    output.current = controller;
    setPlaying(true);
    if (!recording) onActivity?.(true);
    const rate = 16000;
    const samples = new Float32Array(rate);
    for (let index = 0; index < samples.length; index++) {
      const time = index / rate;
      if (time < 0.4 || time > 0.6) {
        const position = time < 0.4 ? time : time - 0.6;
        const envelope = Math.min(1, position / 0.02, (0.4 - position) / 0.02);
        samples[index] =
          0.12 *
          envelope *
          Math.sin(2 * Math.PI * (time < 0.4 ? 440 : 660) * time);
      }
    }
    try {
      await playAudio(
        recording || new Blob([wav(samples, rate)], { type: "audio/wav" }),
        settings.audio_output_device_id,
        controller.signal,
      );
      if (!controller.signal.aborted && !recording)
        onTest?.("output", "Приложение воспроизвело тестовый сигнал");
    } catch (error) {
      if (!controller.signal.aborted)
        onTest?.("output", "Не удалось воспроизвести сигнал");
      fail(error);
    } finally {
      if (output.current === controller) output.current = null;
      if (mounted.current) setPlaying(false);
      if (!recording) onActivity?.(false);
    }
  }

  function selector(
    kind: "audioinput" | "audiooutput",
    key: "audio_input_device_id" | "audio_output_device_id",
    label: string,
  ) {
    const items = devices.filter(
      (item) =>
        item.kind === kind && item.deviceId && item.deviceId !== "default",
    );
    const missing =
      settings[key] && !items.some((item) => item.deviceId === settings[key]);
    return (
      <label>
        {label}
        <select
          aria-label={label}
          value={settings[key]}
          disabled={disabled || checking || playing}
          onChange={(event) => {
            if (kind === "audioinput") {
              setDetails("");
              setCaptureStatus("");
              setSample(undefined);
            }
            onChange({ ...settings, [key]: event.target.value });
          }}
        >
          <option value="">По умолчанию Windows</option>
          {missing && (
            <option value={settings[key]}>
              Сохранённое устройство сейчас недоступно
            </option>
          )}
          {items.map((item, index) => (
            <option key={item.deviceId} value={item.deviceId}>
              {item.label ||
                `${kind === "audioinput" ? "Микрофон" : "Динамик"} ${index + 1}`}
            </option>
          ))}
        </select>
      </label>
    );
  }
  return (
    <div className={guide ? "audio-devices" : "card audio-devices"}>
      {!guide && <h2>Устройства звука</h2>}
      {!guide &&
        direction !== "output" &&
        selector("audioinput", "audio_input_device_id", "Микрофон")}
      {!guide &&
        direction !== "input" &&
        selector("audiooutput", "audio_output_device_id", "Динамик / наушники")}
      <div className="button-row">
        {direction !== "output" &&
          guide !== "recognition" &&
          guide !== "wake" && (
            <button
              className="outline"
              disabled={disabled || playing}
              onClick={() => void checkMicrophone()}
            >
              {checking ? "Остановить проверку" : "Проверить микрофон"}
            </button>
          )}
        {direction !== "output" && guide !== "mic" && (
          <button
            className="outline"
            disabled={disabled || playing}
            onClick={() => void checkMicrophone(true)}
          >
            {checking
              ? "Остановить запись"
              : onSpeechSample
                ? "Записать для распознавания"
                : "Записать 4 секунды"}
          </button>
        )}
        {direction !== "input" && (
          <button
            className="outline"
            disabled={disabled || checking}
            onClick={() => void checkOutput()}
          >
            {playing ? "Остановить сигнал" : "Проверить динамик"}
          </button>
        )}
        {!guide && (
          <button className="subtle" onClick={() => void refresh()}>
            Обновить устройства
          </button>
        )}
      </div>
      {sample && (
        <button
          className="outline"
          disabled={disabled || checking}
          onClick={() => void checkOutput(sample)}
        >
          {playing ? "Остановить фрагмент" : "Прослушать фрагмент"}
        </button>
      )}
      {checking && (
        <div className="microphone-meter">
          <meter aria-label="Уровень микрофона" min={0} max={1} value={level} />
          <span>
            {recording ? "Идёт запись" : "Измеряем входной сигнал"}
            {secondsLeft > 0 && " · " + secondsLeft + " с"}
          </span>
        </div>
      )}
      {captureStatus && <p role="status">{captureStatus}</p>}
      {error && (
        <div className="device-error" role="alert">
          {error}
          {error.startsWith("Нет доступа к микрофону.") && (
            <button
              className="outline"
              onClick={() =>
                void window.wiley.openMicrophoneSettings().catch(fail)
              }
            >
              Настройки микрофона Windows
            </button>
          )}
        </div>
      )}
      {!guide && (
        <p className="help">
          Устройства действуют для чата и аватара.{" "}
          {saveImmediately
            ? "Выбор сохраняется сразу."
            : "Изменения применяются после нажатия «Сохранить»."}
        </p>
      )}
      <details className="settings-help">
        <summary>Диагностика звука</summary>
        {guide &&
          direction !== "output" &&
          selector("audioinput", "audio_input_device_id", "Микрофон")}
        {guide &&
          direction !== "input" &&
          selector(
            "audiooutput",
            "audio_output_device_id",
            "Динамик / наушники",
          )}
        {direction !== "output" && (
          <label className="setup-toggle">
            <input
              type="checkbox"
              checked={raw}
              disabled={checking}
              onChange={(event) => setRaw(event.target.checked)}
            />
            Без шумоподавления и автогромкости Chromium
          </label>
        )}
        {details && <pre className="mic-details">{details}</pre>}
        {direction !== "output" && (
          <div className="button-row">
            <button
              className="outline"
              onClick={() => void window.wiley.openSoundSettings().catch(fail)}
            >
              Уровень входа в Windows
            </button>
            <button
              className="outline"
              onClick={() =>
                void window.wiley.openMicrophoneSettings().catch(fail)
              }
            >
              Разрешения микрофона
            </button>
          </div>
        )}
        <p className="help">
          Запись начинается только по кнопке. Фрагмент хранится в памяти до
          выхода с экрана.
        </p>
      </details>
    </div>
  );
}
