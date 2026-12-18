"""Local RSS/Atom reader for explicitly chosen public sources. No model or background service."""
import asyncio
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import hashlib
import re
import uuid
from urllib.parse import urljoin, urlsplit
from xml.etree import ElementTree as ET

from pydantic import BaseModel, ConfigDict, Field
from fastapi import Query

from . import webfetch
from .websearch import plain, public_url

ACCEPT = "application/rss+xml,application/atom+xml,application/xml,text/xml"


class Source(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str = Field(min_length=8,max_length=2048)
    category: str = Field(default="",max_length=60)


def published(raw):
    try:
        dt=datetime.fromisoformat(raw.replace("Z","+00:00"))
    except ValueError:
        try: dt=parsedate_to_datetime(raw)
        except (ValueError,TypeError,OverflowError): return None
    if not dt or dt.tzinfo is None:
        return None
    try: return dt.astimezone(timezone.utc).isoformat()
    except (ValueError,OverflowError): return None


def parse(feed,origin):
    if len(feed)>512*1024:
        raise ValueError("Лента превышает 512 КиБ")
    try:
        text=feed.decode("utf-8-sig")
        if "\x00" in text or re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b",text,re.I):
            raise ValueError("Объявления DTD и сущностей отключены")
        root=ET.fromstring(text)
    except (UnicodeError,ET.ParseError):
        raise ValueError("Нужна корректная RSS или Atom лента в UTF-8") from None
    kind=root.tag.split("}")[-1]
    if kind=="rss":
        entries=root.findall("./channel/item")
    elif kind=="feed":
        entries=root.findall("./{*}entry")
    else:
        raise ValueError("Источник не является RSS или Atom")
    result={}
    for entry in entries[:200]:
        def field(*keys):
            for key in keys:
                el=entry.find("./{*}"+key)
                if el is not None:
                    return "".join(el.itertext()).strip()
            return ""
        title=plain(field("title"),240)
        link=field("link")
        if kind=="feed":
            link=next((e.get("href","") for e in entry.findall("./{*}link")
                       if e.get("rel","alternate")=="alternate"),"")
        link=public_url(urljoin(origin,link)) if link else None
        if not title or not link:
            continue
        key=hashlib.sha256(link.encode()).hexdigest()
        result.setdefault(key,(key,title,link,published(field("published","pubDate","updated")),
                              plain(field("summary","description","content"),600)))
    return list(result.values())


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS news_source(id TEXT PRIMARY KEY,url TEXT UNIQUE NOT NULL,category TEXT NOT NULL,
               checked TEXT,error INTEGER NOT NULL DEFAULT 0)""")
    db.execute("""CREATE TABLE IF NOT EXISTS news_item(source TEXT,id TEXT,title TEXT,url TEXT,published TEXT,summary TEXT,
               PRIMARY KEY(source,id))""")
    db.execute("CREATE INDEX IF NOT EXISTS news_recent ON news_item(published DESC)")
    if "fetched" not in {row["name"] for row in db.execute("PRAGMA table_info(news_source)")}:
        db.execute("ALTER TABLE news_source ADD COLUMN fetched TEXT")
        db.execute("UPDATE news_source SET fetched=checked WHERE error=0")


def attach(app,store):
    guard=asyncio.Lock()
    with store.db() as db:
        init(db)

    def snapshot(source_ids=None):
        with store.db() as db:
            ids = tuple(source_ids or ())
            placeholders = ",".join("?" for _ in ids)
            where = f" WHERE s.id IN ({placeholders})" if source_ids is not None else ""
            sources=[dict(r) for r in db.execute("SELECT * FROM news_source s" + where + " ORDER BY category,url", ids)]
            articles=[dict(r) for r in db.execute("""SELECT i.*,s.category FROM news_item i JOIN news_source s ON i.source=s.id"""
                + where + " ORDER BY i.published IS NULL,i.published DESC,i.id,s.id LIMIT 400", ids)]
        seen=set()
        unique=[]
        for row in articles:
            if row["id"] not in seen:
                seen.add(row["id"])
                unique.append(row)
        return {"sources":sources,"items":unique}

    @app.get("/digest")
    def read_digest():
        return snapshot()

    @app.post("/digest/sources")
    def add_source(body: Source):
        url=public_url(body.url.strip())
        if not url or urlsplit(url).scheme!="https":
            raise ValueError("Нужен публичный HTTPS-адрес ленты")
        if urlsplit(url).query or urlsplit(url).fragment:
            raise ValueError("Для публичной ленты используйте адрес без параметров и фрагмента")
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            init(db)
            if not db.execute("SELECT 1 FROM news_source WHERE url=?",(url,)).fetchone() and db.execute("SELECT count(*) FROM news_source").fetchone()[0]>=24:
                raise ValueError("Можно добавить до 24 источников")
            db.execute("""INSERT INTO news_source(id,url,category) VALUES(?,?,?) ON CONFLICT(url) DO UPDATE SET category=excluded.category""",
                       (uuid.uuid4().hex,url,body.category.strip()))
        return snapshot()

    @app.delete("/digest/sources/{source_id}")
    def remove_source(source_id: str):
        with store.db() as db:
            init(db)
            db.execute("DELETE FROM news_item WHERE source=?",(source_id,))
            db.execute("DELETE FROM news_source WHERE id=?",(source_id,))
        return snapshot()

    async def refresh(*, after_hour=None, source_ids=None, automatic=False):
        if guard.locked():
            raise ValueError("Обновление уже выполняется")
        async with guard:
            sources=(await asyncio.to_thread(snapshot, source_ids))["sources"]
            transferred = 0
            dns_mode = store.settings().web_dns
            for source in sources:
                today=datetime.now().astimezone()
                if after_hour is not None and (today.hour<after_hour or (source["checked"] and
                        datetime.fromisoformat(source["checked"]).astimezone().date()==today.date())):
                    continue
                try:
                    origin,_,_,raw=await webfetch.read(source["url"],ACCEPT,512*1024,dns_mode)
                    transferred += len(raw)
                    items=await asyncio.to_thread(parse,raw,origin)
                    failed=False
                except ValueError:
                    items,failed=[],True
                with store.db() as db:
                    db.execute("BEGIN IMMEDIATE")
                    if not db.execute("SELECT 1 FROM news_source WHERE id=?",(source["id"],)).fetchone():
                        continue
                    db.executemany("INSERT OR REPLACE INTO news_item VALUES(?,?,?,?,?,?)",
                                   [(source["id"],*row) for row in items])
                    db.execute("""DELETE FROM news_item WHERE source=? AND id NOT IN
                        (SELECT id FROM news_item WHERE source=? ORDER BY published DESC,rowid DESC LIMIT 200)""",(source["id"],source["id"]))
                    stamp = datetime.now(timezone.utc).isoformat()
                    db.execute("UPDATE news_source SET checked=?,error=?,fetched=CASE WHEN ?=0 THEN ? ELSE fetched END WHERE id=?",
                               (stamp,int(failed),int(failed),stamp,source["id"]))
        result = await asyncio.to_thread(snapshot, source_ids)
        return result | {"bytes": transferred} if automatic else result

    @app.post("/digest/refresh")
    async def refresh_from_ui(after_hour: int | None = Query(default=None,ge=0,le=23)):
        return await refresh(after_hour=after_hour)

    return refresh
