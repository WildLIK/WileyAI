import { useEffect, useRef, useState } from "react";
import { request } from "./api";

const labels = {
  task: "Сроки задач", digest: "Сводки по расписанию", feed: "Новые материалы",
  peer: "Восстановление связи", screen: "Ошибки при чтении окна",
} as const;
type Category = keyof typeof labels;
type Policy = {
  revision: number; mode: "off" | "minimal" | "moderate" | "extended";
  categories: Category[]; interests: string[]; excluded: string[]; memory_ids: string[];
  source_ids: string[]; peers: string[]; clock: string | null; timezone: string;
  format: "deterministic" | "local"; interval_minutes: number; daily_limit: number;
  snooze_until: number; delivery: "inbox" | "text" | "voice";
};
type Proposal = {
  id: string; category: Category; reason: string; source: string; title: string; detail: string;
  next: string; expiry: number; url: string; article_id: string;
};
type Status = {
  policy: Policy; events: Proposal[]; quiet: boolean; screen_seconds: number;
  sources: { id: string; url: string; category: string }[];
  devices: { id: string; name: string }[];
  memory_candidates: { id: string; entity: string | null; content: string; source_kind: string }[];
};
type Delivery = Proposal & { delivery: Policy["delivery"] };

export type InitiativeDraft = { category: "digest" | "feed"; clock?: string | null; timezone?: string | null; topic?: string | null };

