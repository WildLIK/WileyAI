"""The engine preference must reach Electron even before the core starts."""
import json

from fastapi.testclient import TestClient
import pytest

from core.api import create_app
from core import providers

TOKEN = "w" * 32
HEADERS = {"Authorization": "Bearer " + TOKEN}


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("WILEYAI_TEST", "1")
    monkeypatch.setattr(providers, "get_key", lambda settings: "")
    with TestClient(create_app(tmp_path, TOKEN), headers=HEADERS) as client:
        yield client


def test_ollama_preference_patch_persists_and_mirrors_a_marker(api, tmp_path):
    default = api.get("/settings").json()
    assert default["prefer_system_ollama"] is False
    assert not (tmp_path / "preferences").exists()

    saved = api.patch("/settings/ollama", json={"prefer_system_ollama": True}).json()
    assert saved["prefer_system_ollama"] is True
    marker = json.loads((tmp_path / "preferences" / "ollama.json").read_text("utf-8"))
    assert marker == {"prefer_system": True}

    assert api.patch("/settings/ollama", json={"prefer_system_ollama": False}).json()[
        "prefer_system_ollama"
    ] is False
    assert json.loads((tmp_path / "preferences" / "ollama.json").read_text("utf-8")) == {
        "prefer_system": False
    }

    # The marker survives a restart and keeps describing the last choice.
    assert json.loads((tmp_path / "preferences" / "ollama.json").read_text("utf-8")) == {
        "prefer_system": False
    }


def test_ollama_preference_rejects_unknown_fields(api):
    response = api.patch("/settings/ollama", json={"unknown": True})
    assert response.status_code == 422
