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
                int mode;
                public static class Builder {
                    final AudioFocusRequest request = new AudioFocusRequest();
                    public Builder(int mode) { request.mode = mode; }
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
                public static final int AUDIOFOCUS_GAIN_TRANSIENT = 2,
                    AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK = 3, AUDIOFOCUS_REQUEST_FAILED = 0,
                    AUDIOFOCUS_REQUEST_GRANTED = 1, AUDIOFOCUS_GAIN = 1, AUDIOFOCUS_LOSS = -1,
                    AUDIOFOCUS_LOSS_TRANSIENT = -2, AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK = -3;
                public interface OnAudioFocusChangeListener { void onAudioFocusChange(int change); }
                public int result = AUDIOFOCUS_REQUEST_GRANTED;
                public int focusRequests, abandons, focusMode;
                public OnAudioFocusChangeListener listener;
                public int requestAudioFocus(AudioFocusRequest request) { focusRequests++; listener = request.listener; focusMode = request.mode; return result; }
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
                 static int[] outputTopology(Context context) {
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


def test_audio_input_route_and_legacy_sco_recovery(tmp_path):
    javac, java = shutil.which("javac"), shutil.which("java")
    if not javac or not java:
        pytest.skip("JDK unavailable")
    root = Path(__file__).resolve().parents[1]
    package = root / "android/app/src/main/java/ru/wildlik/wileyai/mobile"
    sources = write_audio_focus_stubs(tmp_path)
    sources = [p for p in sources if not p.endswith("AudioRouteManager.java")]
    stubs = {
        "android/Manifest.java": """package android;
            public class Manifest { public static class permission {
                public static final String BLUETOOTH_CONNECT = "bt";
            }}""",
        "android/content/pm/PackageManager.java": """package android.content.pm;
            public class PackageManager { public static final int PERMISSION_GRANTED = 0; }""",
        "android/content/Context.java": """package android.content;
            import android.media.AudioManager;
            public class Context {
                public static final String AUDIO_SERVICE="audio";
                public static final int MODE_PRIVATE=0;
                private final AudioManager audio=new AudioManager();
                public Context getApplicationContext(){return this;}
                public int checkSelfPermission(String key){return 0;}
                public Object getSystemService(String key){return audio;}
                public <T> T getSystemService(Class<T> type){return type.cast(audio);}
                public SharedPreferences getSharedPreferences(String name, int mode){return new SharedPreferences();}
            }""",
        "android/content/SharedPreferences.java": """package android.content;
            public class SharedPreferences {
                public boolean getBoolean(String key,boolean fallback){return fallback;}
                public SharedPreferences edit(){return this;}
                public SharedPreferences putBoolean(String key,boolean value){return this;}
                public void apply(){}
            }""",
        "android/os/Build.java": """package android.os;
            public class Build { public static class VERSION { public static int SDK_INT=34; } }""",
        "android/media/AudioDeviceInfo.java": """package android.media;
            public record AudioDeviceInfo(int id,int type,boolean input) {
                public static final int TYPE_BLUETOOTH_A2DP=1, TYPE_BLUETOOTH_SCO=2, TYPE_BLE_HEADSET=3,
                    TYPE_WIRED_HEADSET=4, TYPE_WIRED_HEADPHONES=5, TYPE_USB_HEADSET=6, TYPE_BUILTIN_MIC=7,
                    TYPE_USB_DEVICE=8, TYPE_USB_ACCESSORY=9;
                public int getId(){return id;} public int getType(){return type;}
                public boolean isSource(){return input;} public boolean isSink(){return !input;}
                public String getProductName(){return "test device";}
            }""",
        "android/media/AudioDeviceCallback.java": """package android.media;
            public class AudioDeviceCallback {
                public void onAudioDevicesAdded(AudioDeviceInfo[] d){}
                public void onAudioDevicesRemoved(AudioDeviceInfo[] d){}
            }""",
        "android/media/AudioRecordingConfiguration.java": """package android.media;
            public class AudioRecordingConfiguration { public boolean isClientSilenced(){return false;} }""",
        "android/media/AudioRecord.java": """package android.media;
            public class AudioRecord {
                public AudioDeviceInfo device;
                public int getAudioSource(){return 1;}
                public int getAudioSessionId(){return 1;}
                public AudioDeviceInfo getRoutedDevice(){return device;}
                public AudioRecordingConfiguration getActiveRecordingConfiguration(){return null;}
            }""",
        "android/media/MediaRecorder.java": """package android.media;
            public class MediaRecorder { public static class AudioSource {
                public static final int MIC=1, VOICE_RECOGNITION=6, VOICE_COMMUNICATION=7;
            }}""",
        "android/media/AudioManager.java": """package android.media;
            import android.os.Handler;
            import java.util.*;
            import java.util.concurrent.Executor;
            public class AudioManager {
                public static final int GET_DEVICES_INPUTS=1,GET_DEVICES_OUTPUTS=2;
                public static final int MODE_NORMAL=0, MODE_RINGTONE=1, MODE_IN_CALL=2, MODE_IN_COMMUNICATION=3,
                    MODE_CALL_SCREENING=4, MODE_CALL_REDIRECT=5, MODE_COMMUNICATION_REDIRECT=6;
                public interface OnModeChangedListener {void onModeChanged(int mode);}
                private AudioDeviceCallback callback;
                public int mode, scoStarts, scoStops;
                public boolean failScoOn,failScoOff,sco;
                public AudioDeviceInfo[] inputs={},outputs={};
                public AudioDeviceInfo[] getDevices(int flags){
                    if (flags==GET_DEVICES_INPUTS) return inputs;
                    if (flags==GET_DEVICES_OUTPUTS) return outputs;
                    var both=new ArrayList<>(Arrays.asList(inputs));
                    both.addAll(Arrays.asList(outputs)); return both.toArray(AudioDeviceInfo[]::new);
                }
                public int getMode(){return mode;} public boolean isMicrophoneMute(){return false;}
                public void registerAudioDeviceCallback(AudioDeviceCallback cb,Handler h){callback=cb;}
                public void unregisterAudioDeviceCallback(AudioDeviceCallback cb){callback=null;}
                public void devicesChanged(){if(callback!=null)callback.onAudioDevicesAdded(new AudioDeviceInfo[0]);}
                public void addOnModeChangedListener(Executor ex, OnModeChangedListener listener){}
                public void removeOnModeChangedListener(OnModeChangedListener listener){}
                public List<AudioDeviceInfo> getAvailableCommunicationDevices(){return Arrays.asList(outputs);}
                public boolean setCommunicationDevice(AudioDeviceInfo dev){return true;}
                public AudioDeviceInfo getCommunicationDevice(){return null;}
                public void clearCommunicationDevice(){}
                public boolean isBluetoothScoAvailableOffCall(){return true;}
                public boolean isBluetoothScoOn(){return sco;}
                public void setBluetoothScoOn(boolean active){
                    if(active?failScoOn:failScoOff)throw new IllegalStateException();
                    sco=active;
                }
                public void startBluetoothSco(){scoStarts++;}
                public void stopBluetoothSco(){scoStops++; sco=false;}
            }""",
    }
    for effect in ("AcousticEchoCanceler", "NoiseSuppressor"):
        stubs[f"android/media/audiofx/{effect}.java"] = f"""package android.media.audiofx;
            public class {effect} {{
                public static boolean isAvailable(){{return false;}}
                public static {effect} create(int id){{return null;}}
                public void setEnabled(boolean enabled){{}}
                public boolean getEnabled(){{return false;}}
                public void release(){{}}
            }}"""
    stubs["android/util/Log.java"] = """package android.util;
        public class Log {
            public static int i(String tag,String message){return 0;}
            public static int w(String tag,String message,Throwable cause){return 0;}
        }"""
    for name, source in stubs.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        if str(path) not in sources:
            sources.append(str(path))
    sources = [p for p in sources if not p.endswith("/AudioFocusRequest.java")
               and not p.endswith("\\AudioFocusRequest.java") and not p.endswith("HandsFreeService.java")]
    subprocess.run([javac, "-encoding", "UTF-8", "-d", str(tmp_path), *sources,
                    str(package / "VoiceTelemetry.java"), str(package / "AudioRouteManager.java"),
                    str(root / "tests/android/VoiceRouteProbe.java")], check=True, timeout=30)
    subprocess.run([java, "-cp", str(tmp_path), "ru.wildlik.wileyai.mobile.VoiceRouteProbe"],
                   check=True, timeout=10)
