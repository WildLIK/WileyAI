import { useEffect, useRef, useState } from "react";
import { errorText, request, type Settings } from "./api";
import { AudioDevices } from "./voice/AudioDevices";
import { inspectActivation } from "./voice/activation";

const rows = [
  ["Интеллект", 1],
  ["Микрофон", 2],
  ["Распознавание", 2],
  ["Динамики", 3],
  ["Озвучка", 3],
  ["Голосовой вызов", 2],
] as const;
const labels = {
  waiting: "○ Не проверено",
  action: "◷ Ожидается ваше действие",
  running: "◌ Выполняется проверка",
  ok: "✓ Работает",
  error: "! Ошибка",
  skip: "— Пропущено",
};
const phases: Record<string, string> = {
  preparing: "Подготовка движка",
  loading_runtime: "Загрузка Python и Torch",
  loading_weights: "Загрузка модели голоса",
  synthesizing: "Синтез фразы",
  playing: "Воспроизведение фразы",
};
type Result = { state: keyof typeof labels; detail?: string };

export function SetupReadiness({
  settings,
  microphone,
  recognition,
  disabled,
  configure,
  changeDevice,
  transcribe,
  playVoice,
}: {
  settings: Settings;
  microphone: boolean;
  recognition: boolean;
  disabled: boolean;
  configure: (step: 1 | 2 | 3) => void;
  changeDevice: (next: Settings) => void;
  transcribe: (audio: Blob, signal?: AbortSignal) => Promise<string>;
  playVoice: (
    signal: AbortSignal,
    onPhase?: (phase: string) => void,
  ) => Promise<void>;
}) {
  const [index, setIndex] = useState(-1);
  const [results, setResults] = useState<Result[]>(() =>
    rows.map(() => ({ state: "waiting" })),
  );
  const [heard, setHeard] = useState(false);
  const [spokenText, setSpokenText] = useState("");
  const [blocked, setBlocked] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [started, setStarted] = useState(0);
  const [elapsed, setElapsed] = useState(0);
  const panel = useRef<HTMLDivElement>(null);
  const operation = useRef<AbortController | undefined>(undefined);
  function setResult(at: number, result: Result) {
    setResults((previous) =>
      previous.map((value, i) => (i === at ? result : value)),
    );
  }
  function move(next: number) {
    operation.current?.abort();
    setHeard(false);
    setSpokenText("");
    setBlocked(false);
    setStarted(0);
    setElapsed(0);
    setIndex(next);
    setAttempt((value) => value + 1);
  }
  function finish(result: Result) {
    setResult(index, result);
    setStarted(0);
    if (result.state === "ok" || result.state === "skip") move(index + 1);
  }
  useEffect(() => {
    if (!started) return;
    const timer = setInterval(
      () => setElapsed(Math.floor((Date.now() - started) / 1000)),
      200,
    );
    return () => clearInterval(timer);
  }, [started]);

  useEffect(() => {
    if (index < 0 || index >= rows.length) return;
    const controller = new AbortController();
    operation.current = controller;
    const done = (result: Result) => {
      if (!controller.signal.aborted) finish(result);
    };
    setResult(index, { state: "action" });
    if (index === 0) {
      if (!settings.llm_enabled)
        done({ state: "skip", detail: "Режим без разговорной модели" });
      else if (
        settings.provider !== "ollama" ||
        !/^http:\/\/(127\.0\.0\.1|localhost|\[::1\])(?::\d+)?\/?$/.test(
          settings.base_url,
        )
      )
        done({
          state: "skip",
          detail: "Пробный запрос выполняется на локальном Ollama",
        });
      else {
        setResult(index, {
          state: "running",
          detail: "Подключение и генерация",
        });
        void request<{ text: string }>(
          "/setup/generate",
          "POST",
          undefined,
          controller.signal,
        )
          .then((answer) => done({ state: "ok", detail: answer.text }))
          .catch((error) => done({ state: "error", detail: errorText(error) }));
      }
    } else if ([1, 2, 5].includes(index) && !microphone)
      done({ state: "skip", detail: "Голосовой ввод пропущен" });
    else if (index === 5 && !settings.conversation_wake_required)
      done({ state: "skip", detail: "Режим обращения по имени выключен" });
    else if ((index === 2 || index === 5) && !recognition) {
      setBlocked(true);
      done({
        state: "action",
        detail: "Установите модель распознавания или пропустите проверку",
      });
    } else if (
      index === 4 &&
      (!settings.speak_answers || settings.tts_engine === "cloud")
    )
      done({
        state: "skip",
        detail: settings.speak_answers
          ? "Облачная проба доступна в настройке озвучки"
          : "Ответы текстом",
      });
    return () => controller.abort();
  }, [index, attempt]);

  useEffect(() => {
    panel.current?.scrollIntoView({ block: "nearest" });
  }, [index, attempt]);

  async function checkSpeech(blob: Blob) {
    const signal = operation.current?.signal;
    if (!signal) return;
    setBlocked(true);
    setStarted(Date.now());
    setResult(index, {
      state: "running",
      detail: "Запись завершена. Распознаю локально…",
    });
    try {
      const text = await transcribe(
        blob,
        AbortSignal.any([signal, AbortSignal.timeout(95_000)]),
      );
      if (signal.aborted) return;
      if (!text.trim()) {
        finish({
          state: "error",
          detail: "Речь не распознана. Проверьте сигнал и повторите запись.",
        });
        return;
      }
      if (index === 5) {
        const detected = inspectActivation(
          text,
          settings.conversation_wake_word,
          true,
        ).accepted;
        finish({
          state: detected ? "ok" : "error",
          detail: detected
            ? "Обращение обнаружено в записи"
            : "Имя не распознано в начале фразы",
        });
      } else {
        setSpokenText(text);
        finish({ state: "action", detail: "Подтвердите распознанный текст" });
      }
    } catch (error) {
      if (!signal.aborted) finish({ state: "error", detail: errorText(error) });
    }
  }
  async function checkVoice() {
    const signal = operation.current?.signal;
    if (!signal) return;
    setResult(index, { state: "running", detail: phases.preparing });
    setStarted(Date.now());
    try {
      await playVoice(
        AbortSignal.any([signal, AbortSignal.timeout(120_000)]),
        (phase) => {
          if (!signal.aborted)
            setResult(index, {
              state: "running",
              detail: phases[phase] ?? phases.preparing,
            });
        },
      );
      if (!signal.aborted) {
        setHeard(true);
        finish({ state: "action", detail: "Воспроизведение завершилось" });
      }
    } catch (error) {
      if (!signal.aborted) finish({ state: "error", detail: errorText(error) });
    }
  }

  const active = results[index];
  const instructions = [
    "Проверяем подключение и генерацию ответа.",
    "Произнесите несколько слов для проверки микрофона.",
    "После начала записи произнесите: «Вайли, сколько времени?»",
    "Воспроизведите тестовый сигнал.",
    "Воспроизведите пробную фразу выбранным голосом.",
    `Произнесите «${settings.conversation_wake_word}». Проверяется обращение к открытому голосовому режиму, команда не запускается.`,
  ];

  return (
    <div>
      <dl className="setup-checklist">
        {rows.map(([label], i) => (
          <div
            key={label}
            className={index === i ? "checking-now" : undefined}
            aria-current={index === i ? "step" : undefined}
          >
            <div>
              <dt>{label}</dt>
              <dd className={"readiness-" + results[i].state}>
                {labels[results[i].state]}
                {results[i].detail && " · " + results[i].detail}
              </dd>
            </div>
            {index >= rows.length && (
              <button className="outline" onClick={() => move(i)}>
                Повторить: {label}
              </button>
            )}
          </div>
        ))}
      </dl>
      {(index < 0 || index >= rows.length) && (
        <button
          className="outline"
          disabled={disabled}
          onClick={() => {
            setResults(rows.map(() => ({ state: "waiting" })));
            move(0);
          }}
        >
          Проверить готовность
        </button>
      )}
      {active && (
        <div className="card" ref={panel} aria-live="polite">
          <strong>{rows[index][0]}</strong>
          <p>{instructions[index]}</p>
          {active.detail && (
            <p className={"readiness-" + active.state}>
              {active.detail}
              {started > 0 && ` · ${elapsed} с`}
            </p>
          )}
          {["action", "running"].includes(active.state) &&
            !blocked &&
            !heard &&
            [1, 2, 3, 5].includes(index) && (
              <AudioDevices
                key={attempt}
                settings={settings}
                disabled={disabled}
                direction={index === 3 ? "output" : "input"}
                onChange={changeDevice}
                saveImmediately
                guide={
                  index === 1
                    ? "mic"
                    : index === 3
                      ? "speaker"
                      : index === 2
                        ? "recognition"
                        : "wake"
                }
                onActivity={(busy) =>
                  setResult(index, { state: busy ? "running" : "action" })
                }
                onSpeechSample={
                  index === 2 || index === 5 ? checkSpeech : undefined
                }
                onTest={(direction, state) => {
                  if (direction === "output") {
                    if (state.startsWith("Приложение")) setHeard(true);
                    else finish({ state: "error", detail: state });
                  } else if (
                    index === 1 &&
                    state === "Сигнал микрофона получен"
                  )
                    finish({ state: "ok", detail: "Микрофон работает" });
                  else if (state !== "Сигнал микрофона получен")
                    finish({ state: "error", detail: state });
                }}
              />
            )}
          {index === 4 && active.state === "action" && !heard && (
            <button className="outline" onClick={() => void checkVoice()}>
              Прослушать голос
            </button>
          )}
          {spokenText && (
            <>
              <p>Распознано: {spokenText}</p>
              <button
                className="outline"
                onClick={() => finish({ state: "ok", detail: spokenText })}
              >
                Распознано правильно
              </button>
            </>
          )}
          {heard && (
            <>
              <p>
                {index === 3 ? "Вы слышите звук?" : "Вы слышите мой голос?"}
              </p>
              <div className="button-row">
                <button
                  className="outline"
                  onClick={() => finish({ state: "ok" })}
                >
                  Да
                </button>
                <button
                  className="outline"
                  onClick={() => {
                    setHeard(false);
                    finish({
                      state: "error",
                      detail: "Проверьте выбранный выход и громкость в Windows",
                    });
                  }}
                >
                  Нет
                </button>
              </div>
            </>
          )}
          <div className="button-row">
            {active.state === "running" && (index === 4 || blocked) && (
              <button className="outline" onClick={() => move(index)}>
                Отменить проверку
              </button>
            )}
            {(active.state === "error" || blocked || heard) &&
              active.state !== "running" && (
                <>
                  <button
                    className="outline"
                    onClick={() => configure(rows[index][1])}
                  >
                    {index === 2
                      ? "Настроить распознавание"
                      : index === 4
                        ? "Выбрать голос"
                        : "Настроить"}
                  </button>
                  <button className="outline" onClick={() => move(index)}>
                    Повторить проверку
                  </button>
                </>
              )}
            {active.detail === "Вход Windows выключен" && (
              <button
                className="outline"
                onClick={() => void window.wiley.openSoundSettings()}
              >
                Настройки звука Windows
              </button>
            )}
            <button
              className="subtle"
              onClick={() => finish({ state: "skip" })}
            >
              Пропустить
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
