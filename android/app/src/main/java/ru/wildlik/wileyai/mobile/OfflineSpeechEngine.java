package ru.wildlik.wileyai.mobile;

import android.Manifest;
import android.app.ActivityManager;
import android.content.Context;
import android.content.pm.PackageManager;
import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.MediaRecorder;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import org.json.JSONObject;
import org.vosk.Model;
import org.vosk.Recognizer;
import java.nio.file.Path;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicBoolean;

/** One bounded 15-second local microphone session, shared by chat and system assistant. */
final class OfflineSpeechEngine {
    interface Listener {
        default void level(float value) {}
        default boolean wantsSpectrum() { return false; }
        default void spectrum(float[] bands) {}
        default void ready(Runnable startMicrophone) { startMicrophone.run(); }
        default void speechEnded(long elapsedRealtime) {}
        default void gigaStage(GigaAmSpeechEngine.Stage stage,long value) {}
        default void captureEvent(DiagnosticJournal.Event event,long value) {}
        void state(String message);
        void partial(String text);
        void result(String text);
        void error(String message);
        void finished();
    }
    private final Context context;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private final AtomicBoolean busy = new AtomicBoolean();
    private volatile boolean cancelled, finishing, closed;
    private volatile int session;
    private volatile AudioRecord audio;
    private volatile PcmHandoff externalAudio;
    OfflineSpeechEngine(Context context) { this.context = context.getApplicationContext(); }
    boolean busy() { return busy.get(); }
    private void post(int ticket, Runnable callback) { main.post(() -> { if (!closed && !cancelled && ticket == session) callback.run(); }); }
    void start(Path path, Listener listener) {
        start(path,listener,15000);
    }
    void start(Path path, Listener listener,int timeoutMillis) {
        start(path, listener, timeoutMillis, null);
    }
    void startFromPcm(Path path, Listener listener,int timeoutMillis,PcmHandoff source) {
        if (source == null || !source.isActive()) throw new IllegalArgumentException("PCM source must be active");
        start(path, listener, timeoutMillis, source);
    }
    private void start(Path path, Listener listener,int timeoutMillis,PcmHandoff source) {
        if (closed || !busy.compareAndSet(false, true)) { if(source!=null)source.close();return; }
        cancelled = false; finishing = false; final int ticket = ++session;
        externalAudio = source;
        worker.execute(() -> {
            StringBuilder text = new StringBuilder();
            String[] recognized = {null};
            AudioRouteManager.EffectsSession effects = null;
            VoiceTelemetry.Capture capture = null;
            AudioRouteManager.Watch captureWatch = null;
            long frames=0,samples=0,firstPcm=0;
            double energy=0, backgroundEnergy=0;
            long backgroundSamples=0;
            int end=0;
            try {
                if (context.checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) throw new SecurityException();
                ActivityManager.MemoryInfo memory = new ActivityManager.MemoryInfo(); ((ActivityManager)context.getSystemService(Context.ACTIVITY_SERVICE)).getMemoryInfo(memory);
                if (memory.lowMemory || memory.availMem < 192L * 1024 * 1024) { end=5;post(ticket, () -> listener.error("Сейчас не хватает свободной памяти для распознавания. Закройте тяжёлые приложения и повторите.")); return; }
                post(ticket, () -> listener.state("Загружаю русский распознаватель…"));
                org.vosk.LibVosk.setLogLevel(org.vosk.LogLevel.WARNINGS);
                try (SpeechRuntime.Lease weights = SpeechRuntime.acquire(path); Recognizer recognizer = new Recognizer(weights.model(), 16000)) {
                    if (cancelled) return;
                    if (finishing) { recognized[0] = ""; return; }
                    if(source==null){
                    // A standalone manual request has no preceding microphone stream.
                    java.util.concurrent.CountDownLatch ready = new java.util.concurrent.CountDownLatch(1);
                    post(ticket, () -> listener.ready(ready::countDown));
                    long deadline = SystemClock.elapsedRealtime() + 10000;
                    while (!cancelled && !finishing && !ready.await(50, java.util.concurrent.TimeUnit.MILLISECONDS)) {
                        if (SystemClock.elapsedRealtime() >= deadline) throw new IllegalStateException("Сигнал готовности не завершён");
                    }
                    if (cancelled) return;
                    if (finishing) { recognized[0] = ""; return; }
                    int minimum = AudioRecord.getMinBufferSize(16000, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT);
                    if (minimum <= 0) throw new IllegalStateException("Аудиоформат недоступен");
                    if (AudioRouteManager.microphoneUnavailable(context)
                            || (capture=VoiceTelemetry.reserveCapture(VoiceTelemetry.VOSK,SystemClock.elapsedRealtime()))==null) {
                        end=5;
                        post(ticket, () -> listener.error("Микрофон занят или звук ещё воспроизводится."));
                        return;
                    }
                    if (cancelled) return;
                    int input=AudioRouteManager.commandAudioSource(context);
                    audio = new AudioRecord(input, 16000, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, Math.max(minimum * 2, 8192));
                    if (audio.getState() != AudioRecord.STATE_INITIALIZED) throw new IllegalStateException("Микрофон недоступен");
                    effects = AudioRouteManager.attachEffects(context, audio, true);
                    listener.captureEvent(DiagnosticJournal.Event.TURN_MIC_SOURCE,input);
                    listener.captureEvent(DiagnosticJournal.Event.TURN_AUDIO_EFFECTS,(effects.aecAttached?1:0)|(effects.nsAttached?2:0));
                    audio.startRecording();
                    if (audio.getRecordingState() != AudioRecord.RECORDSTATE_RECORDING) throw new IllegalStateException("Микрофон занят");
                    capture.started();
                    captureWatch=AudioRouteManager.watchCapture(context,capture,audio,()->{
                        if (ticket == session && busy.get() && !cancelled) {
                            listener.error("Распознавание прервано из-за звонка или смены микрофона.");
                            cancel();
                        }
                    });
                    DiagnosticLog.event(DiagnosticJournal.Event.AUDIO_RECORD_COUNT,VoiceTelemetry.snapshot().captureCount());
                    }
                    post(ticket, () -> listener.state("Говорите сейчас"));
                    VoiceSpectrum spectrum = listener.wantsSpectrum() ? new VoiceSpectrum() : null; NeonWaveMath.LevelNormalizer visualLevel = new NeonWaveMath.LevelNormalizer();
                    short[] buffer = new short[2048]; long began = SystemClock.elapsedRealtime(), lastPartial = 0, lastLevel=0;
                    boolean wordObserved=false;
                    while (!cancelled && !finishing && SystemClock.elapsedRealtime() - began < Math.max(2000,Math.min(60000,timeoutMillis))) {
                        int n;
                        try { n = source==null?audio.read(buffer, 0, buffer.length):source.read(buffer,100); }
                        catch (IllegalStateException error) { if (finishing || cancelled) break; throw error; }
                        if(source!=null && n==0)continue;
                        if (n <= 0) { if (finishing || cancelled) break; throw new IllegalStateException("Не удалось получить звук микрофона"); }
                        long now=SystemClock.elapsedRealtime();
                        if(frames++==0){firstPcm=now;timestamp(listener,DiagnosticJournal.Event.TURN_PCM_FIRST_MS,now);}
                        samples+=n;
                        double sum=0;
                        for(int i=0;i<n;i++)sum+=(double)buffer[i]*buffer[i];
                        energy+=sum;
                        if(!wordObserved){backgroundEnergy+=sum;backgroundSamples+=n;}
                        if(now-lastLevel>=150){lastLevel=now;float level=visualLevel.observe(Math.sqrt(sum/n));float[] bands=spectrum==null?null:spectrum.analyze(buffer,n);post(ticket,()->{listener.level(level);if(bands!=null)listener.spectrum(bands);});}
                        if (recognizer.acceptWaveForm(buffer, n)) {
                            String value = new JSONObject(recognizer.getResult()).optString("text").trim();
                            if (!value.isEmpty()) {
                                if(!wordObserved)timestamp(listener,DiagnosticJournal.Event.TURN_STT_FIRST_WORD_MS,now);
                                text.append(value);end=1;break;
                            }
                        } else if (SystemClock.elapsedRealtime() - lastPartial > 250) {
                            String partial = new JSONObject(recognizer.getPartialResult()).optString("partial"); lastPartial = SystemClock.elapsedRealtime();
                            if (!partial.isEmpty()) {
                                if(!wordObserved)timestamp(listener,DiagnosticJournal.Event.TURN_STT_FIRST_WORD_MS,now);
                                wordObserved=true;
                                post(ticket, () -> listener.partial(partial));
                            }
                        }
                    }
                    if (!cancelled) {
                        long endpoint=SystemClock.elapsedRealtime();
                        post(ticket,()->listener.speechEnded(endpoint));
                        if(text.length()==0)text.append(new JSONObject(recognizer.getFinalResult()).optString("text"));
                    }
                }
                if (!cancelled) recognized[0] = text.toString().trim();
            } catch (SecurityException error) { end=5;post(ticket, () -> listener.error("Разрешите микрофон для локального распознавания")); }
            catch (OutOfMemoryError error) { end=5;post(ticket, () -> listener.error("Не хватило оперативной памяти. Речевая модель выгружена.")); }
            catch (LinkageError error) { end=5;post(ticket, () -> listener.error("Нативный движок Vosk несовместим с этим устройством")); }
            catch (Exception error) { end=5;post(ticket, () -> listener.error("Не удалось распознать речь. Проверьте микрофон и повторите установку комплекта, если ошибка сохраняется.")); }
            finally {
                if (captureWatch != null) captureWatch.close();
                if (effects != null) effects.close();
                AudioRecord recorder = audio; audio = null;
                if (recorder != null) { try { recorder.stop(); } catch (IllegalStateException ignored) {} recorder.release(); }
                if(capture!=null){capture.close();DiagnosticLog.event(DiagnosticJournal.Event.AUDIO_RECORD_COUNT,VoiceTelemetry.snapshot().captureCount());}
                if(source!=null){
                    source.close();
                    var stats=source.stats();
                    listener.captureEvent(DiagnosticJournal.Event.PCM_DELIVERED_SAMPLES,stats.deliveredSamples());
                    listener.captureEvent(DiagnosticJournal.Event.PCM_ACCEPTED_SAMPLES,stats.acceptedSamples());
                    listener.captureEvent(DiagnosticJournal.Event.PCM_OVERFLOW_SAMPLES,stats.overflowSamples());
                    listener.captureEvent(DiagnosticJournal.Event.PCM_DISCARDED_SAMPLES,stats.discardedSamples());
                }
                if (externalAudio==source) externalAudio=null;
                listener.captureEvent(DiagnosticJournal.Event.TURN_PCM_BLOCKS,frames);
                listener.captureEvent(DiagnosticJournal.Event.TURN_PCM_SAMPLES,samples);
                listener.captureEvent(DiagnosticJournal.Event.TURN_CAPTURE_MS,firstPcm==0?0:SystemClock.elapsedRealtime()-firstPcm);
                listener.captureEvent(DiagnosticJournal.Event.TURN_RMS,Math.round(Math.sqrt(energy/Math.max(1,samples))));
                listener.captureEvent(DiagnosticJournal.Event.TURN_BACKGROUND_RMS,backgroundSamples==0?-1:Math.round(Math.sqrt(backgroundEnergy/backgroundSamples)));
                listener.captureEvent(DiagnosticJournal.Event.TURN_STT_END_REASON,cancelled?4:end!=0?end:finishing?3:2);
                busy.set(false);
                if (recognized[0] != null) { String result = recognized[0]; post(ticket, () -> listener.result(result)); }
                main.post(() -> { if (!closed && ticket == session) listener.finished(); });
            }
        });
    }
    private static void timestamp(Listener listener,DiagnosticJournal.Event event,long stamp){listener.captureEvent(event,stamp);}
    void finish() { finishing = true; stopMicrophone(); }
    void cancel() { cancelled = true;PcmHandoff source=externalAudio;if(source!=null)source.close();stopMicrophone(); }
    private void stopMicrophone() { AudioRecord recorder = audio; if (recorder != null) { try { recorder.stop(); } catch (IllegalStateException ignored) {} } }
    void close() { closed = true; cancel(); worker.shutdown(); }
}
