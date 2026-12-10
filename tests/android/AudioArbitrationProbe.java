package ru.wildlik.wileyai.mobile;

public final class AudioArbitrationProbe {
    private static void check(boolean condition) {
        if (!condition) throw new AssertionError("audio ownership invariant");
    }

    public static void main(String[] args) {
        VoiceTelemetry.Capture wake = VoiceTelemetry.reserveCapture(VoiceTelemetry.WAKE, 1000);
        check(wake != null);
        check(VoiceTelemetry.reserveCapture(VoiceTelemetry.GIGA, 1000) == null);
        wake.started();
        check(VoiceTelemetry.snapshot().captureCount() == 1);
        VoiceTelemetry.Playback output = VoiceTelemetry.reservePlayback();
        check(output != null && !output.canStart());
        check(VoiceTelemetry.reservePlayback() == null);
        wake.close();
        check(output.canStart());
        check(VoiceTelemetry.reserveCapture(VoiceTelemetry.VOSK, 1000) == null);
        output.close(1200, 400);
        check(VoiceTelemetry.captureDelay(1200) == 400);
        check(VoiceTelemetry.reserveCapture(VoiceTelemetry.GIGA, 1599) == null);
        VoiceTelemetry.Capture speech = VoiceTelemetry.reserveCapture(VoiceTelemetry.GIGA, 1600);
        check(speech != null);
        check(VoiceTelemetry.reservePlayback() == null);
        wake.close();
        check(VoiceTelemetry.reserveCapture(VoiceTelemetry.SAMPLE, 1600) == null);
        speech.close();
        VoiceTelemetry.Playback current = VoiceTelemetry.reservePlayback();
        check(current != null);
        output.close(1800, 400);
        check(!output.canStart() && current.canStart());
        current.granted();
        output.interrupted("STALE");
        check(VoiceTelemetry.playbackStatus().equals("GRANTED / NONE"));
        current.interrupted("FOCUS_LOSS");
        current.close(1800, 0);
        check(VoiceTelemetry.playbackStatus().equals("IDLE / FOCUS_LOSS"));
        check(VoiceTelemetry.captureDelay(1800) == 0);
    }
}
