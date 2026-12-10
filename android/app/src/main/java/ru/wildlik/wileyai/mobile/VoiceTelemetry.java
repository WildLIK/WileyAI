package ru.wildlik.wileyai.mobile;

/** Process-local audio ownership. Reserve before opening a device, release after closing it. */
final class VoiceTelemetry {
    static final int WAKE=1,GIGA=2,VOSK=3,SAMPLE=4,SYSTEM=5,PC=6;
    record Snapshot(boolean wakeRunning, boolean wakeCaptureActive, int captureCount) {}
    private static boolean wakeRunning;
    private static Capture microphone;
    private static Playback playback;
    private static long lastWakeFrames = -1;
    private static long quietUntil;
    private static String focus = "IDLE";
    private static String lastOutputInterruption = "NONE";
    private static Runnable playbackObserver;
    static synchronized void wakeStarted(){wakeRunning=true;}
    static synchronized void wakeStopped(){wakeRunning=false;}
    static synchronized Capture reserveCapture(int owner,long now) {
        if (microphone != null || playback != null || captureDelay(now) > 0) return null;
        lastWakeFrames = -1;
        return microphone = new Capture(owner);
    }
    static synchronized Playback reservePlayback() {
        if (playback != null || (microphone != null && microphone.owner != WAKE)) return null;
        focus = "REQUESTED";
        playback = new Playback();
        playbackChanged();
        return playback;
    }
    static synchronized String playbackStatus() { return focus + " / " + lastOutputInterruption; }
    static synchronized long captureDelay(long now) { return Math.max(0,quietUntil - now); }
    static synchronized boolean playbackPending() { return playback != null; }
    static synchronized void observePlayback(Runnable observer) { playbackObserver = observer; }
    private static void playbackChanged() { if (playbackObserver != null) playbackObserver.run(); }
    static synchronized boolean captureReserved() { return microphone != null; }
    static synchronized String micOwner() {
        if (microphone == null) return "NONE";
        return switch (microphone.owner) {
            case WAKE -> "WAKE";
            case GIGA -> "GIGAAM";
            case VOSK -> "VOSK";
            case SAMPLE -> "SAMPLE_OR_DIAGNOSTICS";
            case SYSTEM -> "ANDROID_ASR";
            case PC -> "PC_ASR";
            default -> "UNKNOWN";
        };
    }
    static synchronized boolean wakeFramesRecent(long now) {
        return microphone != null && microphone.owner == WAKE && microphone.started
                && lastWakeFrames >= 0 && now - lastWakeFrames <= 2500;
    }
    static synchronized int ownerMask() {
        return microphone != null && microphone.started && microphone.owner <= SAMPLE ? 1 << microphone.owner : 0;
    }
    static synchronized Snapshot snapshot(){return new Snapshot(wakeRunning,(ownerMask() & (1 << WAKE)) != 0,ownerMask() != 0 ? 1 : 0);}
    static final class Capture implements AutoCloseable {
        private final int owner;
        private boolean started;
        private Capture(int owner){this.owner=owner;}
        boolean current(){synchronized(VoiceTelemetry.class){return microphone==this;}}
        void started(){synchronized(VoiceTelemetry.class){if(microphone==this)started=true;}}
        void wakeFrames(long now){synchronized(VoiceTelemetry.class){if(microphone==this&&owner==WAKE)lastWakeFrames=now;}}
        @Override public void close(){synchronized(VoiceTelemetry.class){if(microphone==this)microphone=null;}}
    }
    static final class Playback {
        boolean canStart(){synchronized(VoiceTelemetry.class){return playback==this&&microphone==null;}}
        void granted(){synchronized(VoiceTelemetry.class){if(playback==this)focus="GRANTED";}}
        void interrupted(String reason){
            synchronized(VoiceTelemetry.class){if(playback==this)lastOutputInterruption=reason;}
        }
        void close(long now,long tailMillis){
            synchronized(VoiceTelemetry.class){
                if(playback!=this)return;
                playback=null;
                focus="IDLE";
                quietUntil=Math.max(quietUntil,now+tailMillis);
                playbackChanged();
            }
        }
    }
    private VoiceTelemetry(){}
}
