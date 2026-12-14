package ru.wildlik.wileyai.mobile;

import android.content.Context;
import android.media.AudioManager;
import android.os.Handler;
import android.os.SystemClock;
import java.util.ArrayList;
import java.util.List;

public final class VoiceFocusProbe {
    private static void check(boolean condition) {
        if (!condition) throw new AssertionError("voice focus invariant");
    }

    public static void main(String[] args) {
        Context context = new Context();
        AudioManager audio = context.getSystemService(AudioManager.class);
        List<String> events = new ArrayList<>();
        audio.result = AudioManager.AUDIOFOCUS_REQUEST_FAILED;
        VoiceOutput.request(context, "TEST", () -> events.add("PLAY"), events::add);
        Handler.flush();
        check(events.equals(List.of("FOCUS_DENIED")));
        check(!VoiceTelemetry.playbackPending() && VoiceTelemetry.captureDelay(SystemClock.elapsedRealtime()) == 0);
        var denied = audio.listener;
        audio.result = AudioManager.AUDIOFOCUS_REQUEST_GRANTED;
        VoiceOutput.request(context, "TEST", () -> events.add("PLAY"), events::add);
        Handler.flush();
        denied.onAudioFocusChange(AudioManager.AUDIOFOCUS_LOSS);
        if (audio.focusMode != AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
            throw new AssertionError("Assistant response must request transient focus without automatic ducking");
        check(events.equals(List.of("FOCUS_DENIED", "PLAY")));
        check(VoiceTelemetry.playbackPending());
        var granted = audio.listener;
        granted.onAudioFocusChange(AudioManager.AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK);
        check(events.equals(List.of("FOCUS_DENIED", "PLAY", "FOCUS_DUCK")));
        check(!VoiceTelemetry.playbackPending() && VoiceTelemetry.captureDelay(SystemClock.elapsedRealtime()) == 400);
        granted.onAudioFocusChange(AudioManager.AUDIOFOCUS_GAIN);
        check(events.size() == 3);

        AudioRouteManager.call = true;
        VoiceOutput.request(context, "TEST", () -> events.add("BAD_PLAY"), events::add);
        Handler.flush();
        check(events.get(3).equals("CALL_OR_AUDIO_UNAVAILABLE"));
        AudioRouteManager.call = false;
        AudioRouteManager.bluetooth = true;
        VoiceOutput.request(context, "TEST", () -> events.add("BT_PLAY"), events::add);
        Handler.flush();
        check(events.get(4).equals("BT_PLAY"));
        AudioRouteManager.route = 8;
        AudioRouteManager.watcher.fire();
        check(events.get(5).equals("ROUTE_CHANGED"));
        check(!VoiceTelemetry.playbackPending() && VoiceTelemetry.captureDelay(SystemClock.elapsedRealtime()) == 650);

        HandsFreeService.deferWakeRelease = true;
        VoiceOutput old = VoiceOutput.request(context, "TEST", () -> events.add("BAD_LATE"), events::add);
        Handler.flush();
        old.close();
        HandsFreeService.release.run();
        check(events.size() == 6);

        int before=audio.focusRequests;
        VoiceOutput doubleCallback = VoiceOutput.request(context, "TEST", () -> events.add("PLAY_ONCE"), events::add);
        Handler.flush();
        HandsFreeService.release.run();
        HandsFreeService.release.run();
        check(audio.focusRequests==before+1 && events.size()==7);
        int beforeCancel = audio.abandons;
        var cancelled = audio.listener;
        doubleCallback.close();
        doubleCallback.close();
        cancelled.onAudioFocusChange(AudioManager.AUDIOFOCUS_GAIN);
        check(audio.abandons == beforeCancel + 1 && events.size() == 7);
        check(!VoiceTelemetry.playbackPending() && VoiceTelemetry.captureDelay(SystemClock.elapsedRealtime()) == 650);

        int releases=audio.abandons;
        HandsFreeService.deferWakeRelease=false;
        AudioRouteManager.failTopology=true;
        VoiceOutput.request(context,"TEST",()->events.add("BAD_PLAY"),events::add);
        Handler.flush();
        check(events.get(7).equals("ROUTE_UNAVAILABLE"));
        check(!VoiceTelemetry.playbackPending()&&audio.abandons==releases+1);

        AudioRouteManager.failTopology=false;
        HandsFreeService.deferWakeRelease=true;
        int requests=audio.focusRequests;
        VoiceOutput.request(context,"TEST",()->events.add("BAD_MODE_PLAY"),events::add);
        Handler.flush();
        check(VoiceTelemetry.playbackPending());
        AudioRouteManager.failMode=true;
        HandsFreeService.release.run();
        check(events.get(8).equals("ROUTE_UNAVAILABLE"));
        check(!VoiceTelemetry.playbackPending()&&audio.focusRequests==requests);
    }
}
