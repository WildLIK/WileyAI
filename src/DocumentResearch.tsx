import { useEffect, useMemo, useRef, useState } from "react";
import { scopedRequest } from "./api";

type Status = "ready" | "running" | "confirmation" | "completed" | "cancelled" | "failed";
type Research = {
  id: string;
  goal: string;
  status: Status;
  reason: string | null;
  steps: { tool: string; status: Status | "pending" | "verified" }[];
  preview: { title: string; text: string; digest: string } | null;
};

const route = "/plans/research";
const labels: Record<string, string> = {
  "documents.search": "Поиск по выбранным документам",
  "mcp.compare_document_matches": "Локальное сравнение MCP",
  "documents.compose": "Подготовка сводки",
  "notes.create": "Сохранение заметки",
  pending: "Ожидает",
  verified: "Проверено",
  ready: "Готово к запуску",
  running: "В работе",
  confirmation: "Ждёт подтверждения",
  completed: "Заметка сохранена",
  cancelled: "Отменено",
  failed: "Остановлено",
};
const reasons: Record<string, string> = {
  sources_changed: "Выбранный источник изменился или больше недоступен. Создайте сводку заново.",
  no_matches: "В выбранных документах не найдено совпадений по теме.",
  time_budget: "Время задачи истекло.",
  attempt_budget: "Достигнут лимит попыток.",
  approval_changed: "Черновик изменился. Создайте сводку заново.",
  mcp_timeout: "Локальный сервер сравнения не ответил вовремя.",
  mcp_disconnected: "Локальный сервер сравнения недоступен.",
  permission_revoked: "Разрешение MCP отозвано.",
};

export function DocumentResearch({
  conversationId,
  selected,
  disabled,
}: {
  conversationId: string;
  selected: string[];
  disabled: boolean;
}) {
  const request = useMemo(() => scopedRequest(conversationId), [conversationId]);
  const [topic, setTopic] = useState("");
  const [allow, setAllow] = useState(false);
  const [task, setTask] = useState<Research | null>(null);
  const [ready, setReady] = useState(false);
  const [posting, setPosting] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [error, setError] = useState("");
  const pending = useRef<{ key: string; id: string } | null>(null);
  const inFlight = useRef(false);
  const epoch = useRef(0);

  useEffect(() => {
    const controller = new AbortController();
    const ticket = epoch.current;
    request<Research | null>(route, "GET", undefined, controller.signal)
      .then((result) => {
        if (!controller.signal.aborted && ticket === epoch.current) setTask(result);
      })
      .catch(() => {
        if (!controller.signal.aborted) setError("Состояние сводки недоступно.");
      })
      .finally(() => {
        if (!controller.signal.aborted) setReady(true);
      });
    return () => {
      controller.abort();
      ++epoch.current;
    };
  }, [request]);

  useEffect(() => {
    if (!task || !(task.status === "running" || (task.status === "ready" && posting))) return;
    const controller = new AbortController();
    const timer = window.setInterval(() => {
      const ticket = epoch.current;
      request<Research>(route + "/" + task.id, "GET", undefined, controller.signal)
        .then((result) => {
          if (!controller.signal.aborted && ticket === epoch.current) {
            setTask((current) => current?.id === result.id
              && (current.status === "ready" || current.status === "running") ? result : current);
          }
        })
        .catch(() => {});
    }, 1400);
    return () => {
      controller.abort();
      clearInterval(timer);
    };
  }, [task?.id, task?.status, posting, request]);

  async function submit(work: () => Promise<Research>, stop = false) {
    if (!stop && inFlight.current) return;
    const ticket = ++epoch.current;
    if (stop) {
      setStopping(true);
    } else {
      inFlight.current = true;
      setPosting(true);
    }
    setError("");
    try {
      const result = await work();
      if (ticket === epoch.current) setTask(result);
    } catch (problem) {
      if (ticket === epoch.current) {
        setError(problem instanceof Error ? problem.message : "Не удалось получить состояние задачи.");
        const current = await request<Research | null>(route).catch(() => undefined);
        if (ticket === epoch.current && current !== undefined) setTask(current);
      }
    } finally {
      if (stop) {
        setStopping(false);
      } else {
        inFlight.current = false;
        setPosting(false);
      }
    }
  }

  async function start() {
    const key = JSON.stringify([topic.trim(), selected]);
    const id = pending.current?.key === key ? pending.current.id : crypto.randomUUID().replaceAll("-", "");
    pending.current = { key, id };
    await submit(async () => {
      const run = await request<Research>(route, "POST", {
        id,
        topic: topic.trim(),
        document_ids: selected,
        allow_comparison: allow,
      });
      setTask(run);
      const result = await request<Research>(route + "/" + run.id + "/run", "POST");
      pending.current = null;
      return result;
    });
  }

  const active = task && ["ready", "running", "confirmation"].includes(task.status);
  const valid = selected.length >= 2 && selected.length <= 5 && topic.trim().length >= 2 && allow;
  return (
    <details className="card document-preview research-panel" open={task ? true : undefined}>
      <summary>Локальная сводка</summary>
      {!active && (
        <form className="research-form" onSubmit={(event) => {
          event.preventDefault();
          if (ready && !disabled && valid) void start();
        }}>
          <label>
            Тема сводки
            <input maxLength={160} value={topic} disabled={disabled || posting}
              onChange={(event) => setTopic(event.target.value)} />
          </label>
          <p className="help">Выберите 2–5 документов в списке. Выбрано {selected.length}.</p>
          <label className="research-consent">
            <input type="checkbox" checked={allow} disabled={disabled || posting}
              onChange={(event) => setAllow(event.target.checked)} />
            Разрешить локальному серверу MCP сравнить числовые совпадения
          </label>
          <button type="submit" className="primary" disabled={!ready || disabled || posting || !valid}>
            Подготовить сводку
          </button>
        </form>
      )}
      {task && (
        <>
          <p role="status">{task.goal} · {labels[task.status]}</p>
          <ol>
            {task.steps.map(({ tool, status }) => (
              <li key={tool}>{labels[tool] ?? tool} — {labels[status]}</li>
            ))}
          </ol>
          {task.reason && <p role="status">{reasons[task.reason] || "Не удалось завершить шаг сводки."}</p>}
          {task.preview && (
            <>
              <h2>{task.preview.title}</h2>
              <pre>{task.preview.text}</pre>
            </>
          )}
          {active && (
            <div className="button-row">
              {task.status === "ready" && !posting && (
                <button className="primary" disabled={disabled || stopping} onClick={() =>
                  void submit(() => request(route + "/" + task.id + "/run", "POST"))}>Продолжить</button>
              )}
              {task.preview && (
                <button className="primary" disabled={disabled || posting || stopping} onClick={() => {
                  const digest = task.preview?.digest;
                  if (digest) void submit(() => request(route + "/" + task.id + "/confirm", "POST", { digest }));
                }}>Сохранить в заметки</button>
              )}
              <button className="outline" disabled={stopping} onClick={() =>
                void submit(() => request(route + "/" + task.id + "/cancel", "POST"), true)}>Отменить сводку</button>
              <button className="subtle" disabled={stopping} onClick={() =>
                void submit(() => request(route + "/" + task.id + "/revoke", "POST"), true)}>Отозвать MCP</button>
            </div>
          )}
        </>
      )}
      {error && <p role="alert">{error}</p>}
    </details>
  );
}
