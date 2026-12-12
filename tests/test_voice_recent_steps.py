import json

from core.storage import Store


def test_legacy_journal_gets_index_without_changing_latest_100_boundary(tmp_path):
    store = Store(tmp_path)
    with store.db() as db:
        db.execute("DROP INDEX IF EXISTS actions_recent")
        for i in range(103):
            kind = "command.trace" if i % 2 else "command.tool"
            db.execute("INSERT INTO actions VALUES (?,?,'demo','ok','same',?)",
                       (str(i), kind, json.dumps({"request_id": "other" if i == 102 else "turn", "i": i})))
    old = store.list("actions", 103)
    reopened = Store(tmp_path)
    assert reopened.list("actions", 103) == old
    assert reopened.recent_action_steps("turn") == [
        {"phase": "command.tool", "status": "ok", "details": {"request_id": "turn", "i": i}}
        for i in range(4, 102, 2)]
    assert reopened.recent_action_steps("missing") == []
    with reopened.db() as db:
        assert "actions_recent" in {r["name"] for r in db.execute("PRAGMA index_list(actions)")}
