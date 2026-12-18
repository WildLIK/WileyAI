import { useEffect, useRef, useState } from "react";
import { request } from "./api";

type Feed = {id:string; url:string; category:string; checked:string|null; fetched:string|null; error:number};
type Story = {id:string; title:string; url:string; category:string; summary:string; published:string|null};
type Digest = {sources:Feed[];items:Story[]};
const scheduleKey = "wileyai-digest-on-open-hour";

export function NewsDigest() {
  const [data,setData] = useState<Digest>({sources:[],items:[]});
  const [url,setUrl] = useState("");
  const [category,setCategory] = useState("");
  const [filter,setFilter] = useState("");
  const [error,setError] = useState("");
  const [busy,setBusy] = useState(false);
  const [hour,setHour] = useState(() => {
    try {const saved=localStorage.getItem(scheduleKey); return saved && /^(?:[01]?\d|2[0-3])$/.test(saved) ? saved : "";}
    catch {return "";}
  });
  const [open,setOpen]=useState(false);
  const generation=useRef(0);
  useEffect(() => {
    if (!open) return;
    const ticket=++generation.current;
    const abort=new AbortController();
    setBusy(true);setError("");
    request<Digest>(hour === "" ? "/digest" : "/digest/refresh?after_hour="+hour,
      hour === "" ? "GET" : "POST",undefined,abort.signal)
      .then(result => {if(generation.current===ticket)setData(result);})
      .catch(e => {if(!abort.signal.aborted)setError(String(e.message || e));})
      .finally(() => {if(generation.current===ticket)setBusy(false);});
    return () => {generation.current++;abort.abort();};
  },[open,hour]);
  async function perform(path:string, method:string, body?:unknown) {
    const ticket=++generation.current;
    setBusy(true);setError("");
    try {
      const result=await request<Digest>(path,method,body);
      if(ticket===generation.current && !path.endsWith("/open")){setData(result); if(path==="/digest/sources")setUrl("");}
    } catch(e) {if(ticket===generation.current)setError(e instanceof Error?e.message:String(e));}
    finally {if(ticket===generation.current)setBusy(false);}
  }
  const visible=data.items.filter(row => !filter || row.category===filter);
  return <details className="card" onToggle={e=>setOpen(e.currentTarget.open)}>
    <summary>Личный дайджест RSS и Atom</summary>
    <label>Адрес публичной ленты<input type="url" value={url} onChange={e=>setUrl(e.target.value)}/></label>
    <label>Категория<input value={category} maxLength={60} onChange={e=>setCategory(e.target.value)}/></label>
    <button type="button" disabled={busy || !url.trim()} onClick={()=>void perform("/digest/sources","POST",{url,category})}>Добавить ленту</button>
    {data.sources.map(s => <div className="installed-row" key={s.id}>
      <span>{s.category && s.category+" · "}{s.url} {s.error ? " · обновление не удалось" : ""}
        {s.checked && <small> · Попытка {new Date(s.checked).toLocaleString()}</small>}
        {s.error && <small> · {s.fetched ? "Кэш с " + new Date(s.fetched).toLocaleString() : "Кэш отсутствует"}</small>}</span>
      <button type="button" disabled={busy} onClick={()=>void perform("/digest/sources/"+s.id,"DELETE")}>Убрать ленту</button>
    </div>)}
    <label>При открытии дайджеста
      <select value={hour} disabled={busy} onChange={e=>{
        const value=e.target.value;
        try {localStorage.setItem(scheduleKey,value);setHour(value);} catch {setError("Не удалось сохранить время");}
      }}><option value="">Обновлять вручную</option>
        {Array.from({length:24},(_,h)=><option key={h} value={String(h)}>Раз в день после {String(h).padStart(2,"0")}:00</option>)}
      </select>
    </label>
    <button type="button" disabled={busy || !data.sources.length} onClick={()=>void perform("/digest/refresh","POST")}>Обновить ленты</button>
    <label>Категория новостей<select value={filter} onChange={e=>setFilter(e.target.value)}>
      <option value="">Все</option>{[...new Set(data.sources.map(s=>s.category).filter(Boolean))].map(c=><option key={c}>{c}</option>)}
    </select></label>
    {error && <p role="alert">{error}</p>}
    {busy && <p role="status">Загружаю дайджест…</p>}
    {!busy && !visible.length && <p>Публикаций пока нет.</p>}
    {visible.slice(0,100).map(s=><details key={s.id}><summary>{s.title}</summary>
      <small>{s.published ? new Date(s.published).toLocaleString() : "Источник не указал дату"} · {s.category}</small>
      {s.summary && <p>{s.summary}</p>}
      <p>{s.url}</p><button className="source-link" type="button" disabled={busy} onClick={() => {
        if (window.confirm("Открыть первоисточник в браузере?")) void perform("/digest/items/" + s.id + "/open", "POST");
      }}>Открыть первоисточник</button>
    </details>)}
  </details>;
}
