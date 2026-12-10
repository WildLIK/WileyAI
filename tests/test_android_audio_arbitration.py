from pathlib import Path
import shutil
import subprocess

import pytest


def test_exclusive_capture_playback_and_tail(tmp_path):
    javac, java = shutil.which("javac"), shutil.which("java")
    if not javac or not java:
        pytest.skip("JDK unavailable")
    root = Path(__file__).resolve().parents[1]
    package = root / "android/app/src/main/java/ru/wildlik/wileyai/mobile"
    subprocess.run([
        javac, "-encoding", "UTF-8", "-d", str(tmp_path),
        str(package / "VoiceTelemetry.java"), str(root / "tests/android/AudioArbitrationProbe.java"),
    ], check=True, timeout=30)
    subprocess.run([java, "-cp", str(tmp_path), "ru.wildlik.wileyai.mobile.AudioArbitrationProbe"],
                   check=True, timeout=10)


def write_audio_focus_stubs(tmp_path):
    stubs = {
        "android/content/Context.java": """package android.content;
            import android.media.AudioManager;
            public class Context {
                private final AudioManager audio = new AudioManager();
                public Context getApplicationContext() { return this; }
                public <T> T getSystemService(Class<T> type) { return type.cast(audio); }
            }""",
        "android/os/Looper.java": """package android.os;
            import java.util.ArrayDeque;
            public class Looper {
                public static final ArrayDeque<Runnable> pending = new ArrayDeque<>();
                public static Looper getMainLooper() { return new Looper(); }
                public static void drain() { while (!pending.isEmpty()) pending.remove().run(); }
            }""",
        "android/os/SystemClock.java": """package android.os;
            public class SystemClock { public static long elapsedRealtime() { return 1000; } }""",
        "android/os/Handler.java": """package android.os;
            public class Handler {
                private static final java.util.Map<Runnable,Long> delayed = new java.util.LinkedHashMap<>();
                public Handler(Looper looper) {}
                public boolean post(Runnable callback) { return Looper.pending.offer(callback); }
                public void postDelayed(Runnable callback, long millis) { delayed.put(callback,millis); }
                public void removeCallbacks(Runnable callback) { Looper.pending.remove(callback); delayed.remove(callback); }
                public static void fireDelayed(long millis) {
                    for(var entry:new java.util.ArrayList<>(delayed.entrySet())) if(entry.getValue()==millis) {
                        delayed.remove(entry.getKey()); Looper.pending.offer(entry.getKey());
                    }
                }
                public static void flush() { Looper.drain(); }
            }""",
        "android/util/Log.java": """package android.util;
            public class Log {
                public static int i(String tag, String text) { return 0; }
                public static int w(String tag, String text) { return 0; }
            }""",
        "android/media/AudioAttributes.java": """package android.media;
            public class AudioAttributes {
                public static final int USAGE_ASSISTANT = 16, CONTENT_TYPE_SPEECH = 1;
                public static class Builder {
                    public Builder setUsage(int usage) { return this; }
                    public Builder setContentType(int type) { return this; }
                    public AudioAttributes build() { return new AudioAttributes(); }
                }
            }""",
        "android/media/AudioFocusRequest.java": """package android.media;
            import android.os.Handler;
            public class AudioFocusRequest {
                AudioManager.OnAudioFocusChangeListener listener;
                public static class Builder {
                    final AudioFocusRequest request = new AudioFocusRequest();
                    public Builder(int mode) {}
                    public Builder setAudioAttributes(AudioAttributes attributes) { return this; }
                    public Builder setWillPauseWhenDucked(boolean pause) { return this; }
                    public Builder setOnAudioFocusChangeListener(AudioManager.OnAudioFocusChangeListener listener,
                                                                  Handler handler) {
                        request.listener = listener; return this;
                    }
                    public AudioFocusRequest build() { return request; }
                }
            }""",
        "android/media/AudioManager.java": """package android.media;
            public class AudioManager {
                public static final int AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK = 3, AUDIOFOCUS_REQUEST_FAILED = 0,
                    AUDIOFOCUS_REQUEST_GRANTED = 1, AUDIOFOCUS_GAIN = 1, AUDIOFOCUS_LOSS = -1,
                    AUDIOFOCUS_LOSS_TRANSIENT = -2, AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK = -3;
                public interface OnAudioFocusChangeListener { void onAudioFocusChange(int change); }
                public int result = AUDIOFOCUS_REQUEST_GRANTED;
                public int focusRequests, abandons;
                public OnAudioFocusChangeListener listener;
                public int requestAudioFocus(AudioFocusRequest request) { focusRequests++; listener = request.listener; return result; }
                public void abandonAudioFocusRequest(AudioFocusRequest request) { abandons++; }
            }""",
        "ru/wildlik/wileyai/mobile/AudioRouteManager.java": """package ru.wildlik.wileyai.mobile;
            import android.content.Context;
            import android.media.AudioManager;
            final class AudioRouteManager {
                static boolean call, bluetooth, failTopology, failMode;
                static int route = 7;
                static Watch watcher;
                static boolean othersNeedMic(Context context) {
                    if (failMode) throw new IllegalStateException("test audio mode unavailable");
                    return call;
                }
                static boolean hasBluetoothOutput(AudioManager audio) { return bluetooth; }
                static int[] topology(Context context) {
                    if (failTopology) throw new IllegalStateException("test route unavailable");
                    return new int[]{route};
                }
                static class Watch {
                    final Runnable callback;
                    boolean closed;
                    Watch(Context context, Runnable callback) { watcher = this; this.callback = callback; }
                    void fire() { if (!closed) callback.run(); }
                    void close() { closed = true; }
                }
            }""",
        "ru/wildlik/wileyai/mobile/HandsFreeService.java": """package ru.wildlik.wileyai.mobile;
            final class HandsFreeService {
                static boolean deferWakeRelease;
                static Runnable release;
                static void pauseWakeForPlayback(Runnable callback) {
                    if (deferWakeRelease) release = callback; else callback.run();
                }
            }""",
    }
    sources = []
    for name, source in stubs.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        sources.append(str(path))
    return sources


def test_platform_focus_refusal_interruption_and_stale_callbacks(tmp_path):
    javac, java = shutil.which("javac"), shutil.which("java")
    if not javac or not java:
        pytest.skip("JDK unavailable")
    root = Path(__file__).resolve().parents[1]
    package = root / "android/app/src/main/java/ru/wildlik/wileyai/mobile"
    sources = write_audio_focus_stubs(tmp_path)
    subprocess.run([
        javac, "-encoding", "UTF-8", "-d", str(tmp_path), *sources,
        str(package / "VoiceTelemetry.java"), str(package / "VoiceOutput.java"),
        str(root / "tests/android/VoiceFocusProbe.java"),
    ], check=True, timeout=30)
    subprocess.run([java, "-cp", str(tmp_path), "ru.wildlik.wileyai.mobile.VoiceFocusProbe"],
                   check=True, timeout=10)
