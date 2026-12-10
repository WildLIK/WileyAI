"""Fit on the old research corpus, evaluate once on disjoint synthetic projects. No model downloads."""
from argparse import ArgumentParser
from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import socket
import sqlite3
import statistics
import subprocess
import sys
import time

import httpx
import psutil
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from core.memory import normalized, search_expression

MODEL="embeddinggemma:300m"


@contextmanager
def local_model(directory, log):
    executable=Path(os.environ["LOCALAPPDATA"])/"Programs/Ollama/ollama.exe"
    if not (directory/"manifests-v2/ollama.com/library/embeddinggemma/300m").is_file() or psutil.virtual_memory().available<2500*2**20:
        raise RuntimeError("Нужны установленные веса и 2500 МиБ свободной памяти")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        port=sock.getsockname()[1]
    env=dict(os.environ,OLLAMA_HOST=f"127.0.0.1:{port}",OLLAMA_MODELS=str(directory),OLLAMA_NO_CLOUD="1",OLLAMA_NOPRUNE="1",
             OLLAMA_NUM_PARALLEL="1",OLLAMA_MAX_LOADED_MODELS="1")
    with log.open("wb") as stream:
        proc=subprocess.Popen([str(executable),"serve"],env=env,stdout=stream,stderr=stream,creationflags=subprocess.CREATE_NO_WINDOW)
        owner=psutil.Process(proc.pid)
        try:
            with httpx.Client(base_url=f"http://127.0.0.1:{port}",trust_env=False,follow_redirects=False,timeout=60) as client:
                for _ in range(120):
                    if proc.poll() is not None:
                        raise RuntimeError("Изолированный Ollama завершился")
                    if any(c.status=="LISTEN" and c.laddr.port==port for c in owner.net_connections("inet")):
                        break
                    time.sleep(.1)
                else:
                    raise RuntimeError("Ollama не открыл собственный сокет")
                models=client.get("/api/tags").raise_for_status().json()["models"]
                if not any(m["name"]==MODEL and not m.get("remote_model") for m in models):
                    raise RuntimeError("Локальная модель отсутствует")
                yield client,owner
        finally:
            if proc.poll() is None:
                children=owner.children(recursive=True)
                proc.terminate()
                proc.wait(timeout=10)
                for child in children:
                    try: child.terminate()
                    except psutil.NoSuchProcess: pass


def vectors(client,texts):
    response=client.post("/api/embed",json={"model":MODEL,"input":texts,"truncate":False,
        "options":{"num_gpu":0,"num_thread":4},"keep_alive":"2m"}).raise_for_status().json()
    a=np.asarray(response["embeddings"],dtype=np.float32)
    if len(a)!=len(texts) or not np.isfinite(a).all() or np.any(np.linalg.norm(a,axis=1)==0):
        raise ValueError("Неполный ответ энкодера")
    return a/np.linalg.norm(a,axis=1,keepdims=True)


def sample(client,data):
    rows=[r for r in data["records"] if r["visible"] and r["state"]=="active"]
    matrix=vectors(client,[r["text"] for r in rows]) if client else None
    samples=[]
    sql=sqlite3.connect(":memory:")
    try:
        sql.execute("CREATE VIRTUAL TABLE idx USING fts5(id UNINDEXED,scope UNINDEXED,text)")
        sql.executemany("INSERT INTO idx VALUES(?,?,?)",[(r["id"],r["scope"],normalized(r["text"])) for r in rows])
        for q in data["queries"]:
            start=time.perf_counter()
            keys=search_expression(q["text"])
            lex=[row[0] for row in sql.execute("SELECT id FROM idx WHERE idx MATCH ? AND scope=? ORDER BY rank,id LIMIT 12",(keys,q["scope"]))] if keys else []
            lex_ms=(time.perf_counter()-start)*1000
            if matrix is None:
                samples.append((q["correct"],lex,[],lex_ms,lex_ms))
                continue
            vec=vectors(client,[q["text"]])[0]
            cos=matrix@vec
            ranking=sorted([(float(s),r["id"]) for s,r in zip(cos,rows) if r["scope"]==q["scope"]],reverse=True)
            samples.append((q["correct"],lex,ranking,lex_ms,(time.perf_counter()-start)*1000))
        index_bytes=sql.execute("PRAGMA page_size").fetchone()[0]*sql.execute("PRAGMA page_count").fetchone()[0]
    finally:
        sql.close()
    return samples,{"index_vector_bytes":matrix.nbytes if matrix is not None else 0,"index_fts_bytes":index_bytes}


