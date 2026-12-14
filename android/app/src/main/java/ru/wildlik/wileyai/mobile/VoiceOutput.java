package ru.wildlik.wileyai.mobile;

import android.content.Context;
import android.media.AudioAttributes;
import android.media.AudioFocusRequest;
import android.media.AudioManager;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.util.Log;
import java.util.Arrays;
import java.util.function.Consumer;

/** One short-lived focus request per utterance or preview. Callbacks belong to that request only. */
final class VoiceOutput implements AutoCloseable {
    private static final String TAG = "WileyAudio";
    static final AudioAttributes SPEECH = new AudioAttributes.Builder()
            .setUsage(AudioAttributes.USAGE_ASSISTANT)
            .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build();
    private final Context context;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final AudioManager audio;
    private final String kind;
    private final Runnable play;
    private final Consumer<String> interrupted;
    private final Runnable startTimeout = () -> interrupt("MIC_RELEASE_TIMEOUT");
    private final Runnable playbackTimeout = () -> interrupt("PLAYBACK_TIMEOUT");
    private VoiceTelemetry.Playback lease;
    private AudioFocusRequest request;
    private AudioRouteManager.Watch watcher;
    private boolean closed, startAttempted, started;
    private long tailMillis;

    private VoiceOutput(Context context, String kind, Runnable play, Consumer<String> interrupted) {
        this.context = context.getApplicationContext();
        audio = context.getSystemService(AudioManager.class);
        this.kind = kind;
        this.play = play;
        this.interrupted = interrupted;
    }

    static VoiceOutput request(Context context, String kind, Runnable play, Consumer<String> interrupted) {
        VoiceOutput output = new VoiceOutput(context, kind, play, interrupted);
        output.main.post(output::reserve);
        return output;
    }

    private void reserve() {
        if (closed) return;
        if(!audioAvailable("CALL_OR_AUDIO_UNAVAILABLE"))return;
        lease = VoiceTelemetry.reservePlayback();
        if (lease == null) { interrupt("AUDIO_BUSY"); return; }
        main.postDelayed(startTimeout, 3000);
        HandsFreeService.pauseWakeForPlayback(this::start);
    }

    private void start() {
        if (closed || startAttempted) return;
        startAttempted = true;
        main.removeCallbacks(startTimeout);
        if (!lease.canStart()) { interrupt("MIC_BUSY"); return; }
        if(!audioAvailable("CALL"))return;
        int focus;
        try {
            // Ask the current player to pause for the utterance. MAY_DUCK lets
            // Android lower its volume without notifying either player.
            request = new AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
                    .setAudioAttributes(SPEECH)
                    .setWillPauseWhenDucked(true)
                    .setOnAudioFocusChangeListener(this::focusChanged, main).build();
            focus = audio.requestAudioFocus(request);
        } catch (RuntimeException unavailable) {
            interrupt("FOCUS_DENIED");
            return;
        }
        if (focus != AudioManager.AUDIOFOCUS_REQUEST_GRANTED) {
            interrupt("FOCUS_DENIED");
            return;
        }
        lease.granted();
        try {
            int[] routes = AudioRouteManager.outputTopology(context);
            tailMillis = AudioRouteManager.hasBluetoothOutput(audio) ? 650 : 400;
            watcher = new AudioRouteManager.Watch(context, () -> checkRoute(routes));
        } catch (RuntimeException unavailable) {
            interrupt("ROUTE_UNAVAILABLE");
            return;
        }
        started = true;
        main.postDelayed(playbackTimeout, 120000);
        Log.i(TAG, "output=" + kind + " focus=GRANTED tail_ms=" + tailMillis);
        try { play.run(); }
        catch (RuntimeException failed) { interrupt("PLAYBACK_ERROR"); }
    }

    private boolean audioAvailable(String busy){
        boolean available;
        try{available=audio!=null&&!AudioRouteManager.othersNeedMic(context);}
        catch(RuntimeException unavailable){interrupt("ROUTE_UNAVAILABLE");return false;}
        if(!available)interrupt(busy);
        return available;
    }

    private void checkRoute(int[] routes) {
        String changed;
        try {
            changed=AudioRouteManager.othersNeedMic(context)?"CALL"
                :Arrays.equals(routes,AudioRouteManager.outputTopology(context))?null:"ROUTE_CHANGED";
        } catch(RuntimeException unavailable) { changed="ROUTE_UNAVAILABLE"; }
        if(changed!=null)interrupt(changed);
    }

    private void focusChanged(int change) {
        if (closed) return;
        switch (change) {
            case AudioManager.AUDIOFOCUS_LOSS -> interrupt("FOCUS_LOSS");
            case AudioManager.AUDIOFOCUS_LOSS_TRANSIENT -> interrupt("FOCUS_LOSS_TRANSIENT");
            case AudioManager.AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK -> interrupt("FOCUS_DUCK");
            case AudioManager.AUDIOFOCUS_GAIN -> Log.i(TAG, "output=" + kind + " focus=GAIN");
            default -> {}
        }
    }

    private void interrupt(String reason) {
        if (closed) return;
        if (lease != null) lease.interrupted(reason);
        Log.i(TAG, "output=" + kind + " paused=" + reason);
        try { interrupted.accept(reason); }
        finally { close(); }
    }

    @Override public void close() {
        if (closed) return;
        closed = true;
        main.removeCallbacks(startTimeout);
        main.removeCallbacks(playbackTimeout);
        if (watcher != null) try { watcher.close(); }
        catch (RuntimeException ignored) { Log.i(TAG, "output="+kind+" route_watch_release_failed"); }
        if (request != null) {
            try { audio.abandonAudioFocusRequest(request); }
            catch (RuntimeException ignored) {}
        }
        if (lease != null) lease.close(SystemClock.elapsedRealtime(), started ? tailMillis : 0);
        Log.i(TAG, "output=" + kind + " focus=RELEASED");
    }
}
