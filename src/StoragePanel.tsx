import { useEffect, useState } from "react";
import { errorText } from "./api";

export function formatBytes(bytes: number) {
  if (bytes < 1024) return bytes + " Б";
  const units = ["КиБ", "МиБ", "ГиБ", "ТиБ"];
  const power = Math.min(
    units.length,
    Math.floor(Math.log(bytes) / Math.log(1024)),
  );
  return (
    (bytes / 1024 ** power).toLocaleString("ru", { maximumFractionDigits: 1 }) +
    " " +
    units[power - 1]
  );
}

export function StoragePanel({ compact = false }: { compact?: boolean }) {
  const [state, setState] =
    useState<Awaited<ReturnType<typeof window.wiley.storageInfo>>>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    void window.wiley
      .storageInfo()
      .then((result) => {
        if (active) setState(result);
      })
      .catch((reason) => {
        if (active) setError(errorText(reason));
      });
    return () => {
      active = false;
    };
  }, []);
  async function action(work: () => Promise<unknown>) {
    setBusy(true);
    setError("");
    try {
      await work();
    } catch (reason) {
      setError(errorText(reason));
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="card storage-panel">
      <h2>Хранилище</h2>
      {state && (
        <>
          <p className="storage-path">{state.root}</p>
          <p>
            Диск {state.drive} · свободно {formatBytes(state.free)} из{" "}
            {formatBytes(state.total)}
          </p>
          {!compact && (
            <dl>
              <dt>Модели</dt>
              <dd>{formatBytes(state.sizes.models)}</dd>
              <dt>Движки и зависимости</dt>
              <dd>{formatBytes(state.sizes.components)}</dd>
              <dt>Кеш и временные файлы</dt>
              <dd>{formatBytes(state.sizes.cache)}</dd>
            </dl>
          )}
          {!compact && state.categories && (
            <dl className="storage-categories">
              {(
                [
                  ["models", "Модели"],
                  ["components", "Компоненты"],
                  ["cache", "Кеш и загрузки"],
                ] as const
              ).map(([key, label]) => (
                <div key={key}>
                  <dt>{label}</dt>
                  <dd>
                    <span className="storage-path">
                      {state.categories![key]}
                    </span>
                    <button
                      className="outline"
                      disabled={busy}
                      onClick={() =>
                        void action(() => window.wiley.moveCategory(key))
                      }
                    >
                      Перенести…
                    </button>
                  </dd>
                </div>
              ))}
            </dl>
          )}
          {state.notice && <p role="status">{state.notice}</p>}
          {state.pending && (
            <p className="storage-path">
              Незавершённый перенос в {state.pending}
            </p>
          )}
        </>
      )}
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      <div className="button-row">
        <button
          className="outline"
          disabled={!state || busy}
          onClick={() => void action(() => window.wiley.openStorage())}
        >
          Открыть папку
        </button>
        <button
          className="outline"
          disabled={!state || busy}
          onClick={() => void action(() => window.wiley.moveStorage())}
        >
          Изменить расположение
        </button>
        {state?.pending && (
          <button
            className="outline"
            disabled={busy}
            onClick={() => void action(() => window.wiley.moveStorage(true))}
          >
            Возобновить перенос
          </button>
        )}
        {!compact && (
          <button
            className="outline"
            disabled={!state || busy}
            onClick={() =>
              void action(async () =>
                setState(await window.wiley.clearStorageCache()),
              )
            }
          >
            Очистить кеш установки
          </button>
        )}
        {!compact && (
          <button
            className="subtle"
            disabled={busy}
            onClick={() =>
              void action(async () =>
                setState(await window.wiley.storageInfo()),
              )
            }
          >
            Обновить объём
          </button>
        )}
      </div>
    </div>
  );
}
