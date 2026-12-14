package ru.wildlik.wileyai.mobile;

import android.content.Context;
import android.media.AudioDeviceInfo;
import android.media.AudioManager;
import android.media.AudioRecord;
import android.os.Build;
import android.os.Handler;
import java.util.concurrent.atomic.AtomicInteger;

public final class VoiceRouteProbe {
    private static void check(boolean ok, String label) {
        if (!ok) throw new AssertionError(label);
    }

    private static AudioDeviceInfo device(int id, int type, boolean input) {
        return new AudioDeviceInfo(id, type, input);
    }

    public static void main(String[] args) {
        Context context = new Context();
        AudioManager audio = context.getSystemService(AudioManager.class);
        AudioDeviceInfo builtIn = device(1, AudioDeviceInfo.TYPE_BUILTIN_MIC, true);
        AudioDeviceInfo a2dp = device(2, AudioDeviceInfo.TYPE_BLUETOOTH_A2DP, false);
        AudioDeviceInfo sco = device(3, AudioDeviceInfo.TYPE_BLUETOOTH_SCO, true);
        audio.inputs = new AudioDeviceInfo[]{builtIn};
        AudioRecord record = new AudioRecord();
        record.device = builtIn;
        AtomicInteger stops = new AtomicInteger();
        var capture = VoiceTelemetry.reserveCapture(VoiceTelemetry.VOSK, 1000);
        check(capture != null, "initial lease");
        capture.started();
        var watch = AudioRouteManager.watchCapture(context, capture, record, stops::incrementAndGet);
        Handler.flush();

        audio.outputs = new AudioDeviceInfo[]{a2dp};
        audio.devicesChanged();
        check(stops.get() == 0, "A2DP output alone interrupted the microphone");
        audio.outputs = new AudioDeviceInfo[]{};
        audio.devicesChanged();
        check(stops.get() == 0 && VoiceTelemetry.snapshot().captureCount() == 1, "A2DP output loss");

        audio.inputs = new AudioDeviceInfo[]{builtIn, sco};
        record.device = sco;
        audio.devicesChanged();
        audio.devicesChanged();
        check(stops.get() == 1, "input switch needs exactly one interruption");
        check(VoiceTelemetry.reserveCapture(VoiceTelemetry.WAKE, 1000) == null, "parallel capture");
        watch.close();
        capture.close();
        Handler.flush();

        var next = VoiceTelemetry.reserveCapture(VoiceTelemetry.WAKE, 1000);
        check(next != null, "lease recovered after route switch");
        next.started();
        watch = AudioRouteManager.watchCapture(context, next, record, stops::incrementAndGet);
        Handler.flush();
        audio.mode = AudioManager.MODE_IN_COMMUNICATION;
        Handler.fireDelayed(500);
        Handler.flush();
        check(stops.get() == 2, "mode change found by poll");
        watch.close();
        next.close();
        Handler.flush();

        Build.VERSION.SDK_INT = 30;
        audio.mode = AudioManager.MODE_NORMAL;
        audio.failScoOn = true;
        check(!AudioRouteManager.acquireBluetoothRoute(context), "failed legacy SCO acquisition");
        check(audio.scoStarts == 1 && audio.scoStops == 1, "partial acquisition was not rolled back");
        audio.failScoOn = false;
        check(AudioRouteManager.acquireBluetoothRoute(context), "legacy SCO can be acquired again");
        audio.failScoOff = true;
        AudioRouteManager.releaseBluetoothRoute(context);
        check(audio.scoStarts == 2 && audio.scoStops == 2, "turning off SCO must stop the connection even if the flag fails");
        check(VoiceTelemetry.snapshot().captureCount() == 0, "no leaked microphone");
    }
}
