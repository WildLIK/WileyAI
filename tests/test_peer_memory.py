import asyncio
import json
import uuid

from fastapi import FastAPI, HTTPException
import httpx
import pytest

from core.backups import Backups
from core.mobile import MobileGateway
from core.peer_memory import Exchange, attach, configure, exchange
from core.storage import Store


PEER = "b" * 32


def send(store, state=None, changes=(), **extra):
    args = dict(version=1, category="fact", changes=list(changes))
    if state:
        args.update(epoch=state["epoch"], cursor=state["cursor"])
    args.update(extra)
    return exchange(store, PEER, Exchange(**args))


def test_two_local_databases_resume_conflict_delete_restored_archive(tmp_path):
    pc, phone = Store(tmp_path/"pc"), Store(tmp_path/"phone")
    configure(pc, PEER, ["fact"])
    local = phone.add_memory("Синтетический ориентир липа", "fact")
    initial = send(pc)
    create = dict(id=local["id"], text=local["content"], base="")
    published = send(pc, initial, [create])
    assert send(pc, initial, [create]) == published  # lost response
    head = published["heads"][local["id"]]
    backup = Backups(pc)
    old = backup.export()
    phone.edit_memory(local["id"], "Новая версия с телефона", "fact", False)
    pc.edit_memory(local["id"], "Другая версия с компьютера", "fact", False)
    concurrent = dict(id=local["id"], base=head, text=phone.memories()[0]["content"])
    conflict = send(pc, published, [concurrent])
    assert conflict["results"][local["id"]] == "conflict"
    assert conflict["events"][0]["text"] == "Другая версия с компьютера"
    # Explicit resolution: owner uses the remote revision as the parent of the desired local text.
    accepted = send(pc, conflict, [concurrent | {"base": conflict["events"][0]["head"]}])
    assert pc.memories()[0]["content"] == phone.memories()[0]["content"]
    deletion = dict(id=local["id"], base=accepted["heads"][local["id"]])
    phone.remove_memory(local["id"])
    deleted = send(pc, accepted, [deletion])
    assert deleted["events"][0]["state"] == "deleted"
    assert send(pc, accepted, [deletion]) == deleted
    assert send(pc, deleted, [create])["results"][local["id"]] == "conflict"
    assert pc.memories() == phone.memories() == []
    backup.restore(backup.preview(old)["ticket"])
    assert pc.memories() == []
    with pytest.raises(HTTPException) as revoked:
        send(pc, deleted)
    assert revoked.value.status_code == 403


def test_grants_pagination_withdrawal_and_atomic_invalid_batch(tmp_path):
    pc = Store(tmp_path)
    pc.add_memory("СЕКРЕТНАЯ_КАТЕГОРИЯ", "preference")
    for i in range(70):
        pc.add_memory(f"Демонстрационная запись {i}", "fact")
    with pytest.raises(HTTPException):
        send(pc)
    configure(pc, PEER, ["fact"])
    state = send(pc)
    remaining = send(pc, state)
    assert state["more"] and len(state["events"]) + len(remaining["events"]) == 70
    assert "СЕКРЕТНАЯ_КАТЕГОРИЯ" not in json.dumps([state,remaining],ensure_ascii=False)
    item = state["events"][0]
    pc.edit_memory(item["id"], "ЗАКРЫТЫЙ_ТЕКСТ", "preference", False)
    withdrawn = send(pc, remaining)
    assert withdrawn["events"] == [dict(id=item["id"], head=withdrawn["events"][0]["head"], state="withdrawn")]
    first, second = uuid.uuid4().hex, uuid.uuid4().hex
    with pytest.raises(HTTPException):
        send(pc, withdrawn, [dict(id=first, base="", text="Допустимая проба"),
                             dict(id=second, base="", text="   ")])
    assert not any(x["id"] == first for x in pc.memories())
    with pytest.raises(HTTPException):
        send(pc, withdrawn, version=2)
    configure(pc, PEER, [])
    configure(pc, PEER, ["fact"])
    with pytest.raises(HTTPException):
        send(pc, withdrawn)


def test_regranted_peer_receives_only_its_prior_deletions_after_restore(tmp_path):
    from core.peer_memory import unpair

    pc = Store(tmp_path)
    known = pc.add_memory("Синтетический ранее выданный факт", "fact")
    configure(pc, PEER, ["fact"])
    old_session = send(pc)
    assert [event["id"] for event in old_session["events"]] == [known["id"]]
    archive = Backups(pc)
    snapshot = archive.export()
    configure(pc, PEER, [])
    unknown = pc.add_memory("Синтетический факт периода отзыва", "fact")
    pc.remove_memory(known["id"])
    pc.remove_memory(unknown["id"])
    archive.restore(archive.preview(snapshot)["ticket"])
    with pytest.raises(HTTPException) as blocked:
        send(pc)
    assert blocked.value.status_code == 403
    configure(pc, PEER, ["fact", "preference"])
    with pytest.raises(HTTPException) as stale:
        send(pc, old_session)
    assert stale.value.status_code == 409

    first = send(pc)
    assert len(first["events"]) == 1
    deletion = first["events"][0]
    assert set(deletion) == {"head", "id", "state"}
    assert deletion["id"] == known["id"] and deletion["state"] == "deleted"
    assert send(pc) == first  # Lost response before the phone committed its new cursor.
    assert send(pc, first)["events"] == []
    assert send(pc, category="preference")["events"] == []
    create = {"id": known["id"], "base": "", "text": known["content"]}
    assert send(pc, first, [create])["results"][known["id"]] == "conflict"
    assert pc.memories() == []
    another_peer = "c" * 32
    configure(pc, another_peer, ["fact"])
    assert exchange(pc, another_peer, Exchange(version=1, category="fact"))["events"] == []
    unpair(pc, PEER)
    configure(pc, PEER, ["fact"])
    assert send(pc)["events"] == []


