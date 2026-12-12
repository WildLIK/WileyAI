"""Bounded command journal replay. Use synthetic rows only, including identical timestamps."""
import argparse
from contextlib import contextmanager
import json
from pathlib import Path
from statistics import median
import sys
import tempfile
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from core.storage import Store


def before(store, turn):
    return [{"phase": row["kind"], "status": row["status"], "details": json.loads(row["details"])}
            for row in store.list("actions", 100)
            if json.loads(row["details"]).get("request_id") == turn and row["kind"] != "command.trace"]


def run(root, size, repeats):
    store = Store(root)
    with store.db() as db:
        # Only the synthetic database. Reconstruct the legacy access path.
        db.execute("DROP INDEX IF EXISTS actions_recent")
        db.executemany("INSERT INTO actions VALUES (?,?,'qa','ok',?,?)", (
            (str(i), "command.trace" if i % 2 else "command.tool", f"t{i//4:09}",
             json.dumps({"request_id": str(i//4), "steps": ["neutral"] * (140 if i % 2 else 1)}))
            for i in range(size)))
    turn = str((size - 1) // 4)
    reference = before(store, turn)
    assert len(reference) == 2

    def test(name, fn):
        wall, cpu = [], []
        for _ in range(repeats):
            began, used = time.perf_counter_ns(), time.process_time_ns()
            result = fn(store, turn)
            wall.append((time.perf_counter_ns() - began) / 1e6)
            cpu.append((time.process_time_ns() - used) / 1e6)
            assert result == reference
        # Capture the actual SELECT once outside the timed interval, including
        # the outer filtering query of recent_action_steps on the current arm.
        original, selects = store.db, []

        @contextmanager
        def capture():
            with original() as db:
                db.set_trace_callback(lambda sql: selects.append(sql) if sql.lstrip().upper().startswith("SELECT") else None)
                yield db

        with patch.object(store, "db", capture):
            assert fn(store, turn) == reference
        assert len(selects) == 1
        with original() as db:
            plan = [r[3] for r in db.execute("EXPLAIN QUERY PLAN " + selects[0])]
        return dict(case=name, records=size, wall_ms=wall, cpu_ms=cpu, plan=plan)

    yield test("legacy", before)
    with store.db() as db:
        begin = time.perf_counter_ns()
        db.execute("CREATE INDEX actions_recent ON actions(created)")
        index_ms = (time.perf_counter_ns() - begin) / 1e6
    yield dict(test("index", before), index_ms=index_ms)
    if hasattr(store, "recent_action_steps"):
        yield test("current", Store.recent_action_steps)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    base = Path(tempfile.mkdtemp(prefix="audit-", dir=args.output))
    print(base, flush=True)
    with (base / "audit.jsonl").open("x") as stream:
        for size in (100, 1000, 10000):
            for row in run(base / str(size), size, 60):
                values = sorted(row["wall_ms"])
                print(row["case"], size, round(median(values), 3), round(values[56], 3), row["plan"], flush=True)
                print(json.dumps(row), file=stream, flush=True)
