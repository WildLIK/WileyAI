import { useEffect, useRef, useState } from "react";
import { request } from "./api";

type Status = {
  mode: "off" | "once" | "session" | "consumed";
  expires_in: number;
  excluded: string[];
  devices: { id: string; name: string; allowed: boolean }[];
};
type Snapshot = {
  source: "uia" | "ocr";
  app: string;
  title: string;
  text: string;
  selection: string;
  ttl: number;
  elements: { kind: string; name: string; enabled: boolean; state: string }[];
  words?: { text: string; x: number; y: number; width: number; height: number }[];
};

export function ScreenContextPanel({ onError, onClear, chatId }: { onError: (error: unknown) => void; onClear: () => void; chatId: string }) {
  const [status, setStatus] = useState<Status>();
  const [excluded, setExcluded] = useState("");
  const [snapshot, setSnapshot] = useState<Snapshot>();
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState("");
  const [activation, setActivation] = useState<{ ticket: string; app: string; title: string }>();
  const [language, setLanguage] = useState("ru");
  const [handoff, setHandoff] = useState("");
  const [destination, setDestination] = useState("");
  const pending = useRef<AbortController | null>(null);
  const noticeTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  function apply(value: Status) {
    setStatus(value);
    if (noticeTimer.current) clearTimeout(noticeTimer.current);
    if (value.expires_in) noticeTimer.current = setTimeout(() => {
      setStatus(undefined);
      setSnapshot(undefined);
      setActivation(undefined);
      setResult("");
    }, value.expires_in * 1000);
  }

  useEffect(() => () => {
    pending.current?.abort();
    if (noticeTimer.current) clearTimeout(noticeTimer.current);
  }, []);

  useEffect(() => {
    if (!snapshot) return;
    const timeout = setTimeout(() => {
      setSnapshot(undefined);
      setActivation(undefined);
      setResult("");
    }, snapshot.ttl * 1000);
    return () => clearTimeout(timeout);
  }, [snapshot]);

  useEffect(() => {
    if (!activation) return;
    const timeout = setTimeout(() => setActivation(undefined), 15_000);
    return () => clearTimeout(timeout);
  }, [activation]);

  async function update(mode: "off" | "once" | "session") {
    pending.current?.abort();
    onClear();
    setSnapshot(undefined);
    setResult("");
    setActivation(undefined);
    try {
      apply(await request<Status>("/screen/grant", "POST", {
        mode,
        excluded: excluded.split(/[,;]+/).map(name => name.trim()).filter(Boolean),
      }));
    } catch (error) {
      onError(error);
    }
  }

  async function capture(route = "read", body?: Blob) {
    if (pending.current) return;
    onClear();
    const controller = new AbortController();
    pending.current = controller;
    setBusy(true);
    setSnapshot(undefined);
    setActivation(undefined);
    setResult("");
    try {
      const value = await request<Snapshot>("/screen/" + route, "POST", body, controller.signal);
      if (controller.signal.aborted) return;
      setSnapshot(value);
      apply(await request<Status>("/screen/status", "GET", undefined, controller.signal));
    } catch (error) {
      if (!controller.signal.aborted) onError(error);
    } finally {
      if (pending.current === controller) pending.current = null;
      setBusy(false);
    }
  }

  async function action(kind: "preview" | "confirm" | "cancel") {
    try {
      if (kind === "preview") setActivation(await request("/screen/activation", "POST"));
      else {
        const offer = activation;
        setActivation(undefined);
        if (kind === "cancel") await request("/screen/activation", "DELETE");
        else if (offer) {
          const outcome = await request<{ verified: boolean }>("/screen/activation/confirm", "POST", { ticket: offer.ticket });
          setResult(outcome.verified ? "Выбранное окно стало активным." : "Windows не подтвердила активацию окна.");
        }
      }
    } catch (error) {
      onError(error);
    }
  }

  return <details className="card window-text-panel" onToggle={(event) => {
    if (event.currentTarget.open) void request<Status>("/screen/status").then(value => {
      setExcluded(value.excluded.join(", "));
      apply(value);
    }).catch(onError);
  }}>
    <summary>Контекст экрана Windows</summary>
    <p className="help">Откройте сеанс или разрешите одно чтение. Нажмите кнопку чтения и переключитесь в нужное окно за три секунды. В чате можно спросить «Что написано в этом окне?» или «Помоги разобраться с этой ошибкой».</p>
    <label>Исключить приложения (имена файлов через запятую)
      <input value={excluded} onChange={(event) => setExcluded(event.target.value)} placeholder="например, manager.exe" maxLength={1024} />
    </label>
    <div className="button-row">
      <button type="button" className="outline" disabled={busy} onClick={() => void update("once")}>Разрешить один раз</button>
      <button type="button" className="outline" disabled={busy} onClick={() => void update("session")}>Разрешить на три минуты</button>
      <button type="button" className="outline" onClick={() => void update("off")}>Отключить и очистить</button>
    </div>
    <p role="status">{busy ? "Чтение активно. Для UIA переключитесь в нужное окно." : status?.mode && status.mode !== "off" ? "Доступ включён на ограниченное время." : "Доступ выключен."}</p>
    {(status?.mode === "once" || status?.mode === "session") && <>
      <button type="button" className="outline" disabled={busy} onClick={() => void capture()}>Считать активное окно</button>
      <p className="help">Для OCR выберите окно или область в системном инструменте Win+Shift+S. Вставьте PNG в поле ниже или выберите снимок. Для распознавания нужен Tesseract с языковым пакетом в стандартном каталоге Windows.</p>
      <label>Вставить системный снимок PNG
        <input aria-label="Вставить снимок PNG" placeholder="Ctrl+V" value="" readOnly disabled={busy} onPaste={(event) => {
          const image = Array.from(event.clipboardData.files).find(file => file.type === "image/png");
          if (image) {
            event.preventDefault();
            void capture("ocr?language=" + language, image);
          }
        }} />
      </label>
      <label>Распознать текст с выбранного снимка (русский или английский)
        <select aria-label="Язык OCR" value={language} onChange={(event) => setLanguage(event.target.value)}>
          <option value="ru">Русский</option><option value="en">Английский</option>
        </select>
        <input aria-label="Снимок для OCR" type="file" accept="image/png" disabled={busy} onChange={(event) => {
          const file = event.target.files?.[0];
          event.target.value = "";
          if (!file) return;
          void capture("ocr?language=" + language, new Blob([file], { type: "image/png" }));
        }} />
      </label>
    </>}
    {snapshot && <section aria-label="Предпросмотр контекста экрана">
      <p>{snapshot.source === "uia" ? "UIA" : "Локальный OCR"} · {snapshot.app} · {snapshot.title}</p>
      <pre>{snapshot.text || "Доступного текста нет."}</pre>
      {snapshot.selection && <p>Выделение: {snapshot.selection}</p>}
      {snapshot.source === "uia" && <details>
        <summary>Элементы окна ({snapshot.elements.length})</summary>
        <ul>{snapshot.elements.map((item, index) => <li key={index}>{item.kind} {item.name} {item.state} {!item.enabled && "Недоступен"}</li>)}</ul>
      </details>}
      {!!snapshot.words?.length && <details>
        <summary>Координаты слов на снимке</summary>
        <ul>{snapshot.words.map((word, index) => <li key={index}>{word.text} ({word.x}, {word.y}, {word.width} × {word.height})</li>)}</ul>
      </details>}
      {snapshot.source === "uia" && !activation && <button type="button" className="outline" onClick={() => void action("preview")}>Предпросмотр активации</button>}
    </section>}
    {activation && <section aria-label="Подтверждение активации окна">
      <p>Активировать уже открытое окно {activation.app} · {activation.title}?</p>
      <button type="button" onClick={() => void action("confirm")}>Подтвердить активацию</button>
      <button type="button" className="subtle" onClick={() => void action("cancel")}>Отмена активации</button>
    </section>}
    {result && <p role="status">{result}</p>}
    {status?.mode === "session" && status.devices.map(device => <label key={device.id} className="checkbox">
      <input type="checkbox" checked={device.allowed} onChange={(event) => {
        void request<Status>("/screen/peer", "POST", { device: device.id, enabled: event.target.checked }).then(apply).catch(onError);
      }} />
      Разрешить устройству {device.name} видеть имя и заголовок активного окна в этом сеансе
    </label>)}
    {!!status?.devices.length && <fieldset>
      <legend>Продолжение личного чата на телефоне</legend>
      <label>Назначение
        <select value={destination} onChange={(event) => setDestination(event.target.value)}>
          <option value="">Выберите телефон</option>
          {status.devices.map((device) => <option key={device.id} value={device.id}>{device.name}</option>)}
        </select>
      </label>
      <label>Краткий контекст, который получит телефон
        <textarea value={handoff} onChange={(event) => setHandoff(event.target.value)} maxLength={500} />
      </label>
      <button type="button" className="outline" disabled={!destination || !handoff.trim() || !chatId} onClick={() => {
        void request("/screen/handoff", "POST", { device: destination, conversation_id: chatId, summary: handoff.trim() })
          .then(() => { setHandoff(""); setResult("Сводка доступна на выбранном телефоне в течение двух минут."); }).catch(onError);
      }}>Предложить сводку</button>
      <button type="button" className="subtle" disabled={!destination} onClick={() => {
        void request("/screen/handoff/" + destination, "DELETE")
          .then(() => setResult("Предложение сводки отозвано.")).catch(onError);
      }}>Отозвать сводку</button>
    </fieldset>}
  </details>;
}