def test_legacy_delivery_marks_migrate_and_cannot_authorize_edits_in_a_new_epoch(tmp_path, monkeypatch):
    from core import peer_memory

    monkeypatch.setattr(peer_memory, "PAGE", 1)
    pc = Store(tmp_path)
    pc.add_memory("Синтетическая запись первой страницы", "fact")
    second = pc.add_memory("Синтетическая запись второй страницы", "fact")
    configure(pc, PEER, ["fact"])
    old_page = send(pc)
    old_last = send(pc, old_page)
    head = old_last["events"][0]["head"]
    with pc.db() as db:
        db.execute("ALTER TABLE peer_memory_seen RENAME TO issued")
        db.execute("CREATE TABLE peer_memory_seen(peer TEXT,category TEXT,id TEXT,PRIMARY KEY(peer,category,id))")
        db.execute("INSERT INTO peer_memory_seen SELECT peer,category,id FROM issued")
        db.execute("DROP TABLE issued")

    assert send(pc, old_last)["events"] == []
    with pc.db() as db:
        assert {row[0] for row in db.execute("SELECT epoch FROM peer_memory_seen")} == {old_page["epoch"]}
    configure(pc, PEER, [])
    configure(pc, PEER, ["fact"])
    first = send(pc)
    edit = {"id": second["id"], "base": head, "text": "Синтетическая правка"}
    result = send(pc, first, [edit])
    assert result["results"][second["id"]] == "conflict"
    assert result["events"][0]["text"] == second["content"]
    assert send(pc, result, [edit])["results"][second["id"]] == "applied"


def test_paired_transport_does_not_expose_consent_or_trust_supplied_identity(tmp_path):
    async def run():
        from hashlib import sha256
        store, gateway = Store(tmp_path), MobileGateway(tmp_path, "desktop-fixture")
        gateway.devices = [dict(id=PEER,name="Fixture",hash=sha256(b"paired-fixture").hexdigest())]
        app = FastAPI()
        attach(app,gateway,store)
        configure(store, PEER, ["fact"])
        transport = httpx.ASGITransport(app=gateway.app,client=("192.168.1.12",1))
        async with httpx.AsyncClient(transport=transport,base_url="https://fixture") as client:
            data = dict(version=1,category="fact")
            assert (await client.post("/memory/exchange",json=data,headers={"X-Wiley-Peer-Id":PEER})).status_code==401
            client.headers["authorization"]="Bearer paired-fixture"
            assert (await client.put(f"/api/mobile/devices/{PEER}/memory",json={"categories":["preference"]})).status_code==403
            assert (await client.post("/memory/exchange",json=data)).status_code==200
            assert (await client.post("/memory/exchange",json=data|{"category":"preference"})).status_code==403
            gateway._save_devices([])
            assert (await client.post("/memory/exchange",json=data)).status_code==401
    asyncio.run(run())


def test_real_tls_exchange_keeps_last_ack_after_server_restart(tmp_path,monkeypatch):
    import ssl
    import time
    from hashlib import sha256

    async def run():
        pc=Store(tmp_path/"pc")
        other=Store(tmp_path/"second")
        monkeypatch.setattr("core.mobile.MOBILE_PORT",0)
        gw=MobileGateway(pc.root,"fixture-secret",loopback_only=True)
        attach(FastAPI(),gw,pc)
        await gw.start(1)
        context=ssl.create_default_context(cafile=str(gw.directory/"server.crt"))
        context.check_hostname=False  # The paired app pins the certificate, independently of LAN hostname.
        fact=other.add_memory("Синтетическое локальное испытание двух баз","fact")
        try:
            async with httpx.AsyncClient(base_url=f"https://127.0.0.1:{gw.port}",verify=context,trust_env=False) as client:
                ping=await client.get("/ping")
                cert=ping.extensions["network_stream"].get_extra_info("ssl_object").getpeercert(binary_form=True)
                assert sha256(cert).hexdigest()==gw.fingerprint
                gw.pair_code="private-test-code-for-local-pairing"
                gw.pair_expires=time.monotonic()+60
                pair=(await client.post("/pair",json={"code":gw.pair_code})).json()
                client.headers["authorization"]="Bearer "+pair["token"]
                configure(pc,pair["device_id"],["fact"])
                request={"version":1,"category":"fact"}
                state=(await client.post("/memory/exchange",json=request)).raise_for_status().json()
                push=request|{"epoch":state["epoch"],"changes":[{"id":fact["id"],"base":"","text":fact["content"]}]}
                first=(await client.post("/memory/exchange",json=push)).raise_for_status().json()
                assert first["results"]=={fact["id"]:"applied"}
        finally:
            await gw.shutdown()
        restarted=MobileGateway(pc.root,"fixture-secret",loopback_only=True)
        attach(FastAPI(),restarted,Store(pc.root))
        await restarted.start(1)
        try:
            async with httpx.AsyncClient(base_url=f"https://127.0.0.1:{restarted.port}",verify=context,trust_env=False,
                        headers={"authorization":"Bearer "+pair["token"]}) as client:
                assert (await client.post("/memory/exchange",json=push)).raise_for_status().json()==first
                invalid=await client.post("/memory/exchange",json=request|{"private_field":"fixture-marker-not-echoed"})
                assert invalid.status_code==422 and "fixture-marker-not-echoed" not in invalid.text
                restarted.revoke(pair["device_id"])
                assert (await client.post("/memory/exchange",json=push)).status_code==401
        finally:
            await restarted.stop()
    asyncio.run(run())
