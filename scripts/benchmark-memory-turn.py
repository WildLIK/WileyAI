"""Time production memory operations on synthetic data in a new disposable local profile."""
import argparse
import gc
import json
import math
from pathlib import Path
import statistics
import sys
import tempfile
import time

import psutil

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from core.conversation_brief import compact
from core.peer_memory import Exchange, configure, exchange
from core.storage import Store


def measure(operation, count):
    results=[]
    for _ in range(count):
        begin=time.perf_counter_ns()
        operation()
        results.append((time.perf_counter_ns()-begin)/1e6)
    return {"n":count,"p50_ms":round(statistics.median(results),3),
            "p95_ms":round(sorted(results)[math.ceil(.95*count)-1],3)}


def benchmark(root, size, repeats):
    store=Store(root)
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        for i in range(size):
            store._write_memory(db,f"Карточка синтетического проекта {i}, образец QA{i:06}.","fact")
    for i in range(90):
        store.add_message("user" if i%2==0 else "assistant",
            "Мы решили собрать макет." if i==4 else f"Нейтральное сообщение {i}.")
    target=f"QA{size//2:06}"
    assert store.memory_context(target)
    def brief():
        return compact(store,store.generation_history(96),"Продолжим работу",900)
    assert brief()[0]
    peer="0"*31+"1"
    configure(store,peer,["fact"])
    page=exchange(store,peer,Exchange(version=1,category="fact"))
    while page["more"]:
        page=exchange(store,peer,Exchange(version=1,category="fact",cursor=page["cursor"],epoch=page["epoch"]))
    last=Exchange(version=1,category="fact",cursor=page["cursor"],epoch=page["epoch"])
    proc=psutil.Process()
    gc.collect()
    before=proc.memory_info().rss
    methods={"fts_and_context":lambda:store.memory_context(target),
             "history_and_brief_90":brief,"unchanged_pc_exchange":lambda:exchange(store,peer,last)}
    timings={name:measure(call,repeats) for name,call in methods.items()}
    gc.collect()
    return {"records":size,"sqlite_bytes":store.path.stat().st_size,"timings":timings,
            "rss_before":before,"rss_after":proc.memory_info().rss}


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--qa-root",type=Path,required=True)
    cli.add_argument("--output",type=Path,required=True)
    cli.add_argument("--repeats",type=int,default=100)
    params=cli.parse_args()
    if not 10<=params.repeats<=1000:
        cli.error("Use 10–1000 observations per operation")
    with tempfile.TemporaryDirectory(prefix="memory-turn-",dir=params.qa_root) as tmp:
        result=[benchmark(Path(tmp)/str(size),size,params.repeats) for size in (100,1000,10000)]
    params.output.write_text(json.dumps(result,indent=2),encoding="utf-8")
