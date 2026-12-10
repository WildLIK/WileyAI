from fastapi.testclient import TestClient
from core.api import create_app
from core.news_digest import parse
from core import webfetch
import pytest


RSS=b"""<rss><channel><item><title>Local fixture</title><link>https://example.org/stories/1</link>
<description>&lt;b&gt;Verified source excerpt&lt;/b&gt;</description>
<pubDate>Mon, 02 Dec 2024 12:00:00 GMT</pubDate></item></channel></rss>"""


def test_digest_explicit_refresh_dedup_quiet_offline_and_removal(tmp_path,monkeypatch):
    calls=[]
    async def read(url, mime, limit, dns):
        calls.append(url)
        if len(calls)>1: raise ValueError("fixture offline")
        return url,"application/rss+xml","",RSS
    monkeypatch.setattr(webfetch,"read",read)
    with TestClient(create_app(tmp_path,"fixture-digest-token-012345")) as client:
        client.headers["authorization"]="Bearer fixture-digest-token-012345"
        assert client.get("/digest").json()["sources"]==[]
        for url in ("http://127.0.0.1/feed","https://example.org/feed?token=hidden"):
            assert client.post("/digest/sources",json={"url":url}).is_error
        url="https://example.org/news.xml"
        payload={"url":url,"category":"Наука"}
        for _ in range(2):
            saved=client.post("/digest/sources",json=payload).json()
            assert len(saved["sources"])==1
        assert not calls
        first=client.post("/digest/refresh").json()
        assert first["items"][0]["summary"]=="Verified source excerpt"
        assert first["items"][0]["published"].startswith("2024-12-02")
        assert client.post("/digest/refresh?after_hour=0").json()==first and calls==[url]
        offline=client.post("/digest/refresh").json()
        assert offline["items"]==first["items"] and offline["sources"][0]["error"]
        assert client.delete("/digest/sources/"+saved["sources"][0]["id"]).json()=={"sources":[],"items":[]}


def test_atom_missing_date_and_xml_boundaries():
    feed=b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Entry</title><link href="/notes/1"/></entry></feed>'
    assert parse(feed,"https://example.org/feed")[0][2:4]==("https://example.org/notes/1",None)
    for data in (b"<!DOCTYPE rss><rss/>",b"not xml",b"a"*530000):
        with pytest.raises(ValueError): parse(data,"https://example.org/feed")