def scores(samples,method,floor=0.,gap=0.):
    hits={k:[] for k in (1,3,5)}
    reciprocal=[]; false=0; absent=0; emitted=0; relevant=0; lat=[]
    for correct,lex,rank,lex_ms,ms in samples:
        if method=="fts":
            result=lex
        else:
            semantic=[i for score,i in rank if score>=.35]
            points={}
            for listing in (lex,semantic):
                for n,item in enumerate(listing,1):
                    points[item]=points.get(item,0)+1/(60+n)
            result=sorted(points,key=lambda k:(-points[k],k))
            if method=="gated":
                # Require semantic agreement on the emitted head and separation from its nearest rival.
                if not rank or rank[0][0]<floor or (len(rank)>1 and rank[0][0]-rank[1][0]<gap):
                    result=[]
                elif not result or result[0]!=rank[0][1]:
                    result=[]
            if method=="embedding": result=semantic
        lat.append(lex_ms if method=="fts" else ms)
        emitted+=bool(result)
        relevant+=bool(result and result[0] in correct)
        if correct:
            for k,values in hits.items(): values.append(len(set(correct)&set(result[:k]))/len(correct))
            reciprocal.append(next((1/i for i,item in enumerate(result,1) if item in correct),0))
        else:
            absent+=1
            false+=bool(result)
    return {"n":len(samples),"unanswerable":absent,"false_accepts":false,
            "correct_refusal":round(1-false/absent,4),"precision_at1_answered":round(relevant/max(1,emitted),4),
            "MRR":round(statistics.mean(reciprocal),4),
            **{f"recall@{k}":round(statistics.mean(v),4) for k,v in hits.items()},
            "p50_ms":round(float(np.percentile(lat,50)),3),"p95_ms":round(float(np.percentile(lat,95)),3)}


def holdout(path):
    groups=json.loads(path.read_text(encoding="utf-8-sig"))
    negatives=groups.pop("absent")
    rows=[]; queries=[]
    for i,(name,topics) in enumerate(groups.items()):
        for j,(fact,*prompts) in enumerate(topics):
            key=f"h{i}-{j}"
            rows.append(dict(text=fact,id=key,scope=name,visible=True,state="active"))
            queries.extend(dict(text=q,scope=name,correct=[key]) for q in prompts)
        queries.extend(dict(text=q,scope=name,correct=[]) for q in negatives[i])
    return dict(records=rows,queries=queries)


def main():
    parser=ArgumentParser()
    parser.add_argument("--models",type=Path)
    parser.add_argument("--lexical-only",action="store_true")
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    dev_path=ROOT/"tests/fixtures/memory-search-development.json"
    test_path=ROOT/"tests/fixtures/memory-search-holdout.ru.json"
    if args.lexical_only:
        results,index=sample(None,holdout(test_path))
        args.output.write_text(json.dumps({"holdout_sha256":hashlib.sha256(test_path.read_bytes()).hexdigest(),
            "fts":scores(results,"fts"),**index},indent=2),encoding="utf-8")
        return
    if not args.models:
        parser.error("--models is required for local embedding evaluation")
    with local_model(args.models,args.output.with_suffix(".log")) as (client,owner):
        start=time.perf_counter()
        vectors(client,["Нейтральная калибровочная строка"])
        cold=(time.perf_counter()-start)*1000
        dev,_=sample(client,json.loads(dev_path.read_text(encoding="utf-8-sig")))
        trials=[]
        for floor in (.35,.40,.45,.50,.55,.60,.65,.70):
            for gap in (0,.025,.05,.10):
                score=scores(dev,"gated",floor,gap)
                if score["false_accepts"]<=1:
                    trials.append((score["recall@3"],score["MRR"],-floor,-gap,floor,gap))
        if not trials: raise ValueError("Ни один порог не прошёл валидацию")
        floor,gap=max(trials)[-2:]
        test,index=sample(client,holdout(test_path))
        result={"development_sha256":hashlib.sha256(dev_path.read_bytes()).hexdigest(),"holdout_sha256":hashlib.sha256(test_path.read_bytes()).hexdigest(),
                "model":MODEL,"device":"CPU, 4 threads","cold_ms":round(cold,2),"development_queries":len(dev),"floor":floor,"margin":gap,
                "development":scores(dev,"gated",floor,gap),"holdout":{m:scores(test,m,floor,gap) for m in ("fts","embedding","hybrid","gated")},
                "rss_tree_mib":round(sum(p.memory_info().rss for p in [owner,*owner.children(recursive=True)])/2**20,2),
                "vram_bytes":sum(m.get("size_vram",0) for m in client.get("/api/ps").json()["models"]),**index}
        args.output.write_text(json.dumps(result,indent=2),encoding="utf-8")
        print(json.dumps(result["holdout"]))


if __name__=="__main__":
    main()
