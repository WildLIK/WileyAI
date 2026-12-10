import { useEffect, useRef, useState } from "react";
import { request } from "./api";

type WindowOption = { ticket: string; title: string };
type Preview = { ticket: string; text: string };

export function WindowTextPanel({
  onError,
}: {
  onError: (error: unknown) => void;
}) {
  const [enabled, setEnabled] = useState(false);
  const [windows, setWindows] = useState<WindowOption[]>([]);
  const [selected, setSelected] = useState("");
  const [preview, setPreview] = useState<Preview>();
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState("");
  const [notice, setNotice] = useState("");
  const [working, setWorking] = useState(false);
  const pending = useRef<AbortController | null>(null);
  const grant = useRef("");

  function revokePreview() {
    const ticket = grant.current;
    grant.current = "";
    if (ticket)
      void request("/window-text/preview/" + ticket, "DELETE").catch(() => {});
  }
  useEffect(
    () => () => {
      pending.current?.abort();
      revokePreview();
    },
    [],
  );

  function clearPreview() {
    revokePreview();
    setPreview(undefined);
    setAnswer("");
  }
  function reset() {
    pending.current?.abort();
    pending.current = null;
    setEnabled(false);
    setWorking(false);
    setWindows([]);
    setSelected("");
    setQuestion("");
    setNotice("");
    clearPreview();
  }
  async function run<T>(
    route: string,
    body: unknown,
    accept: (result: T) => void,
  ) {
    if (!enabled || pending.current) return;
    const controller = new AbortController();
    pending.current = controller;
    setWorking(true);
    setNotice("");
    try {
      const result = await request<T>(
        "/window-text/" + route,
        "POST",
        body,
        controller.signal,
      );
      if (!controller.signal.aborted) accept(result);
    } catch (error) {
      if (!controller.signal.aborted) onError(error);
    } finally {
      if (pending.current === controller) {
        pending.current = null;
        setWorking(false);
      }
    }
  }
  function list() {
    clearPreview();
    setWindows([]);
    setSelected("");
    void run<WindowOption[]>("windows", undefined, (items) => {
      setWindows(items);
      if (!items.length) setNotice("Нет доступных окон.");
    });
  }
  function read() {
    if (!selected) return;
    clearPreview();
    void run<Preview>("read", { ticket: selected }, (value) => {
      grant.current = value.ticket;
      setPreview(value);
    });
    setSelected("");
    setWindows([]);
  }
  function analyze() {
    if (!preview) return;
    grant.current = "";
    setPreview(undefined);
    void run<{ text: string }>(
      "analyze",
      {
        ticket: preview.ticket,
        question: question.trim() || "Кратко объясни выделенный текст.",
      },
      (value) => setAnswer(value.text),
    );
  }

  return (
    <details
      className="card window-text-panel"
      onToggle={(event) => {
        if (!event.currentTarget.open) reset();
      }}
    >
      <summary>Помощь с выделенным текстом окна</summary>
      <p className="help">
        Выделите текст в другом окне, выберите это окно и проверьте
        предпросмотр. Ответ готовит локальная модель Ollama WileyAI.
      </p>
      <label className="checkbox">
        <input
          type="checkbox"
          checked={enabled}
          onChange={(event) =>
            event.currentTarget.checked ? setEnabled(true) : reset()
          }
        />
        Разрешить чтение выделения на этом экране
      </label>
      {enabled && (
        <>
          <div className="button-row">
            <button
              type="button"
              className="outline"
              disabled={working}
              onClick={list}
            >
              Показать окна
            </button>
          </div>
          {!!windows.length && (
            <>
              <label>
                Окно для чтения выделения
                <select
                  value={selected}
                  disabled={working}
                  onChange={(event) => setSelected(event.currentTarget.value)}
                >
                  <option value="">Выберите окно</option>
                  {windows.map((option) => (
                    <option key={option.ticket} value={option.ticket}>
                      {option.title}
                    </option>
                  ))}
                </select>
              </label>
              <button
                type="button"
                className="outline"
                disabled={working || !selected}
                onClick={read}
              >
                Считать выделение
              </button>
            </>
          )}
          {preview && (
            <section aria-label="Предпросмотр выделения">
              <pre>{preview.text}</pre>
              <label>
                Вопрос по выделению
                <textarea
                  value={question}
                  maxLength={400}
                  placeholder="Кратко объясни выделенный текст"
                  onChange={(event) => setQuestion(event.currentTarget.value)}
                />
              </label>
              <div className="button-row">
                <button
                  type="button"
                  className="outline"
                  disabled={working}
                  onClick={analyze}
                >
                  Обработать локально
                </button>
                <button type="button" className="subtle" onClick={clearPreview}>
                  Отмена
                </button>
              </div>
            </section>
          )}
          {working && <p role="status">Обрабатываю…</p>}
          {notice && <p role="status">{notice}</p>}
          {answer && (
            <section aria-label="Локальный ответ">
              <p>{answer}</p>
            </section>
          )}
        </>
      )}
    </details>
  );
}
