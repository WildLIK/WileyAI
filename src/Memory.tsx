import { useEffect, useId, useState } from "react";
import {
  request,
  scopedRequest,
  type Memory,
  type MemoryCandidate,
} from "./api";
import { MemoryTransfer } from "./MemoryTransfer";
import { MemoryAutomationPolicy, MemoryConsolidation, MemoryProjectSummary } from "./MemoryAutomation";

const categories: Record<Memory["category"], string> = {
  fact: "Факт",
  preference: "Предпочтение",
  profile: "Занятие / проект",
  project: "Проект",
  event: "Событие",
  person_relation: "Люди и связи",
};
const states: Record<NonNullable<Memory["status"]>, string> = {
  active: "Актуально",
  archived: "Архив",
  disputed: "На уточнении",
  expired: "Срок истёк",
};
const memoryOrigins: Record<NonNullable<Memory["source_kind"]> | "automatic", string> = {
  legacy: "Ранее сохранено",
  manual: "Добавлено вручную",
  explicit: "Подтверждённая команда",
  candidate: "Принято из предложений",
  imported: "Из пакета памяти",
  automatic: "Сохранено автоматически",
};
const dateLabel = (value: string) =>
  new Date(value).toLocaleDateString("ru-RU");
const isCurrent = (item: Memory) => !item.status || item.status === "active";

type MemoryRevision = Pick<
  Memory,
  "content" | "category" | "revision" | "updated" | "status" | "expires_at"
>;
const shareable = ["fact", "preference", "profile"] as const;
type SharedCategory = (typeof shareable)[number];
type Sharing = {
  available: boolean;
  endpoint: string;
  model: string;
  categories: SharedCategory[];
};
type Shared = {
  conversationId: string;
  memories: Memory[];
  candidates: MemoryCandidate[];
  onChanged: () => Promise<void>;
  onError: (error: unknown) => void;
};

function Suggestion({
  conversationId,
  item,
  memories,
  onChanged,
  onError,
}: Omit<Shared, "candidates"> & { item: MemoryCandidate }) {
  const request = scopedRequest(conversationId);
  const [text, setText] = useState(item.content);
  const [category, setCategory] = useState(item.category);
  const [replace, setReplace] = useState("");
  const [pending, setPending] = useState(false);
  async function decide(accept: boolean) {
    setPending(true);
    try {
      await request(
        "/memory-candidates/" + item.id + (accept ? "/accept" : ""),
        accept ? "POST" : "DELETE",
        accept ? { text, category, replace_id: replace || null } : undefined,
      );
      await onChanged();
    } catch (error) {
      onError(error);
    } finally {
      setPending(false);
    }
  }
  return (
    <article className="memory-suggestion">
      <label>
        Предложение памяти
        <textarea
          aria-label="Текст предложения памяти"
          maxLength={1200}
          value={text}
          onChange={(event) => setText(event.target.value)}
        />
      </label>
      <div className="two-columns">
        <label>
          Категория
          <select
            aria-label="Категория предложения"
            value={category}
            onChange={(event) =>
              setCategory(event.target.value as Memory["category"])
            }
          >
            {Object.entries(categories).map(([id, name]) => (
              <option key={id} value={id}>
                {name}
              </option>
            ))}
          </select>
        </label>
        {memories.length > 0 && (
          <label>
            Как сохранить
            <select
              aria-label="Заменить запись памяти"
              value={replace}
              onChange={(event) => setReplace(event.target.value)}
            >
              <option value="">Отдельной записью</option>
              {memories.filter(isCurrent).map((memory) => (
                <option key={memory.id} value={memory.id}>
                  Заменить: {memory.content.slice(0, 110)}
                </option>
              ))}
            </select>
          </label>
        )}
      </div>
      <details>
        <summary>Исходная реплика</summary>
        <blockquote>{item.source_text}</blockquote>
      </details>
      <div className="button-row">
        <button
          className="outline"
          disabled={pending || !text.trim()}
          onClick={() => void decide(true)}
        >
          {replace ? "Принять и заменить" : "Принять в память"}
        </button>
        <button
          className="subtle"
          disabled={pending}
          onClick={() => void decide(false)}
        >
          Отклонить
        </button>
      </div>
    </article>
  );
}

