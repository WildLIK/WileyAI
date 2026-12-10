import { useEffect, useState } from "react";
import { request, errorText } from "./api";
import { poll } from "./polling";
import { ProcessStatus } from "./ProcessStatus";

type State = {
  items: {
    id: string;
    name: string;
    description: string;
    size: string;
    installed: boolean;
    available: boolean;
    restart: boolean;
    rollback: boolean;
  }[];
  job: {
    component: string;
    kind?: string;
    state: string;
    stage: string;
    progress: number | null;
  } | null;
};

type OllamaStatus = {
  kind: "managed" | "system" | "local_external" | "local_unknown" | "remote" | "unavailable" | "inactive";
  endpoint: string | null;
  version: string | null;
  deferred: boolean | null;
};

const ollamaLabels: Record<OllamaStatus["kind"], string> = {
  managed: "Встроенный Ollama",
  system: "Системный Ollama",
  local_external: "Другой локальный сервер Ollama",
  local_unknown: "Локальный сервер Ollama · процесс не определён",
  remote: "Удалённый сервер Ollama",
  unavailable: "Сервер Ollama недоступен или не сообщил версию",
  inactive: "Для общения выбран другой провайдер",
};

export function ComponentPanel({
  onReady,
  ids,
  expanded = false,
  installLabel = "Установить",
  canPause = false,
}: {
  onReady: () => void;
  ids?: string[];
  expanded?: boolean;
  installLabel?: string;
  canPause?: boolean;
}) {
  const [state, setState] = useState<State | null>(null);
  const [error, setError] = useState("");
  const [working, setWorking] = useState(false);
  const [open, setOpen] = useState(expanded);
  const [preferSystem, setPreferSystem] = useState<boolean | null>(null);
  const [ollama, setOllama] = useState<OllamaStatus | null>(null);
  const showOllama = open && preferSystem !== null && (!ids || ids.includes("ollama"));
  useEffect(() => {
    if (!showOllama) return;
    return poll(async (signal) => {
      try {
        const status = await request<OllamaStatus>("/settings/ollama/status", "GET", undefined, signal);
        if (!signal.aborted) setOllama(status);
      } catch {
        if (!signal.aborted) setOllama(null);
      }
    }, 5000);
  }, [showOllama, preferSystem]);
  useEffect(() => {
    let first = true;
    return poll(async (signal) => {
      try {
        const next = await request<State>(
          "/components",
          "GET",
          undefined,
          signal,
        );
        if (signal.aborted) return;
        setState(next);
        if (first) {
          setOpen(
            expanded ||
              !next.items.some((item) => item.installed) ||
              next.job?.state === "running",
          );
          if (next.items.some((item) => item.id === "ollama"))
            setPreferSystem(
              (
                (await request<{ prefer_system_ollama?: boolean }>(
                  "/settings",
                  "GET",
                  undefined,
                  signal,
                )) as { prefer_system_ollama?: boolean }
              ).prefer_system_ollama === true,
            );
        }
        first = false;
      } catch (error) {
        if (!signal.aborted) setError(errorText(error));
      }
    }, 2000);
  }, []);
  const action = async (work: () => Promise<unknown>) => {
    setWorking(true);
    setError("");
    try {
      await work();
      setState(await request<State>("/components"));
    } catch (error) {
      setError(errorText(error));
    } finally {
      setWorking(false);
    }
  };
  const installing = state?.job?.state === "running";
  const items =
    state?.items.filter((item) => !ids || ids.includes(item.id)) ?? [];
  return (
    <details
      className="component-panel"
      open={open}
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary>
        Компоненты{" "}
        {state && (
          <small>
            · {items.filter((item) => item.installed).length} из {items.length}{" "}
            установлено
            {installing ? " · идёт установка" : ""}
          </small>
        )}
      </summary>
      <p className="help">
        Для локальных моделей сначала установите движок, затем скачайте модель в
        категории ниже. Для облачных API эти компоненты не нужны.
      </p>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      <div className="component-list">
        {items.map((item) => (
          <div className="component-row" key={item.id}>
            <div>
              <strong>{item.name}</strong>
              <span>{item.description}</span>
              <small>
                {item.installed
                  ? item.restart
                    ? "Установлено · нужен перезапуск"
                    : "Готово"
                  : item.size}
              </small>
            </div>
            {item.restart ? (
              <button
                className="outline"
                disabled={working || installing}
                onClick={() => action(() => window.wiley.restart())}
              >
                Перезапустить
              </button>
            ) : item.id === "ollama" && item.installed ? (
              <button
                className="outline"
                disabled={working || installing}
                onClick={() =>
                  action(async () => {
                    await window.wiley.startOllama();
                    onReady();
                  })
                }
              >
                Запустить движок
              </button>
            ) : (
              <button
                className="outline"
                disabled={working || installing || item.installed}
                onClick={() =>
                  action(() =>
                    request(`/components/${item.id}/install`, "POST"),
                  )
                }
              >
                {item.installed
                  ? "Установлено"
                  : state?.job?.component === item.id &&
                      state.job.state === "paused"
                    ? "Возобновить установку"
                    : state?.job?.component === item.id &&
                        state.job.state === "error"
                      ? "Повторить установку"
                      : installLabel}
              </button>
            )}
            {item.installed && item.rollback && !item.restart && (
              <button
                className="outline"
                disabled={working || installing}
                onClick={() =>
                  action(async () => {
                    await request(`/components/${item.id}/rollback`, "POST");
                    onReady();
                  })
                }
              >
                Откатить версию
              </button>
            )}
          </div>
        ))}
      </div>
      {showOllama && (
        <p className="help" role="status">
          {ollama ? (
            <>
              <strong>{ollamaLabels[ollama.kind]}</strong>
              {ollama.version && ` · версия ${ollama.version}`}
              {ollama.endpoint && <> · <span>{ollama.endpoint}</span></>}
              {ollama.deferred && <><br />Предпочтение сохранено. Оно применяется при запуске на свободном порту 11434.</>}
              {ollama.kind === "local_unknown" && <><br />Применение предпочтения к текущему процессу не подтверждено.</>}
            </>
          ) : "Статус сервера Ollama пока недоступен."}
        </p>
      )}
      {items.some((item) => item.id === "ollama") && preferSystem !== null && (
        <label className="checkbox">
          <input
            type="checkbox"
            disabled={working || installing}
            checked={preferSystem}
            onChange={() =>
              action(async () => {
                const next = !preferSystem;
                await request("/settings/ollama", "PATCH", {
                  prefer_system_ollama: next,
                });
                setPreferSystem(next);
              })
            }
          />
          <span>
            Предпочитать системный Ollama
            <br />
            <small>
              Выбор для следующего запуска локального сервера WileyAI.
              Работающий сервер продолжает обслуживать запросы. Системный
              Ollama использует своё хранилище моделей.
            </small>
          </span>
        </label>
      )}
      {state?.job &&
        (items.some((item) => item.id === state.job?.component) ||
          (canPause && installing && state.job.kind !== "voice")) && (
          <div className="component-job" role="status" aria-live="polite">
            {installing && (
              <ProcessStatus
                kind="download"
                label="Устанавливаю компонент…"
                detail={state.job.stage}
                compact
              />
            )}
            <span>
              {
                state.items.find((item) => item.id === state.job!.component)
                  ?.name
              }
              : {state.job.stage}
            </span>
            {installing && (
              <>
                <progress
                  aria-label="Установка компонента"
                  max={100}
                  value={state.job.progress ?? undefined}
                />
                {canPause && (
                  <button
                    className="outline"
                    disabled={working}
                    onClick={() =>
                      action(() =>
                        request("/components/cancel?pause=true", "POST"),
                      )
                    }
                  >
                    Пауза установки
                  </button>
                )}
                <button
                  className="outline"
                  disabled={working}
                  onClick={() =>
                    action(() => request("/components/cancel", "POST"))
                  }
                >
                  Отменить установку
                </button>
              </>
            )}
          </div>
        )}
      <p className="help">
        Модели и компоненты хранятся отдельно от программы и сохраняются при её
        обновлении. Загрузка запускается только по нажатию «Установить».
      </p>
    </details>
  );
}
