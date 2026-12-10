package ru.wildlik.wileyai.playbackprobe;

import android.app.Activity;
import android.content.Intent;
import android.media.AudioAttributes;
import android.media.AudioFormat;
import android.media.AudioManager;
import android.media.AudioPlaybackConfiguration;
import android.media.AudioTrack;
import android.media.session.MediaSession;
import android.media.session.PlaybackState;
import android.os.Bundle;
import android.os.Debug;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.util.Log;
import android.widget.TextView;
import java.util.List;

/** Bounded, local fixture. No network, microphone, focus requests or device settings. */
public final class PlaybackProbe extends Activity {
    private static final String TAG = "WileyPlaybackProbe";
    private static final int[] PERIODS = {1000, 2000, 4000, 8000};
    private final Handler handler = new Handler(Looper.getMainLooper());
    private AudioManager audio;
    private AudioTrack track;
    private MediaSession session;
    private AudioManager.AudioPlaybackCallback callback;
    private boolean playing, callbackPlaying;
    private long edge;
    private long end;

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        audio = getSystemService(AudioManager.class);
        TextView view = new TextView(this);
        view.setText("WileyAI Playback Probe");
        setContentView(view);
        begin(getIntent());
    }

    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        begin(intent);
    }

    private void begin(Intent intent) {
        stop();
        String mode = intent.getStringExtra("mode");
        if ("stop".equals(mode)) { finish(); return; }
        String usageName = intent.getStringExtra("usage");
        int usage = usageName == null ? AudioAttributes.USAGE_MEDIA : switch (usageName) {
            case "game" -> AudioAttributes.USAGE_GAME;
            case "notification" -> AudioAttributes.USAGE_NOTIFICATION;
            case "call" -> AudioAttributes.USAGE_VOICE_COMMUNICATION;
            case "assistant" -> AudioAttributes.USAGE_ASSISTANT;
            default -> AudioAttributes.USAGE_MEDIA;
        };
        AudioAttributes attributes = new AudioAttributes.Builder().setUsage(usage)
                .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC).build();
        short[] tone = new short[16000];
        for (int i = 0; i < tone.length; i++) tone[i] = (short)(512 * Math.sin(2 * Math.PI * 330 * i / tone.length));
        track = new AudioTrack.Builder().setAudioAttributes(attributes)
                .setAudioFormat(new AudioFormat.Builder().setSampleRate(16000)
                        .setEncoding(AudioFormat.ENCODING_PCM_16BIT).setChannelMask(AudioFormat.CHANNEL_OUT_MONO).build())
                .setTransferMode(AudioTrack.MODE_STATIC).setBufferSizeInBytes(tone.length * 2).build();
        track.write(tone, 0, tone.length);
        track.setLoopPoints(0, tone.length, -1);
        if (intent.getBooleanExtra("session", false)) {
            session = new MediaSession(this, "WileyAI QA");
            session.setActive(true);
        }
        if ("bench".equals(mode)) { benchmark(); return; }
        int delay = Math.max(0, Math.min(10000, intent.getIntExtra("delay", 4000)));
        int duration = Math.max(250, Math.min(30000, intent.getIntExtra("duration", 9000)));
        handler.postDelayed(() -> setPlaying(true), delay);
        handler.postDelayed(() -> {setPlaying(false);stop();finish();}, delay + duration);
    }

    private void benchmark() {
        if (audio.isMusicActive()) {Log.w(TAG, "bench_blocked_other_playback");stop();finish();return;}
        callback = new AudioManager.AudioPlaybackCallback() {
            @Override public void onPlaybackConfigChanged(List<AudioPlaybackConfiguration> configurations) {
                boolean value = configurations.stream().anyMatch(config ->
                        config.getAudioAttributes().getUsage() == AudioAttributes.USAGE_MEDIA);
                if (callbackPlaying == value) return;
                callbackPlaying = value;
                Log.i(TAG, "callback_edge value=" + value + " delay_ms=" + (SystemClock.elapsedRealtime()-edge));
            }
        };
        audio.registerAudioPlaybackCallback(callback, handler);
        end = SystemClock.elapsedRealtime() + 81000;
        for (int period : PERIODS) handler.post(new Poll(period));
        int[] starts = {3151, 23897, 46133, 66593};
        for (int start : starts) {
            handler.postDelayed(() -> setPlaying(true), start);
            handler.postDelayed(() -> setPlaying(false), start + 9500);
        }
        handler.postDelayed(() -> {Log.i(TAG,"bench_done");stop();finish();}, 89000);
    }

    private final class Poll implements Runnable {
        final int period;
        int samples;
        long cpuNs, wallNs;
        boolean last;
        Poll(int period) {this.period=period;}
        @Override public void run() {
            long wall = SystemClock.elapsedRealtimeNanos(), cpu = Debug.threadCpuTimeNanos();
            boolean value = audio.isMusicActive();
            cpuNs += Debug.threadCpuTimeNanos()-cpu;
            wallNs += SystemClock.elapsedRealtimeNanos()-wall;
            samples++;
            if (value != last) {
                last = value;
                Log.i(TAG,"poll_edge interval="+period+" value="+value+" delay_ms="+(SystemClock.elapsedRealtime()-edge));
            }
            if (SystemClock.elapsedRealtime()+period <= end) handler.postDelayed(this,period);
            else Log.i(TAG,"poll_total interval="+period+" reads="+samples+" cpu_us="+cpuNs/1000+" wall_us="+wallNs/1000);
        }
    }

    private void setPlaying(boolean on) {
        if (track == null || playing == on) return;
        playing = on;
        edge = SystemClock.elapsedRealtime();
        if (on) track.play(); else track.pause();
        if (session != null) session.setPlaybackState(new PlaybackState.Builder()
                .setState(on ? PlaybackState.STATE_PLAYING : PlaybackState.STATE_PAUSED, 0, on ? 1 : 0)
                .setActions(PlaybackState.ACTION_PLAY_PAUSE).build());
        Log.i(TAG,"track value="+on+" at="+edge+" session="+(session!=null));
    }

    private void stop() {
        handler.removeCallbacksAndMessages(null);
        if (callback != null) {audio.unregisterAudioPlaybackCallback(callback);callback=null;}
        if (track != null) {track.release();track=null;}
        if (session != null) {session.release();session=null;}
        playing=false;
        callbackPlaying=false;
    }

    @Override protected void onDestroy() {stop();super.onDestroy();}
}