export function InitiativePanel({ idle, proposed }: { idle: boolean; proposed?: InitiativeDraft | null }) {
  const [open, setOpen] = useState(false);
  const appliedProposal = useRef<InitiativeDraft | null>(null);
  useEffect(() => { if (proposed) setOpen(true); }, [proposed]);
  const [data, setData] = useState<Status>();
  const [draft, setDraft] = useState<Policy>();
  const [interests, setInterests] = useState("");
  const [excluded, setExcluded] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [delivery, setDelivery] = useState<Delivery>();
  const [working, setWorking] = useState(false);
  const operation = useRef(0);
  const utterance = useRef<SpeechSynthesisUtterance | null>(null);
  const idleRef = useRef(idle);
  idleRef.current = idle;

  function apply(value: Status, replaceDraft: boolean) {
    setData(value);
    if (replaceDraft) {
      setDraft(value.policy);
      setInterests(value.policy.interests.join(", "));
      setExcluded(value.policy.excluded.join(", "));
      setDelivery(undefined);
    }
  }

  useEffect(() => {
    if (!idle || !open) {
      if (utterance.current) window.speechSynthesis?.cancel();
      utterance.current = null;
    }
  }, [idle, open]);
  useEffect(() => () => {
    if (utterance.current) window.speechSynthesis?.cancel();
  }, []);

  useEffect(() => {
    if (!open) return;
    const signal = new AbortController();
    async function refresh(initial: boolean) {
      const current = operation.current;
      try {
        const value = await request<Status>("/initiative", "GET", undefined, signal.signal);
        if (signal.signal.aborted || current !== operation.current) return;
        apply(value, initial);
        if (initial && proposed && appliedProposal.current !== proposed) {
          appliedProposal.current = proposed;
          const policy = value.policy;
          setDraft({ ...policy, mode: policy.mode === "off" || policy.mode === "minimal" ? "moderate" : policy.mode,
            categories: [...new Set([...policy.categories, proposed.category])],
            clock: proposed.category === "digest" ? proposed.clock ?? null : policy.clock,
            timezone: proposed.timezone || policy.timezone });
          if (proposed.topic && !policy.interests.includes(proposed.topic))
            setInterests([...policy.interests, proposed.topic].join(", "));
          setMessage("Проверьте параметры из чата и сохраните своё решение.");
        }
        if (idleRef.current && value.policy.mode !== "off" && value.policy.delivery !== "inbox") {
          const suggestion = await request<Delivery | null>("/initiative/presentation", "POST", undefined, signal.signal);
          if (!signal.signal.aborted && current === operation.current && idleRef.current && suggestion)
            setDelivery(suggestion);
        }
      } catch (reason) {
        if (!signal.signal.aborted && current === operation.current)
          setError(reason instanceof Error ? reason.message : String(reason));
      }
    }
    void refresh(true);
    const timer = setInterval(() => void refresh(false), 60_000);
    return () => { clearInterval(timer); signal.abort(); };
  }, [open, proposed]);

  async function change(path: string, method: string, body?: unknown, replaceDraft = false) {
    if (working) return;
    const ticket = ++operation.current;
    setWorking(true);
    setError("");
    setMessage("");
    try {
      const value = await request<Status | { next: string }>(path, method, body);
      if (ticket !== operation.current) return;
      if ("policy" in value) apply(value, replaceDraft);
      else {
        apply(await request<Status>("/initiative"), false);
        if (value.next) setMessage(value.next);
        setDelivery(undefined);
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      if (ticket === operation.current) setWorking(false);
    }
  }

  function play(item: Delivery) {
    if (!idle || !window.speechSynthesis || window.speechSynthesis.speaking) return;
    const local = window.speechSynthesis.getVoices().find(voice => voice.localService && voice.lang.startsWith("ru"));
    if (!local) {
      setError("Локальная русская системная озвучка недоступна.");
      return;
    }
    const spoken = new SpeechSynthesisUtterance(item.title);
    spoken.voice = local;
    spoken.onend = spoken.onerror = () => { if (utterance.current === spoken) utterance.current = null; };
    utterance.current = spoken;
    window.speechSynthesis.speak(spoken);
  }

  function patch(changes: Partial<Policy>) {
    setDraft(value => value && ({ ...value, ...changes }));
  }
  function toggle(key: "source_ids" | "memory_ids" | "peers", value: string, enabled: boolean) {
    if (!draft) return;
    patch({ [key]: enabled ? [...draft[key], value] : draft[key].filter(id => id !== value) });
  }
  function save(changes: Partial<Policy> = {}) {
    if (!draft) return;
    const split = (value: string) => value.split(",").map(topic => topic.trim()).filter(Boolean);
    void change("/initiative", "PUT", { ...draft, interests: split(interests), excluded: split(excluded), ...changes }, true);
  }

  return <details className="card" open={open} onToggle={event => {
    setOpen(event.currentTarget.open);
    if (!event.currentTarget.open) setDelivery(undefined);
  }}>
    <summary>Инициатива</summary>
    {error && <p role="alert">{error}</p>}
    {message && <p role="status">{message}</p>}
    {delivery && idle && <div role="status">
      <p>{delivery.reason}. {delivery.title}</p>
      {delivery.delivery === "voice" && <button type="button" className="outline" onClick={() => play(delivery)}>Озвучить предложение</button>}
    </div>}
    {data && draft && <>
      {data.quiet && <p>Действуют тихие часы.</p>}
      <fieldset disabled={working}>
        <legend>Разрешения и расписание</legend>
        <label>Режим<select aria-label="Режим инициативы" value={draft.mode} onChange={event => patch({ mode: event.target.value as Policy["mode"] })}>
          <option value="off">Выключена</option><option value="minimal">Минимальная</option>
          <option value="moderate">Умеренная</option><option value="extended">Расширенная</option>
        </select></label>
        {(Object.keys(labels) as Category[]).map(category => <label key={category} className="checkbox">
          <input type="checkbox" checked={draft.categories.includes(category)}
            onChange={event => patch({ categories: event.target.checked ? [...draft.categories, category] :
              draft.categories.filter(value => value !== category) })} />{labels[category]}
        </label>)}
        <label>Явные интересы, через запятую<input value={interests} maxLength={1550} onChange={event => setInterests(event.target.value)} /></label>
        <label>Исключённые темы, через запятую<input value={excluded} maxLength={1550} onChange={event => setExcluded(event.target.value)} /></label>
        <details><summary>Предлагаемые темы из памяти</summary>
          {data.memory_candidates.map(row => <label key={row.id} className="checkbox">
            <input type="checkbox" checked={draft.memory_ids.includes(row.id)}
              onChange={event => toggle("memory_ids", row.id, event.target.checked)} />
            {row.entity || row.content}
          </label>)}
          {!data.memory_candidates.length && <p>В личной памяти нет доступных тем.</p>}
        </details>
        <details><summary>Разрешённые ленты</summary>
          {data.sources.map(source => <label key={source.id} className="checkbox"><input type="checkbox"
            checked={draft.source_ids.includes(source.id)} onChange={event => toggle("source_ids", source.id, event.target.checked)} />
            {source.category ? source.category + " · " : ""}{source.url}</label>)}
          {!data.sources.length && <p>Добавьте ленту RSS или Atom в карточке дайджеста.</p>}
        </details>
        {!!data.devices.length && <details><summary>Доступ на сопряжённых телефонах</summary>
          {data.devices.map(device => <label key={device.id} className="checkbox"><input type="checkbox"
            checked={draft.peers.includes(device.id)} onChange={event => toggle("peers", device.id, event.target.checked)} />
            {device.name}</label>)}
        </details>}
        <label>Время сводки<input type="time" value={draft.clock ?? ""}
          onChange={event => patch({ clock: event.target.value || null })} /></label>
        <label>Часовой пояс<input value={draft.timezone} maxLength={64}
          onChange={event => patch({ timezone: event.target.value })} /></label>
        <button type="button" className="subtle" onClick={() => patch({ timezone: Intl.DateTimeFormat().resolvedOptions().timeZone })}>Использовать пояс устройства</button>
        <label>Режим сводки<select value={draft.format} onChange={event => patch({ format: event.target.value as Policy["format"] })}>
          <option value="deterministic">По заголовкам</option><option value="local">С локальной моделью</option>
        </select></label>
        <label>Проверять новые записи, минут<input type="number" min={15} max={1440} value={draft.interval_minutes}
          onChange={event => patch({ interval_minutes: Number(event.target.value) })} /></label>
        <label>Предел показов за сутки<input type="number" min={1} max={10} value={draft.daily_limit}
          onChange={event => patch({ daily_limit: Number(event.target.value) })} /></label>
        <label>Уведомления в открытой карточке<select value={draft.delivery}
          onChange={event => patch({ delivery: event.target.value as Policy["delivery"] })}>
          <option value="inbox">Только список</option><option value="text">Текстовые</option><option value="voice">Текст и кнопка озвучки</option>
        </select></label>
        <div className="button-row">
          <button type="button" onClick={() => save()}>Сохранить инициативу</button>
          <button type="button" className="subtle" onClick={() => save({ snooze_until: Math.floor(Date.now() / 1000) + 3600 })}>Пауза на час</button>
          {data.policy.snooze_until > Date.now() / 1000 && <button type="button" className="subtle" onClick={() => save({ snooze_until: 0 })}>Возобновить</button>}
        </div>
      </fieldset>
      {data.policy.mode === "extended" && data.policy.categories.includes("screen") && <div className="button-row">
        <button type="button" className="outline" onClick={() => void change("/initiative/screen", "POST")}>Наблюдать выбранное при следующем чтении UIA окно</button>
        <button type="button" className="subtle" onClick={() => void change("/initiative/screen", "DELETE")}>Прекратить реакцию на экран</button>
        {!!data.screen_seconds && <span>Разрешение действует до двух минут.</span>}
      </div>}
      <button type="button" className="subtle" onClick={() => void change("/initiative", "GET", undefined, true)}>Обновить список</button>
      {data.events.map(item => <article key={item.id}>
        <strong>{item.title}</strong>
        <p>{item.reason}. {item.next}</p>
        <small>{item.url || item.source} · До {new Date(item.expiry * 1000).toLocaleString()}</small>
        {item.detail && <p style={{ whiteSpace: "pre-line" }}>{item.detail}</p>}
        {!!item.article_id && <button className="source-link" type="button" onClick={() => {
          if (!window.confirm("Открыть первоисточник в браузере?")) return;
          void request<{ text: string }>("/digest/items/" + item.article_id + "/open", "POST")
            .then(result => setMessage(result.text))
            .catch(reason => setError(reason instanceof Error ? reason.message : String(reason)));
        }}>Открыть первоисточник</button>}
        <div className="button-row">
          {([["accepted", "Принять"], ["dismissed", "Отклонить"], ["snoozed", "Отложить"]] as const).map(([action, label]) =>
            <button type="button" key={action} disabled={working} className="subtle"
              onClick={() => void change("/initiative/events/" + item.id, "POST", { action })}>{label}</button>)}
        </div>
      </article>)}
      {!data.events.length && <p>Актуальных предложений нет.</p>}
    </>}
  </details>;
}
