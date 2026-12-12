"""Run explicitly with pytest. Conversation routing on the existing isolated media fixture."""
from contextlib import contextmanager
import json
from time import perf_counter_ns

import pytest

from core import commands, providers, windows_audio, windows_media
from core.launch_verification import ExecutionText
from tests.test_media_manager import chat, ctx  # noqa: F401 - provides the pytest fixture


@pytest.mark.parametrize("kind,text", [
    ("pause", "Поставь музыку на паузу"),
    ("play", "Продолжи музыку"),
    ("next", "Следующий трек"),
    ("next_unverified", "Следующий трек"),
    ("volume", "Громкость 35"),
    ("open", "Открой Тестовик"),
])
def test_local_action_profile(ctx, tmp_path, monkeypatch, kind, text):
    client, app, sessions, _, sent, writes, special, _ = ctx
    app.state.store.patch_settings({"voice_diagnostics": True, "intent_gate": False,
                                    "allow_audio_control": True, "allow_app_open": True})
    fixture = tmp_path / "synthetic.exe"
    fixture.touch()
    app.state.store.add_alias("Тестовик", "app", str(fixture))
    app_calls, volume, llm = [], [], []

    def forbidden(*args, **kwargs):
        llm.append(1)
        raise AssertionError("Unexpected provider call")

    def launch(*args, **kwargs):
        app_calls.append(1)
        return ExecutionText("Fixture", {"status": "process_started"})

    @contextmanager
    def endpoint():
        class Output:
            level = 55

            def read(self):
                return {"volume": self.level, "muted": False}

            def set_volume(self, value):
                volume.append(value)
                self.level = value

        yield Output()

    monkeypatch.setattr(commands, "execute", launch)
    monkeypatch.setattr(windows_audio, "endpoint", endpoint)
    monkeypatch.setattr(providers, "chat", forbidden)
    monkeypatch.setattr(providers, "structured", forbidden)
    if kind == "next":
        # Provide a genuinely different state on the subsequent inventory.
        # The unchanged no-metadata case must still fail closed.
        perform = windows_media.perform_selected
        sessions[0]["track"] = {"title": "Synthetic 0"}

        def advance(identity, action):
            dispatched = perform(identity, action)
            sessions[0] = {**sessions[0], "track": {"title": f"Synthetic {i + 2}"}}
            return dispatched

        monkeypatch.setattr(windows_media, "perform_selected", advance)
    with (tmp_path / "actions.jsonl").open("x", encoding="utf-8") as log:
        for i in range(-1, 30):
            sessions[0]["state"] = "Paused" if kind == "play" else "Playing"
            sent.clear()
            volume.clear()
            app_calls.clear()
            start = perf_counter_ns()
            events = chat(client, text)
            route = (perf_counter_ns() - start) / 1e6
            timing, = (e for e in events if e["type"] == "voice_timing")
            result, = (e["action"]["status"] for e in events if e["type"] == "speech_result")
            calls = len(sent) + len(volume) + len(app_calls)
            print(json.dumps(dict(kind=kind, i=i, status=result, calls=calls, llm=len(llm), route_ms=route,
                                  timing={k: v for k, v in timing.items() if k.endswith("_ms")})), file=log, flush=True)
            assert not writes and not special and not llm
            assert calls == 1
            assert "model_begin_ms" not in timing
            if kind == "next_unverified":
                assert sent == [("smtc:AIMP", "next")] and result == "unconfirmed"
                assert "action_begin_ms" in timing and "action_confirmed_ms" not in timing
                continue
            if kind == "open":
                assert app_calls and result == "process_started"
            elif kind == "volume":
                assert volume == [35] and result == "confirmed"
            else:
                assert sent == [("smtc:AIMP", kind)] and result == "confirmed"
            assert timing["action_confirmed_ms"] >= timing["action_begin_ms"] >= 0