export function MemorySuggestions({
  compact = false,
  onOpen,
  ...props
}: Shared & { compact?: boolean; onOpen?: () => void }) {
  if (!props.candidates.length) return null;
  return (
    <div className={"card memory-suggestions " + (compact ? "compact" : "")}>
      <div className="memory-suggestions-heading">
        <h2>Предложения памяти · {props.candidates.length}</h2>
        {compact && (
          <button className="subtle" onClick={onOpen}>
            Вся память
          </button>
        )}
      </div>
      <p className="help">
        Эти предложения ещё не приняты и не передаются как постоянная память.
        Проверьте текст и источник перед принятием.
      </p>
      {props.candidates.slice(0, compact ? 2 : 50).map((item) => (
        <Suggestion
          key={item.id}
          item={item}
          conversationId={props.conversationId}
          memories={props.memories}
          onChanged={props.onChanged}
          onError={props.onError}
        />
      ))}
    </div>
  );
}

function MemorySharing({ onError }: { onError: Shared["onError"] }) {
  const [open, setOpen] = useState(false);
  const [sharing, setSharing] = useState<Sharing>();
  const [selected, setSelected] = useState<SharedCategory[]>([]);
  const [pending, setPending] = useState(false);
  const [notice, setNotice] = useState("");
  useEffect(() => {
    setSharing(undefined);
    setNotice("");
    if (!open) return;
    const controller = new AbortController();
    request<Sharing>("/memory-sharing", "GET", undefined, controller.signal)
      .then((value) => {
        if (controller.signal.aborted) return;
        setSharing(value);
        setSelected(value.categories);
      })
      .catch((error) => {
        if (controller.signal.aborted) return;
        setNotice("Не удалось проверить доступ.");
        onError(error);
      });
    return () => controller.abort();
  }, [open, onError]);

  async function save(values: SharedCategory[]) {
    if (!sharing?.available) return;
    setPending(true);
    setNotice("");
    try {
      const current = await request<Sharing>("/memory-sharing", "PUT", {
        endpoint: sharing.endpoint,
        model: sharing.model,
        categories: values,
      });
      setSharing(current);
      setSelected(current.categories);
      setNotice(
        values.length
          ? "Доступ к выбранным категориям сохранён."
          : "Доступ этого подключения отозван.",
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
      <summary>Передача памяти провайдерам</summary>
      {open && !sharing && !notice && <p role="status">Проверяю доступ…</p>}
      {sharing && !sharing.available && (
        <p>Для этого маршрута передача воспоминаний недоступна.</p>
      )}
      {sharing?.available && (
        <>
          <p>
            Разрешение относится к указанному адресу и модели. Провайдер может
            получить подходящие воспоминания из отмеченных категорий.
          </p>
          <p>
            <code>{sharing.endpoint}</code> · {sharing.model}
          </p>
          <fieldset className="memory-sharing-categories" disabled={pending}>
            <legend>Разрешённые категории</legend>
            {shareable.map((id) => (
              <label key={id}>
                <input
                  type="checkbox"
                  checked={selected.includes(id)}
                  onChange={(event) => {
                    const checked = event.currentTarget.checked;
                    setSelected((value) =>
                      checked
                        ? [...value, id]
                        : value.filter((category) => category !== id),
                    );
                  }}
                />
                {categories[id]}
              </label>
            ))}
          </fieldset>
          <div className="button-row">
            <button
              className="outline"
              disabled={pending || !selected.length}
              onClick={() => void save(selected)}
            >
              Разрешить передачу выбранных категорий
            </button>
            <button
              className="subtle"
              disabled={pending || !sharing.categories.length}
              onClick={() => void save([])}
            >
              Отозвать доступ
            </button>
          </div>
        </>
      )}
      {notice && <p role="status">{notice}</p>}
    </details>
  );
}

function MemoryRecord({
  conversationId,
  item,
  onChanged,
  onError,
}: {
  conversationId: string;
  item: Memory;
  onChanged: Shared["onChanged"];
  onError: Shared["onError"];
}) {
  const request = scopedRequest(conversationId);
  const [editing, setEditing] = useState(false);
  const [editingRevision, setEditingRevision] = useState(item.revision);
  const [text, setText] = useState(item.content);
  const [category, setCategory] = useState(item.category);
  const [pending, setPending] = useState(false);
  const [expires, setExpires] = useState(item.expires_at?.slice(0, 10) || "");
  const [entity, setEntity] = useState(item.entity || "");
  const [deleteRevision, setDeleteRevision] = useState<number>();
  const [historyOpen, setHistoryOpen] = useState(false);
  const [revisions, setRevisions] = useState<MemoryRevision[] | null>(null);
  const [historyFailed, setHistoryFailed] = useState(false);
  const historyId = useId();
  async function save(
    changes: {
      pinned?: boolean;
      status?: Memory["status"];
      expires_at?: string | null;
      entity?: string | null;
    } = {},
  ) {
    setPending(true);
    try {
      await request("/memories/" + item.id, "PUT", {
        text: editing ? text : item.content,
        category: editing ? category : item.category,
        pinned: Boolean(item.pinned),
        expected_revision: editing ? editingRevision : item.revision,
        ...changes,
      });
      setEditing(false);
      setDeleteRevision(undefined);
      await onChanged();
    } catch (error) {
      onError(error);
    } finally {
      setPending(false);
    }
  }
  useEffect(() => {
    setRevisions(null);
    setHistoryFailed(false);
    if (!historyOpen) return;
    const controller = new AbortController();
    scopedRequest(conversationId)<MemoryRevision[]>(
      "/memories/" + item.id + "/revisions",
      "GET",
      undefined,
      controller.signal,
    )
      .then((items) => {
        if (!controller.signal.aborted) setRevisions(items);
      })
      .catch((error) => {
        if (!controller.signal.aborted) {
          setHistoryFailed(true);
          onError(error);
        }
      });
    return () => controller.abort();
  }, [conversationId, item.id, item.revision, historyOpen, onError]);
  async function remove() {
    if (item.revision !== deleteRevision) {
      setDeleteRevision(undefined);
      return;
    }
    setPending(true);
    try {
      await request(
        "/memories/" + item.id + "?expected_revision=" + item.revision,
        "DELETE",
      );
      await onChanged();
    } catch (error) {
      onError(error);
    } finally {
      setPending(false);
    }
  }
  useEffect(() => {
    if (!editing) {
      setText(item.content);
      setCategory(item.category);
      setExpires(item.expires_at?.slice(0, 10) || "");
      setEntity(item.entity || "");
    }
  }, [item.content, item.category, item.expires_at, item.entity, editing]);
  return (
    <article className="card memory-entry">
      {editing ? (
        <>
          <label>
            Текст записи
            <textarea
              aria-label="Текст записи памяти"
              maxLength={1200}
              value={text}
              onChange={(event) => setText(event.target.value)}
            />
          </label>
          <label>
            Категория
            <select
              aria-label="Категория записи"
              value={category}
              onChange={(event) =>
                setCategory(event.target.value as Memory["category"])
              }
            >
              {Object.entries(categories).map(([id, label]) => (
                <option key={id} value={id}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <div className="two-columns">
            <label>
              Сущность
              <input
                value={entity}
                maxLength={120}
                onChange={(event) => setEntity(event.target.value)}
              />
            </label>
            <label>
              Актуально до (UTC)
              <input
                type="date"
                value={expires}
                onChange={(event) => setExpires(event.target.value)}
              />
            </label>
          </div>
          <div className="button-row">
            <button
              className="outline"
              disabled={pending || !text.trim()}
              onClick={() =>
                void save({
                  entity: entity.trim() || null,
                  expires_at: expires ? expires + "T23:59:59Z" : null,
                })
              }
            >
              Сохранить запись
            </button>
            <button className="subtle" onClick={() => setEditing(false)}>
              Отмена
            </button>
          </div>
        </>
      ) : (
        <>
          <p className="memory-content">{item.content}</p>
          <small>
            {categories[item.category]} · {states[item.status || "active"]}
            {item.entity && " · " + item.entity}
            {item.pinned ? " · Закреплено" : ""}
            {item.source_kind ? " · " + memoryOrigins[item.source_kind] : ""}
            {" · " + dateLabel(item.updated || item.created)}
            {item.expires_at &&
              " · До " + item.expires_at.slice(0, 10) + " UTC"}
          </small>
          <div className="button-row">
            <button
              className="subtle"
              disabled={pending}
              onClick={() => {
                setEditingRevision(item.revision);
                setEditing(true);
              }}
            >
              Изменить
            </button>
            <button
              className="subtle"
              disabled={pending}
              onClick={() => void save({ pinned: !item.pinned })}
            >
              {item.pinned ? "Открепить" : "Закрепить"}
            </button>
            {item.status !== "disputed" && (
              <button
                className="subtle"
                disabled={pending}
                onClick={() =>
                  void (isCurrent(item)
                    ? save({ status: "archived" })
                    : save({
                        status: "active",
                        expires_at:
                          item.status === "expired" ? null : item.expires_at,
                      }))
                }
              >
                {isCurrent(item) ? "В архив" : "Вернуть в активные"}
              </button>
            )}
            {item.status === "disputed" && (
              <button
                className="subtle"
                disabled={pending}
                onClick={() => void save({ status: "active" })}
              >
                Подтвердить эту запись
              </button>
            )}
            <button
              className="subtle danger"
              disabled={pending}
              aria-label={"Удалить запись " + item.content}
              aria-expanded={deleteRevision === item.revision}
              onClick={() => setDeleteRevision(item.revision)}
            >
              Удалить
            </button>
          </div>
          {deleteRevision === item.revision && (
            <div
              className="button-row"
              role="group"
              aria-label="Подтверждение удаления"
            >
              <button
                className="subtle danger"
                disabled={pending}
                onClick={() => void remove()}
              >
                Удалить запись и её редакции
              </button>
              <button
                className="subtle"
                disabled={pending}
                onClick={() => setDeleteRevision(undefined)}
              >
                Отмена
              </button>
            </div>
          )}
        </>
      )}
      {item.revision > 1 && (
        <details onToggle={(event) => setHistoryOpen(event.currentTarget.open)}>
          <summary aria-controls={historyId}>История изменений</summary>
          <div id={historyId}>
            {historyOpen && revisions === null && (
              <span role="status">
                {historyFailed ? "Не удалось загрузить историю." : "Загрузка…"}
              </span>
            )}
            {revisions?.length === 0 && (
              <span>Предыдущие редакции недоступны.</span>
            )}
            {!!revisions?.length && (
              <ol className="memory-revisions">
                {revisions.map((revision) => (
                  <li key={revision.revision}>
                    <small>
                      Редакция {revision.revision}
                      {revision.updated && " · " + dateLabel(revision.updated)}
                    </small>
                    <blockquote>{revision.content}</blockquote>
                  </li>
                ))}
              </ol>
            )}
          </div>
        </details>
      )}
      {item.source_text && (
        <details>
          <summary>Источник записи</summary>
          <blockquote>{item.source_text}</blockquote>
        </details>
      )}
    </article>
  );
}

export function MemoryPanel(
  props: Shared & { suggestionsEnabled: boolean; scopeName: string },
) {
  const request = scopedRequest(props.conversationId);
  const [draft, setDraft] = useState("");
  const [query, setQuery] = useState("");
  const [view, setView] = useState<NonNullable<Memory["status"]> | "pinned">(
    "active",
  );
  const [category, setCategory] = useState<Memory["category"] | "">("");
  const [entity, setEntity] = useState("");
  const [result, setResult] = useState<{
    key: string;
    items: Memory[];
    notice?: string;
    failed?: boolean;
  }>();
  const [pending, setPending] = useState(false);
  const queryText = query.trim();
  const entityText = entity.trim();
  const useLoaded =
    !queryText &&
    !entityText &&
    !category &&
    (view === "active" || view === "pinned");
  const key = JSON.stringify([
    props.conversationId,
    queryText,
    entityText,
    category,
    view,
  ]);
  const [page, setPage] = useState({ key, limit: 48 });
  const limit = page.key === key ? page.limit : 48;
  useEffect(() => {
    if (useLoaded) return;
    const controller = new AbortController();
    const fetch = scopedRequest(props.conversationId);
    const timer = setTimeout(
      () => {
        const recent = view === "active" && !entityText && !category;
        const params = new URLSearchParams({
          q: queryText,
          status: view === "pinned" ? "active" : view,
        });
        if (entityText) params.set("entity", entityText);
        if (category) params.set("category", category);
        const loading = recent
          ? fetch<{ items: Memory[]; mode: string; notice: string }>(
              "/memory-search?q=" + encodeURIComponent(queryText),
              "GET",
              undefined,
              controller.signal,
            ).then((value) => ({
              items: value.items,
              notice:
                value.notice ||
                (value.mode === "semantic"
                  ? "Результаты поиска по смыслу"
                  : "Результаты поиска по словам"),
            }))
          : fetch<Memory[]>(
              "/memories?" + params,
              "GET",
              undefined,
              controller.signal,
            ).then((items) => ({ items }));
        loading
          .then((value) => {
            if (!controller.signal.aborted) setResult({ ...value, key });
          })
          .catch((error) => {
            if (!controller.signal.aborted) {
              setResult({ key, items: [], failed: true });
              props.onError(error);
            }
          });
      },
      queryText || entityText ? 200 : 0,
    );
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [
    props.conversationId,
    props.memories,
    props.onError,
    queryText,
    entityText,
    category,
    view,
    key,
    useLoaded,
  ]);
  const currentResult = result?.key === key ? result : undefined;
  const matches = (
    useLoaded ? props.memories.filter(isCurrent) : currentResult?.items
  )?.filter((item) => view !== "pinned" || Boolean(item.pinned));
  async function add() {
    setPending(true);
    try {
      await request("/memories", "POST", { text: draft });
      setDraft("");
      setView("active");
      setQuery("");
      setCategory("");
      setEntity("");
      await props.onChanged();
    } catch (error) {
      props.onError(error);
    } finally {
      setPending(false);
    }
  }
  return (
    <section className="page scroll-page">
      <div className="page-heading">
        <div>
          <h1>Память</h1>
          <strong className="scope-label">{props.scopeName}</strong>
          <p className="help">
            {props.suggestionsEnabled
              ? "Предложения из новых реплик включены."
              : "Предложения из разговоров выключены."}{" "}
            Доступ внешних провайдеров регулируется отдельно. Переписка хранится
            отдельно от воспоминаний.
          </p>
        </div>
      </div>
      <MemorySuggestions {...props} />
      <div className="memory-tools">
        <MemoryAutomationPolicy onError={props.onError} />
        <MemoryProjectSummary key={"summary:" + props.conversationId} conversationId={props.conversationId} onError={props.onError} />
        <MemoryConsolidation key={"review:" + props.conversationId} conversationId={props.conversationId} onError={props.onError} onChanged={props.onChanged} />
        <MemorySharing onError={props.onError} />
        <MemoryTransfer
          conversationId={props.conversationId}
          onChanged={props.onChanged}
          onError={props.onError}
        />
      </div>
      <form
        className="card memory-form"
        onSubmit={(event) => {
          event.preventDefault();
          void add();
        }}
      >
        <textarea
          aria-label="Новая запись памяти"
          placeholder="Например: я предпочитаю краткие ответы"
          maxLength={1200}
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
        />
        <button className="primary" disabled={pending || !draft.trim()}>
          Запомнить
        </button>
      </form>
      <div className="memory-filters">
        <label>
          Поиск по памяти
          <input
            type="search"
            value={query}
            maxLength={1000}
            onChange={(event) => setQuery(event.target.value)}
          />
        </label>
        <label>
          Раздел памяти
          <select
            value={view}
            onChange={(event) => setView(event.target.value as typeof view)}
          >
            <option value="active">Актуальные</option>
            <option value="pinned">Закреплённые</option>
            <option value="archived">Архив</option>
            <option value="disputed">На уточнении</option>
            <option value="expired">Просроченные</option>
          </select>
        </label>
        <label>
          Фильтр категории
          <select
            value={category}
            onChange={(event) =>
              setCategory(event.target.value as typeof category)
            }
          >
            <option value="">Все категории</option>
            {Object.entries(categories).map(([id, name]) => (
              <option key={id} value={id}>
                {name}
              </option>
            ))}
          </select>
        </label>
        <label>
          Поиск по сущности
          <input
            type="search"
            value={entity}
            maxLength={120}
            onChange={(event) => setEntity(event.target.value)}
          />
        </label>
      </div>
      {!useLoaded && currentResult?.notice && (
        <p className="help" role="status">
          {currentResult.notice}
        </p>
      )}
      {matches === undefined && (
        <p className="help" role="status">
          Загрузка записей…
        </p>
      )}
      <div className="memory-list">
        {matches?.slice(0, limit).map((item) => (
          <MemoryRecord
            key={item.id}
            item={item}
            conversationId={props.conversationId}
            onChanged={props.onChanged}
            onError={props.onError}
          />
        ))}
      </div>
      {matches && matches.length > limit && (
        <button
          className="subtle"
          onClick={() => setPage({ key, limit: limit + 48 })}
        >
          Показать ещё записи
        </button>
      )}
      {matches?.length === 0 && (
        <div className="empty-state">
          {currentResult?.failed
            ? "Не удалось загрузить записи."
            : queryText || entityText || category
              ? "По этому запросу записей нет."
              : view === "active"
                ? "Добавьте факт вручную или примите предложение из разговора."
                : "В этом разделе пока нет записей."}
        </div>
      )}
    </section>
  );
}
