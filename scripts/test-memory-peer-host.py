"""Offline Android JVM to Windows Gateway integration. Uses an existing Robolectric 4.12.2 cache."""
import argparse
import asyncio
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from zipfile import ZipFile

from fastapi import FastAPI

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from core.mobile import MobileGateway
from core.backups import Backups
from core.peer_memory import attach, configure
from core.storage import Store


def classpath(cache, work):
    libraries = []
    groups = ("org.robolectric","junit","org.hamcrest","org.ow2.asm","com.google.guava","com.google.errorprone",
              "com.google.j2objc","javax.inject","javax.annotation","org.conscrypt","org.bouncycastle",
              "com.almworks.sqlite4java","com.google.auto.value","androidx.test","androidx.test.espresso",
              "org.checkerframework","com.google.code.findbugs")
    for group in groups:
        for artifact in (cache/group).glob("*"):
            versions = sorted(artifact.iterdir(),key=lambda x:x.name,reverse=True)
            for version in versions:
                files = [p for p in version.glob("*/*") if p.name in
                         {f"{artifact.name}-{version.name}.jar",f"{artifact.name}-{version.name}.aar"}]
                if not files:
                    continue
                path = files[0]
                if path.suffix==".aar":
                    dest=work/(group+"-"+artifact.name+".jar")
                    with ZipFile(path) as archive: dest.write_bytes(archive.read("classes.jar"))
                    path=dest
                libraries.append(str(path))
                break
    return libraries


async def run(args, work):
    compiled=work/"classes"
    compiled.mkdir()
    paths=[str(compiled),str(args.classes.resolve()),str(args.android.resolve()),*classpath(args.cache,work)]
    cp=os.pathsep.join(paths)
    test_names=["MemoryPeerHostTest","PreferenceLearningHostTest"]
    sources=[str(ROOT/"tests/android"/(name+".java")) for name in test_names]
    subprocess.run(["javac","-encoding","UTF-8","-cp",cp,"-d",str(compiled),*sources],check=True)
    store=Store(work/"pc")
    gateway=MobileGateway(store.root,secrets.token_urlsafe(32),loopback_only=True)
    attach(FastAPI(),gateway,store)
    pc_fact=store.add_memory("Факт с компьютера","fact")
    # PinnedTls intentionally accepts the product port only. Bind to loopback in this fixture.
    await gateway.start(1)
    try:
        with patch("core.mobile.local_addresses",return_value=["127.0.0.1"]):
            uri=gateway.pairing("127.0.0.1")["uri"]
        invitation=parse_qs(urlsplit(uri).query)
        env=dict(os.environ, QA_PEER_PIN=invitation["fingerprint"][0],
                 QA_PEER_CODE=invitation["code"][0],QA_PEER_PORT=str(gateway.port))
        cmd=["java","-Xmx512m","-Djava.awt.headless=true","-Drobolectric.offline=true",
             "-Drobolectric.dependency.dir="+str(args.android.resolve().parent),"-Djava.io.tmpdir="+str(work),
             "-cp",cp,"org.junit.runner.JUnitCore",*["ru.wildlik.wileyai.mobile."+name for name in test_names]]
        async def consent():
            while not (work/"requested-grant").is_file():
                await asyncio.sleep(.05)
            assert len(gateway.devices)==1
            configure(store,gateway.devices[0]["id"],["fact"])
            (work/"granted").touch()
            while not (work/"requested-regrant").is_file():
                await asyncio.sleep(.05)
            backups=Backups(store)
            earlier=backups.export()
            configure(store,gateway.devices[0]["id"],[])
            store.remove_memory(pc_fact["id"])
            backups.restore(backups.preview(earlier)["ticket"])
            configure(store,gateway.devices[0]["id"],["fact"])
            (work/"regranted").touch()
        grant=asyncio.create_task(consent())
        try:
            await asyncio.to_thread(subprocess.run,cmd,cwd=work,env=env,check=True,timeout=155)
            await asyncio.wait_for(grant,2)
        finally:
            grant.cancel()
            await asyncio.gather(grant,return_exceptions=True)
        assert {r["content"] for r in store.memories()}=={"Принятая новая версия с телефона"}
        with store.db() as db: assert db.execute("SELECT COUNT(*) FROM memory_tombstones").fetchone()[0]==2
        print("PASS: one-use pairing, per-category grant, real Android and Windows SQLite via pinned TLS, lost ACK, deletion and regrant after backup restore.")
    finally:
        await gateway.shutdown()


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for opt in ("cache","android","classes","qa-root"):
        parser.add_argument("--"+opt,type=Path,required=True)
    params=parser.parse_args()
    if not shutil.which("javac") or not params.android.is_file() or not (params.classes/"ru/wildlik/wileyai/mobile/MemoryPeerSync.class").is_file():
        parser.error("Provide the installed JDK, offline Android SDK 34 Robolectric jar and compiled app classes")
    with tempfile.TemporaryDirectory(prefix="peer-jvm-", dir=params.qa_root) as directory:
        asyncio.run(run(params,Path(directory)))
