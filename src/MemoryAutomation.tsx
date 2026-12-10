import { useEffect, useState } from "react";
import { request, scopedRequest } from "./api";

const allowed = ["preference", "project"] as const;
type Category = (typeof allowed)[number];
type Policy = { categories: Category[] };

const sectionTitles: Record<string, string> = {
  goal: "Цели",
  technology: "Технологии",
  status: "Состояние",
  decision: "Решения",
  version: "Версии",
  issue: "Проблемы",
  task: "Задачи из памяти",
  milestone: "Этапы",
  other: "Другие сведения",
};
const platformName = (platform: string) =>
  platform === "android"
    ? "Android"
    : platform === "windows"
      ? "Windows"
      : "Проект";

type Entry = {
  id: string;
  revision: number;
  content: string;
  value?: string;
  platform?: string;
  updated: string | null;
  source_kind: string;
  confidence: "confirmed" | "repeated";
};
type Conflict = { field: string; platform: string; items: Entry[] };
type Duplicate = Entry & { keep_id: string; keep_revision: number };
type Review = {
  duplicates: Duplicate[];
  expired: (Entry & { expires_at: string })[];
  conflicts: Conflict[];
  limited: boolean;
};
type Project = {
  project: { id: string; name: string } | null;
  sections: Record<string, Entry[]>;
  tasks: { id: string; title: string; due: string | null; done: number }[];
  conflicts: Conflict[];
  limited: boolean;
};
type Feedback = { onError: (error: unknown) => void };

function origin(entry: Entry) {
  return entry.confidence === "repeated"
    ? "Повторено в двух разговорах"
    : "Подтверждённая запись";
}

export function MemoryAutomationPolicy({ onError }: Feedback) {
  const [open, setOpen] = useState(false);
  const [policy, setPolicy] = useState<Policy>();
  const [selected, setSelected] = useState<Category[]>([]);
  const [pending, setPending] = useState(false);
  const [notice, setNotice] = useState("");
  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    request<Policy>("/memory-automation", "GET", undefined, controller.signal)
      .then((value) => {
        if (controller.signal.aborted) return;
        setPolicy(value);
        setSelected(value.categories);
      })
      .catch((error) => {
        if (controller.signal.aborted) return;
        setNotice("Не удалось прочитать разрешение.");
        onError(error);
      });
    return () => controller.abort();
  }, [open, onError]);

  async function save() {
    setPending(true);
    setNotice("");
    try {
      const value = await request<Policy>("/memory-automation", "PUT", {
        categories: selected,
      });
      setPolicy(value);
      setSelected(value.categories);
      setNotice(
        value.categories.length
          ? "Выбранные категории сохранены."
          : "Автосохранение выключено.",
      );
    } catch (error) {
      onError(error);
    } finally {
      setPending(false);
    }
  }

  return (
    <details
      className="card memory-sharing"
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary>Автосохранение памяти</summary>
      {open && !policy && !notice && <p role="status">Проверяю разрешение…</p>}
      {policy && (
        <>
          <p>
            При включённых предложениях сохраняются только совпадающие явные
            утверждения из двух местных разговоров в разные дни после согласия.
          </p>
          <fieldset className="memory-sharing-categories" disabled={pending}>
            <legend>Разрешить автосохранение на этом компьютере</legend>
            {allowed.map((category) => (
              <label key={category}>
                <input
                  type="checkbox"
                  checked={selected.includes(category)}
                  onChange={(event) => {
                    const checked = event.currentTarget.checked;
                    setSelected((value) =>
                      checked
                        ? [...value, category]
                        : value.filter((item) => item !== category),
                    );
                    setNotice("");
                  }}
                />
                {category === "preference"
                  ? "Устойчивые предпочтения"
                  : "Цели, технологии и решения проектов"}
              </label>
            ))}
          </fieldset>
          <button
            type="button"
            disabled={
              pending ||
              allowed.every(
                (item) =>
                  policy.categories.includes(item) === selected.includes(item),
              )
            }
            onClick={() => void save()}
          >
            Сохранить выбор
          </button>
        </>
      )}
      {notice && <p role="status">{notice}</p>}
    </details>
  );
}

