from base64 import b64decode, b64encode
import json
from pathlib import Path
import secrets
import shutil
import sqlite3
import subprocess

from fastapi.testclient import TestClient
import pytest

from core import intent_gate, providers
from core.api import create_app
from core.config import Settings
from core.local_arithmetic import answer
from core.storage import Store


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = json.loads((ROOT / "tests/fixtures/n05_holdout.json").read_text(encoding="utf-8"))


def expected(raw):
    if raw == "division_by_zero":
        return "Деление на ноль не определено."
    if raw and raw.startswith("~"):
        return "Приблизительно " + raw[1:] + "."
    return raw


def test_windows_calculations_agree_with_the_holdout():
    for text, value in FIXTURE["calculations"]:
        assert answer(text) == expected(value), text


def test_local_calculation_uses_chat_history_and_never_opens_a_model(tmp_path, monkeypatch):
    store = Store(tmp_path)
    store.save_settings(Settings(provider="compatible", base_url="https://fixture.invalid",
                                 model="selected", intent_gate=True))

    def unexpected(*args, **kwargs):
        pytest.fail("A deterministic calculation must bypass model selection and planning")

    monkeypatch.setattr(providers, "list_models", unexpected)
    monkeypatch.setattr(providers, "chat", unexpected)
    monkeypatch.setattr(intent_gate, "route", unexpected)
    token = secrets.token_urlsafe(32)
    with TestClient(create_app(tmp_path, token), headers={"Authorization": "Bearer " + token}) as client:
        response = client.post("/chat", json={"text": "Посчитай 23,5 + 6,5."})
        assert response.is_success and '"type": "done"' in response.text
        assert [(row["role"], row["content"]) for row in client.get("/messages").json()] == [
            ("user", "Посчитай 23,5 + 6,5."), ("assistant", "30"),
        ]


def test_windows_memory_context_agrees_with_the_holdout(tmp_path):
    store = Store(tmp_path)
    records = FIXTURE["memories"]["records"]
    ref = {text: label for label, text in records}
    for _, text in records:
        store.add_memory(text)
    for query, matching in FIXTURE["memories"]["queries"]:
        assert {ref[row["content"]] for row in store.memory_context(query)} == set(matching), query


def test_android_calculation_and_fts4_agree_with_the_same_holdout(tmp_path):
    javac, java = shutil.which("javac"), shutil.which("java")
    if not javac or not java:
        pytest.skip("JDK unavailable")
    source = ROOT / "android/app/src/main/java/ru/wildlik/wileyai/mobile"
    subprocess.run([javac, "-encoding", "UTF-8", "-d", str(tmp_path),
                    str(source / "LocalArithmetic.java"), str(source / "MemoryRetriever.java"),
                    str(ROOT / "tests/android/N05LocalPolicyProbe.java")], check=True, timeout=30)

    def decode(text):
        return b64decode(text).decode("utf-8") if text else None

    def request(rows):
        wire = "\n".join("\t".join([kind, *(b64encode(value.encode()).decode() for value in args)])
                         for kind, *args in rows) + "\n"
        run = subprocess.run([java, "-cp", str(tmp_path), "ru.wildlik.wileyai.mobile.N05LocalPolicyProbe"],
                             input=wire, encoding="utf-8", capture_output=True, check=True, timeout=20)
        return run.stdout.splitlines()

    cases = FIXTURE["calculations"]
    assert [decode(line) for line in request([("calculate", text) for text, _ in cases])] == [
        expected(value) for _, value in cases
    ]
    records = FIXTURE["memories"]["records"]
    queries = FIXTURE["memories"]["queries"]
    labels = {text: label for label, text in records}
    indexes = request([("index", text) for _, text in records])
    expressions = request([("query", query) for query, _ in queries])
    with sqlite3.connect(":memory:") as db:
        db.execute("CREATE VIRTUAL TABLE memory USING fts4(doc,tokenize=unicode61)")
        db.executemany("INSERT INTO memory VALUES (?)", ((decode(value),) for value in indexes))
        commands = []
        for (query, _), expression in zip(queries, expressions, strict=True):
            rows = db.execute("SELECT rowid FROM memory WHERE doc MATCH ? ORDER BY rowid DESC LIMIT 80",
                              (decode(expression),)).fetchall() if expression else []
            commands.append(("select", query, *(records[row[0] - 1][1] for row in rows)))
    for (query, matching), result in zip(queries, request(commands), strict=True):
        assert {labels[decode(value)] for value in result.split("\t") if value} == set(matching), query
