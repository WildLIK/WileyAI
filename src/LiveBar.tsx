import { useState } from "react";
import { liveOrder, turnStatus, type LiveStatus } from "./liveBarState";

function label(status: LiveStatus) {
  const presentation = turnStatus(status);
  return [presentation.label, status.source,
    presentation.progress === undefined ? "" : `${presentation.progress}%`].filter(Boolean).join(" · ");
}

export function LiveBar({ states, onCancel }: { states: (LiveStatus | null)[]; onCancel: () => void }) {
  const [open, setOpen] = useState(false);
  const ordered = liveOrder(states);
  const [primary, secondary] = ordered;
  if (!primary) return <div className="live-bar" aria-hidden="true" />;
  return (
    <div className="live-bar">
      <button type="button" className="live-bar-summary" aria-expanded={open}
        onClick={() => setOpen(!open)}>
        <span aria-live="polite">{label(primary)}</span>
        {secondary && <small>{label(secondary)}</small>}
        <span className="live-bar-detail-label">Подробнее</span>
      </button>
      {open && <section className="live-bar-why" aria-label="Почему WileyAI ожидает">
        {ordered.map((status) => <div key={status.id || status.stage}>
          <strong>{label(status)}</strong>
          <p>{turnStatus(status).why}
            {status.retryAfter !== undefined && ` Сервер просит подождать ${status.retryAfter} с.`}
            {status.startedAt !== undefined && status.cancellable &&
              ` Прошло ${Math.max(0, Math.floor((performance.now() - status.startedAt) / 1000))} с.`}
          </p>
        </div>)}
        {ordered.some((status) => status.cancellable) &&
          <button type="button" onClick={onCancel}>Отменить запрос</button>}
      </section>}
    </div>
  );
}