export function MemoryProjectSummary({
  conversationId,
  onError,
}: Feedback & { conversationId: string }) {
  const [summary, setSummary] = useState<Project>();
  const [pending, setPending] = useState(false);
  async function load() {
    setPending(true);
    try {
      setSummary(
        await scopedRequest(conversationId)<Project>("/memory-project-summary"),
      );
    } catch (error) {
      onError(error);
    } finally {
      setPending(false);
    }
  }

  return (
    <details className="card memory-sharing">
      <summary>Сводка проекта</summary>
      <button type="button" disabled={pending} onClick={() => void load()}>
        {summary ? "Обновить сводку" : "Собрать сводку"}
      </button>
      {pending && <p role="status">Читаю записи проекта…</p>}
      {summary && !summary.project && (
        <p>Откройте разговор нужного проекта, чтобы увидеть его сводку.</p>
      )}
      {summary?.project && (
        <>
          <h3>{summary.project.name}</h3>
          {Object.entries(summary.sections).map(
            ([field, entries]) =>
              entries.length > 0 && (
                <div key={field}>
                  <strong>{sectionTitles[field]}</strong>
                  <ul>
                    {entries.map((item) => (
                      <li key={item.id}>
                        {item.platform
                          ? `${platformName(item.platform)} · `
                          : ""}
                        {item.value || item.content}
                        <small> · {origin(item)}</small>
                      </li>
                    ))}
                  </ul>
                </div>
              ),
          )}
          {summary.tasks.length > 0 && (
            <div>
              <strong>Задачи проекта</strong>
              <ul>
                {summary.tasks.map((item) => (
                  <li key={item.id}>
                    {item.title} · {item.done ? "выполнена" : "открыта"}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {summary.conflicts.map((item) => (
            <p key={`${item.field}:${item.platform}`}>
              Требует уточнения · {sectionTitles[item.field]} ·{" "}
              {platformName(item.platform)}.
            </p>
          ))}
          {!summary.tasks.length &&
            !Object.values(summary.sections).some((items) => items.length) &&
            !summary.conflicts.length && <p>Актуальных сведений пока нет.</p>}
          {summary.limited && (
            <p>
              Часть записей за пределами выборки. Состояние и версии можно
              проверить в списке памяти.
            </p>
          )}
        </>
      )}
    </details>
  );
}

export function MemoryConsolidation({
  conversationId,
  onChanged,
  onError,
}: Feedback & { conversationId: string; onChanged: () => Promise<void> }) {
  const [review, setReview] = useState<Review>();
  const [pending, setPending] = useState(false);
  const [notice, setNotice] = useState("");
  const [choice, setChoice] = useState<{
    entry: Entry;
    action: "archive_duplicate" | "archive_expired" | "mark_disputed";
    other?: { id: string; revision: number };
  }>();
  const scoped = scopedRequest(conversationId);

  async function load() {
    setPending(true);
    setNotice("");
    setChoice(undefined);
    try {
      setReview(await scoped<Review>("/memory-consolidation"));
    } catch (error) {
      onError(error);
    } finally {
      setPending(false);
    }
  }

  async function apply() {
    if (!choice) return;
    setPending(true);
    try {
      await scoped("/memory-consolidation", "POST", {
        id: choice.entry.id,
        revision: choice.entry.revision,
        action: choice.action,
        keep_id: choice.other?.id,
        keep_revision: choice.other?.revision,
      });
      setChoice(undefined);
      setReview(await scoped<Review>("/memory-consolidation"));
      await onChanged();
      setNotice(
        choice.action === "mark_disputed"
          ? "Запись помечена как спорная."
          : "Запись перемещена в архив.",
      );
    } catch (error) {
      onError(error);
    } finally {
      setPending(false);
    }
  }

  return (
    <details className="card memory-sharing">
      <summary>Проверка и упорядочивание памяти</summary>
      <button type="button" disabled={pending} onClick={() => void load()}>
        Проверить записи
      </button>
      {pending && <p role="status">Обрабатываю записи…</p>}
      {review &&
        !review.duplicates.length &&
        !review.expired.length &&
        !review.conflicts.length && (
          <p>
            В проверенных записях дубликатов, истёкших сроков и противоречий
            нет.
          </p>
        )}
      {review?.duplicates.map((item) => (
        <div className="button-row" key={item.id}>
          <p>Дубликат · {item.content}</p>
          <button
            type="button"
            disabled={pending}
            onClick={() =>
              setChoice({
                entry: item,
                action: "archive_duplicate",
                other: { id: item.keep_id, revision: item.keep_revision },
              })
            }
          >
            В архив
          </button>
        </div>
      ))}
      {review?.expired.map((item) => (
        <div className="button-row" key={item.id}>
          <p>Срок истёк · {item.content}</p>
          <button
            type="button"
            disabled={pending}
            onClick={() =>
              setChoice({ entry: item, action: "archive_expired" })
            }
          >
            В архив
          </button>
        </div>
      ))}
      {review?.conflicts.map((conflict) => (
        <div key={`${conflict.field}:${conflict.platform}`}>
          <strong>
            {sectionTitles[conflict.field]} · {platformName(conflict.platform)}
          </strong>
          {conflict.items.map((item) => {
            const other = conflict.items.find(
              (candidate) => candidate.value !== item.value,
            );
            return (
              <div className="button-row" key={item.id}>
                <p>{item.value || item.content}</p>
                <button
                  type="button"
                  disabled={pending || !other}
                  onClick={() =>
                    setChoice({ entry: item, action: "mark_disputed", other })
                  }
                >
                  Пометить спорной
                </button>
              </div>
            );
          })}
        </div>
      ))}
      {choice && (
        <div>
          <p>
            {choice.action === "mark_disputed"
              ? "Пометить спорной"
              : "Переместить в архив"}{" "}
            · {choice.entry.content}
          </p>
          <div className="button-row">
            <button
              type="button"
              disabled={pending}
              onClick={() => void apply()}
            >
              Подтвердить
            </button>
            <button
              type="button"
              disabled={pending}
              onClick={() => setChoice(undefined)}
            >
              Отмена
            </button>
          </div>
        </div>
      )}
      {review?.limited && (
        <p>
          Показаны результаты по первым 500 актуальным записям этого
          пространства.
        </p>
      )}
      {notice && <p role="status">{notice}</p>}
    </details>
  );
}
