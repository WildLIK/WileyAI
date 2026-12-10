package ru.wildlik.wileyai.mobile;

import android.content.Context;
import android.media.AudioAttributes;
import android.media.AudioManager;
import android.media.AudioPlaybackConfiguration;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.util.Log;
import java.util.List;

/** Reads anonymous Android playback evidence only while the media snapshot has a consumer. */
final class MediaPlaybackMonitor implements AutoCloseable {
    private static final int DEBOUNCE_MS = 180;
    private static final int RECHECK_MS = 4000;
    private static final int MAX_AGE_MS = 2 * RECHECK_MS;
    record Reading(MediaPlayback.Signal signal, boolean accessible) {}
    private final Handler main = new Handler(Looper.getMainLooper());
    private final Context context;
    private final AudioManager audio;
    private final Runnable changed;
    private final Runnable coalesced = this::refresh;
    private final Runnable fallback = () -> { this.fallbackReads++; refresh(); };
    private final Runnable output = () -> main.post(this::schedule);
    private final AudioManager.AudioPlaybackCallback callback = new AudioManager.AudioPlaybackCallback() {
        @Override public void onPlaybackConfigChanged(List<AudioPlaybackConfiguration> ignored) {
            callbacks++;
            schedule();
        }
    };
    private boolean registered, closed, pending, stale;
    private int reads, callbacks, fallbackReads;
    private long observedAt = -1;
    private Reading reading = new Reading(MediaPlayback.Signal.UNCERTAIN, false);

    MediaPlaybackMonitor(Context context, Runnable changed) {
        this.context = context.getApplicationContext();
        this.changed = changed;
        audio = this.context.getSystemService(AudioManager.class);
    }

    void start() {
        if (audio != null) {
            try {
                audio.registerAudioPlaybackCallback(callback, main);
                registered = true;
            } catch (RuntimeException unavailable) {
                Log.i("WileyPlayback", "callback_unavailable");
            }
        }
        VoiceTelemetry.observePlayback(output);
        refresh(false);
    }

    void schedule() {
        if (closed || pending) return;
        pending = true;
        main.postDelayed(coalesced, DEBOUNCE_MS);
    }

    private void refresh() { refresh(true); }

    private void refresh(boolean notify) {
        if (closed) return;
        pending = false;
        main.removeCallbacks(coalesced);
        main.removeCallbacks(fallback);
        reads++;
        long now = SystemClock.elapsedRealtime();
        Reading next = read(context, audio);
        if (next.accessible) observedAt = now;
        boolean expired = observedAt >= 0 && now - observedAt >= MAX_AGE_MS;
        reading = next;
        stale = expired;
        if (notify) changed.run();
        if (closed) return;
        long tail = VoiceTelemetry.captureDelay(now);
        if (tail > 0) main.postDelayed(fallback, tail + DEBOUNCE_MS);
        else if (!registered || !next.accessible || next.signal == MediaPlayback.Signal.ACTIVE)
            main.postDelayed(fallback, RECHECK_MS);
    }

    MediaPlayback.Signal signal() { return reading.signal; }
    boolean stale() { return stale; }

    static Reading read(Context context) { return read(context, context.getSystemService(AudioManager.class)); }

    private static Reading read(Context context, AudioManager audio) {
        if (audio == null) return new Reading(MediaPlayback.Signal.UNCERTAIN, false);
        long now = SystemClock.elapsedRealtime();
        boolean own = VoiceTelemetry.playbackPending() || VoiceTelemetry.captureDelay(now) > 0;
        boolean call = AudioRouteManager.othersNeedMic(context);
        Boolean music = null;
        List<AudioPlaybackConfiguration> configurations = null;
        try { music = audio.isMusicActive(); } catch (RuntimeException unavailable) {}
        try { configurations = audio.getActivePlaybackConfigurations(); } catch (RuntimeException unavailable) {}
        int media = 0;
        if (configurations != null) for (var configuration : configurations) {
            AudioAttributes attributes = configuration.getAudioAttributes();
            int usage = attributes.getUsage(), content = attributes.getContentType();
            // Some system voices use USAGE_MEDIA. While our voice is playing, a media
            // configuration with unspecified or speech content cannot identify a second player.
            if (usage == AudioAttributes.USAGE_GAME || usage == AudioAttributes.USAGE_MEDIA
                    && ((!own && !call) || content == AudioAttributes.CONTENT_TYPE_MUSIC
                    || content == AudioAttributes.CONTENT_TYPE_MOVIE)) media++;
        }
        var signal = MediaPlayback.signal(music, configurations != null,
                configurations == null ? 0 : configurations.size(), media, own, call);
        return new Reading(signal, music != null || configurations != null);
    }

    @Override public void close() {
        closed = true;
        VoiceTelemetry.observePlayback(null);
        main.removeCallbacks(coalesced);
        main.removeCallbacks(fallback);
        if (registered) {
            try { audio.unregisterAudioPlaybackCallback(callback); } catch (RuntimeException unavailable) {}
        }
        Log.i("WileyPlayback", "monitor_stop reads=" + reads + " callbacks=" + callbacks
                + " timed_checks=" + fallbackReads);
    }
}
