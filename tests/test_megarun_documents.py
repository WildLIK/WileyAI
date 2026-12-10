import asyncio
from io import BytesIO
from zipfile import ZipFile, ZIP_DEFLATED

from fastapi.testclient import TestClient
import pytest

from core import documents, document_summary, memory_privacy, providers
from core.api import create_app
from core.config import Settings


def test_json_update_by_owner_keeps_sources_and_rejects_stale_preview(tmp_path):
    with TestClient(create_app(tmp_path,"fixture-docs-long-private-token")) as client:
        client.headers["authorization"]="Bearer fixture-docs-long-private-token"
        def file(text):
            return {"file":("catalog.json",text.encode(),"application/json")}
        added=client.post("/documents",files=file('{"part":"Рябина"}'))
        assert added.status_code==200
        url="/documents/"+added.json()["id"]+"/text"
        preview=client.get(url).json()
        assert "Рябина" in preview["text"]
        params={"expected":preview["digest"]}
        assert client.put(url,params=params,files=file('{"part":"Калина"}')).status_code==200
        assert client.put(url,params=params,files=file('{"part":"Старая ветка"}')).is_error
        assert client.get("/documents/library",params={"q":"Рябина"}).json()["total"]==0
        assert client.get("/documents/library",params={"q":"Калина"}).json()["total"]==1
        assert client.post("/documents",files=file("{broken")).is_error


def test_docx_expanded_limit_checked_before_package_loading():
    buf=BytesIO()
    with ZipFile(buf,"w",compression=ZIP_DEFLATED) as z:
        for i in range(65):
            z.writestr(f"media/{i}",b"0" * (1024*1024))
    with pytest.raises(ValueError,match="64 МиБ"):
        documents.extract("sample.docx",buf.getvalue())


def test_full_document_revalidates_route_before_network(tmp_path,monkeypatch):
    calls=[]
    async def no_trust(settings,root):
        calls.append(root)
        return False
    monkeypatch.setattr(memory_privacy,"verified_local",no_trust)
    monkeypatch.setattr(providers,"client",lambda *_: pytest.fail("untrusted request reached network"))
    async def exercise():
        doc={"id":"demo","name":"spec.txt","content":"СИНТЕТИЧЕСКАЯ_МЕТКА. "*60}
        with pytest.raises(ValueError):
            _=[x async for x in document_summary.respond(Settings(),[],[doc],"Перескажи",full=True,private_context_root=tmp_path)]
    asyncio.run(exercise())
    assert calls==[tmp_path]
