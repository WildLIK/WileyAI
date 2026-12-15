import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(not shutil.which("javac"), reason="JDK unavailable")
def test_live_bar_priorities_late_callbacks_and_unsubscribe(tmp_path):
    source = Path("android/app/src/main/java/ru/wildlik/wileyai/mobile/LiveBarState.java")
    probe = tmp_path / "Probe.java"
    probe.write_text("""
package ru.wildlik.wileyai.mobile;
import java.util.List;
class Probe {
    public static void main(String[] args) {
        var voice = new LiveBarState.Source();
        int[] changes = {0};
        Runnable render = () -> changes[0]++;
        voice.observe(render);
        voice.begin(1, LiveBarState.Stage.LISTENING, "Vosk", 10);
        voice.update(1, LiveBarState.Stage.RECOGNIZING, "Vosk");
        voice.update(1, LiveBarState.Stage.RECOGNIZING, "Vosk");
        voice.begin(2, LiveBarState.Stage.LISTENING, "GigaAM", 20);
        voice.update(1, LiveBarState.Stage.ERROR, "Vosk");
        var music = LiveBarState.status(LiveBarState.Stage.UNKNOWN_MUSIC, "");
        var missing = LiveBarState.status(LiveBarState.Stage.PERMISSION, "");
        var states = LiveBarState.order(music, voice.snapshot(), missing);
        if (!states.equals(List.of(missing, voice.snapshot(), music)) || changes[0] != 3)
            throw new AssertionError();
        voice.finish(2);
        voice.update(2, LiveBarState.Stage.SPEAKING, "");
        if (voice.snapshot() != null || changes[0] != 4) throw new AssertionError();
        voice.unobserve(render);
        voice.begin(3, LiveBarState.Stage.ROUTING, "", 30);
        if (changes[0] != 4) throw new AssertionError();

        voice.begin(4, LiveBarState.Stage.EXECUTING, "", 40);
        voice.update(4, LiveBarState.Stage.CONFIRM, "");
        if (voice.snapshot().stage() != LiveBarState.Stage.CONFIRM) throw new AssertionError();
        voice.end(4, LiveBarState.Stage.CANCELLED);
        voice.update(4, LiveBarState.Stage.EXECUTING, "");
        voice.end(4, LiveBarState.Stage.ERROR);
        if (!voice.terminal() || voice.snapshot().stage() != LiveBarState.Stage.CANCELLED)
            throw new AssertionError();
    }
}
""", encoding="utf-8")
    subprocess.run(["javac", "-encoding", "UTF-8", "-d", str(tmp_path), str(source.with_name("ProviderStatus.java")),
                    str(source), str(probe)], check=True)
    subprocess.run(["java", "-cp", str(tmp_path), "ru.wildlik.wileyai.mobile.Probe"], check=True)
