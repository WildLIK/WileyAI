package ru.wildlik.wileyai.mobile;

import android.content.Context;
import android.content.SharedPreferences;
import android.os.Handler;
import android.os.Looper;
import android.speech.tts.TextToSpeech;
import android.speech.tts.Voice;
import java.util.*;
import java.util.function.Consumer;

/** Uses only installed voices advertised by Android as offline Russian voices. */
final class LocalVoice {
    enum Stage { PREPARE, SUBMIT, SYNTHESIS, FIRST_AUDIO, PLAYING }
    private record Prepared(String requested, long expiresAt) {}
    private record InitCallback(Runnable refresh, boolean refreshOnFailure) {}
    private static final long REUSE_NANOS = java.util.concurrent.TimeUnit.SECONDS.toNanos(15);
    private final Context context;
    private final SharedPreferences preferences;
    private final Consumer<String> error;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final List<InitCallback> waiting = new ArrayList<>();
    private TextToSpeech tts;
    private boolean ready, closed;
    private boolean reportInitFailure;
    private int version;
    private int speechGeneration;
    private String loadedEngine = "", lastUtterance = "";
    private Runnable afterSpeech;
    private String firstUtterance = "";
    private Consumer<Stage> timing;
    private Prepared prepared;
    private VoiceOutput output;
    private Stream streamed;
    private String pendingText = "";
    private int nextOffset;
    private final java.util.concurrent.atomic.AtomicReference<String> awaitingAudio = new java.util.concurrent.atomic.AtomicReference<>();
    LocalVoice(Context context, SharedPreferences preferences, Consumer<String> error) { this.context = context.getApplicationContext(); this.preferences = preferences; this.error = error; }
    void ready(Runnable work) { ensureReady(new InitCallback(work, false), true); }
    void inspect(Runnable work) { ensureReady(new InitCallback(work, true), false); }
    private void ensureReady(InitCallback work, boolean reportFailure) {
        if (closed) return;
        if (ready && !loadedEngine.equals(preferences.getString("offline_engine", ""))) { reload(work, reportFailure); return; }
        if (ready) { work.refresh().run(); return; }
        waiting.add(work);
        reportInitFailure |= reportFailure;
        if (tts != null) return;
        final int ticket = ++version;
        String engine = preferences.getString("offline_engine", "");
        loadedEngine = engine;
        tts = new TextToSpeech(context, status -> main.post(() -> {
            if (closed || ticket != version) return;
            boolean showFailure = reportInitFailure;
            reportInitFailure = false;
            if (status != TextToSpeech.SUCCESS) {
                if (tts != null) tts.shutdown();
                tts = null;
                android.util.Log.w("WileyTts", "init_failed");
                notifyInitialized(false);
                if (showFailure) error.accept(engine.isEmpty() ? "Не удалось запустить системную озвучку. Проверьте TTS-движок в настройках Android." : "Выбранный движок озвучки недоступен. В разделе «Озвучка» нажмите «Системный» или включите выбранный движок в Android.");
                complete();
                return;
            }
            android.util.Log.i("WileyTts", "init_ok");
            tts.setAudioAttributes(VoiceOutput.SPEECH);
            tts.setOnUtteranceProgressListener(new android.speech.tts.UtteranceProgressListener() {
                public void onBeginSynthesis(String id,int sampleRate,int audioFormat,int channels) {
                    main.post(() -> { if (!closed && ticket == version && id.equals(firstUtterance) && timing!=null) timing.accept(Stage.SYNTHESIS); });
                }
                public void onAudioAvailable(String id, byte[] samples) {
                    String expected=awaitingAudio.get();
                    if (samples.length == 0 || !id.equals(expected) || !awaitingAudio.compareAndSet(expected,null)) return;
                    main.post(() -> {
                        if (!closed && ticket == version && id.equals(firstUtterance) && timing!=null) {
                            timing.accept(Stage.FIRST_AUDIO);
                        }
                    });
                }
                public void onStart(String id) { main.post(() -> {
                    if (closed || ticket != version) return;
                    if (id.equals(firstUtterance) && timing!=null) timing.accept(Stage.PLAYING);
                    if (id.equals(lastUtterance)) android.util.Log.i("WileyTts", "utterance_started");
                }); }
                public void onDone(String id) { main.post(() -> {
                    if (closed || ticket != version || !lastUtterance.equals(id)) return;
                    lastUtterance="";
                    android.util.Log.i("WileyTts", "utterance_done");
                    if(streamed!=null)streamed.pump();
                    else if(nextOffset<pendingText.length())submitNext();else complete();
                }); }
                public void onError(String id) { main.post(() -> { if (!closed && ticket == version && id.equals(lastUtterance)) { prepared=null;stopEngine();android.util.Log.w("WileyTts", "utterance_error"); error.accept("Системный TTS-движок не смог озвучить текст. Проверьте установку офлайн-голоса."); complete(); } }); }
                public void onStop(String id, boolean interrupted) { main.post(() -> { if (!closed && ticket == version && id.equals(lastUtterance)) { stopEngine();android.util.Log.i("WileyTts", "utterance_stopped"); complete(); } }); }
            });
            ready = true;
            notifyInitialized(true);
        }), engine.isEmpty() ? null : engine);
    }
    private void notifyInitialized(boolean available) {
        List<InitCallback> callbacks = new ArrayList<>(waiting);
        waiting.clear();
        for (InitCallback callback : callbacks) {
            if (available || callback.refreshOnFailure()) callback.refresh().run();
        }
    }
    String engineLabel() {
        if (!ready) return "Системная озвучка Android";
        String selected = preferences.getString("offline_engine", ""); if (selected.isEmpty()) selected = tts.getDefaultEngine();
        for (TextToSpeech.EngineInfo engine : tts.getEngines()) if (engine.name.equals(selected) && engine.label != null && !engine.label.isEmpty()) return engine.label;
        return "Системная озвучка Android";
    }
    String description() { return preferences.getString("voice_engine_description:" + preferences.getString("offline_engine", ""), ""); }
    List<TextToSpeech.EngineInfo> engines() { return ready ? new ArrayList<>(tts.getEngines()) : new ArrayList<>(); }
    void selectEngine(String name, Runnable changed) { preferences.edit().putString("offline_engine", name).remove("offline_voice").apply(); reload(changed); }
    void reload(Runnable changed) { stop(); reload(new InitCallback(changed, true), false); }
    private void reload(InitCallback changed, boolean reportFailure) {
        version++; prepared=null; waiting.clear(); reportInitFailure=false;
        if (tts != null) { tts.stop(); tts.shutdown(); }
        tts = null; ready = false; ensureReady(changed,reportFailure);
    }
    List<Voice> voices() {
        List<Voice> voices = new ArrayList<>();
        Set<Voice> installed = ready ? tts.getVoices() : null;
        if (installed == null) return voices;
        for (Voice voice : installed) if (voice.getLocale().getLanguage().equals("ru") && !voice.isNetworkConnectionRequired()
            && (voice.getFeatures() == null || !voice.getFeatures().contains(TextToSpeech.Engine.KEY_FEATURE_NOT_INSTALLED))) voices.add(voice);
        voices.sort(Comparator.comparing(Voice::getName)); return voices;
    }
    void select(String name) { prepared=null; preferences.edit().putString("offline_voice", name).apply(); }
    void speak(String text) { speak(text,null,null,null); }
    void speakCompleted(String text, Runnable done) { speakTimed(text,done,null); }
    void speakTimed(String text,Runnable done,Consumer<Stage> stages) { speak(text,null,done,stages); }
    private void clearUtterance() {
        lastUtterance = firstUtterance = "";
        pendingText = "";
        nextOffset = 0;
        if(streamed!=null){streamed.discard();streamed=null;}
        timing = null;
        awaitingAudio.set(null);
        if (output != null) { output.close(); output = null; }
    }
    private void complete() {
        Runnable done = afterSpeech; afterSpeech = null;
        clearUtterance();
        if (done != null) done.run();
    }
    void preview(String name) { speak("Привет! Я Уайли. Так звучит этот голос.",name,null,null); }
    private void speak(String text,String preview,Runnable done,Consumer<Stage> stages) {
        if (closed) return;
        cancelUtterance();
        afterSpeech = done;
        if(text.isEmpty()){complete();return;}
        requestOutput(preview,stages,()->submit(text,stages));
    }

    Stream beginStream(Runnable done,Consumer<Stage> stages){
        cancelUtterance();
        afterSpeech=done;
        timing=stages;
        streamed=new Stream(stages);
        return streamed;
    }

    final class Stream {
        private static final int MAX_PENDING=4,MAX_CHARS=2048,IDLE_MILLIS=2500;
        private final ArrayDeque<String> pending=new ArrayDeque<>();
        private final Consumer<Stage> stages;
        private final Runnable idle=()->{if(current()&&lastUtterance.isEmpty()&&pending.isEmpty())complete();};
        private int queuedChars;
        private boolean requested,outputReady,sealed;

        Stream(Consumer<Stage> stages){this.stages=stages;}

        void offer(String text){
            if(!current()||sealed||text.isBlank())return;
            if(pending.size()>=MAX_PENDING||text.length()>MAX_CHARS-queuedChars||text.length()>TextToSpeech.getMaxSpeechInputLength()){
                sealed=true;
                android.util.Log.i("WileyTts","stream_buffer_limit");
                if(outputReady)pump();
                return;
            }
            pending.addLast(text);
            queuedChars+=text.length();
            main.removeCallbacks(idle);
            if(!requested){
                requested=true;
                requestOutput(null,stages,()->{if(current()){outputReady=true;pump();}});
            }else if(outputReady)pump();
        }

        void finish(){
            if(!current())return;
            sealed=true;
            if(!requested)complete();else if(outputReady)pump();
        }

        void cancel(){if(current())cancelUtterance();}

        private boolean current(){return !closed&&streamed==this;}

        private void pump(){
            if(!current()||!lastUtterance.isEmpty())return;
            main.removeCallbacks(idle);
            if(!pending.isEmpty()){
                String next=pending.removeFirst();queuedChars-=next.length();
                submitFragment(next);
            }else if(sealed)complete();
            else main.postDelayed(idle,IDLE_MILLIS);
        }

        private void discard(){main.removeCallbacks(idle);pending.clear();queuedChars=0;}
    }

    private void requestOutput(String preview,Consumer<Stage> stages,Runnable play){
        int generation=speechGeneration;
        if (stages != null) stages.accept(Stage.PREPARE);
        ready(() -> {
            if (closed || generation != speechGeneration) return;
            String name = preview == null ? preferences.getString("offline_voice", "") : preview;
            if(!prepareVoice(name,preview==null&&preferences.getBoolean("voice_tts_reuse",true))){complete();return;}
            tts.setSpeechRate(preferences.getFloat("offline_voice_rate", 1));
            tts.setPitch(preferences.getFloat("offline_voice_pitch", 1));
            output = VoiceOutput.request(context,"TTS",play,reason -> {
                if (closed || generation != speechGeneration) return;
                stopEngine();
                error.accept("Озвучка прервана или аудиовыход занят. Ответ доступен на экране.");
                complete();
            });
        });
    }

    private void submit(String text,Consumer<Stage> stages) {
        pendingText=text;
        timing=stages;
        submitNext();
    }

    private void submitNext() {
        int start=nextOffset;
        int maximum=Math.max(2,TextToSpeech.getMaxSpeechInputLength());
        int end=Math.min(start+maximum,pendingText.length());
        if(end<pendingText.length()){
            int minimum=start+maximum/2;
            int pause=-1;
            for(int index=end-1;index>=minimum;index--){
                char character=pendingText.charAt(index);
                if(character=='\n'||(".!?;…".indexOf(character)>=0&&Character.isWhitespace(pendingText.charAt(index+1)))){
                    pause=index+1;break;
                }
            }
            if(pause<0){int space=pendingText.lastIndexOf(' ',end-1);if(space>minimum)pause=space+1;}
            if(pause>start)end=pause;
            if(Character.isHighSurrogate(pendingText.charAt(end-1)))end--;
        }
        nextOffset=end;
        submitFragment(pendingText.substring(start,end));
    }

    private void submitFragment(String text){
        boolean first=firstUtterance.isEmpty();
        lastUtterance=UUID.randomUUID().toString();
        if(first){
            firstUtterance=lastUtterance;
            awaitingAudio.set(timing!=null?lastUtterance:null);
            if(timing!=null)timing.accept(Stage.SUBMIT);
        }
        try{
            if(tts.speak(VoicePronunciation.forSpeech(text),first?TextToSpeech.QUEUE_FLUSH:TextToSpeech.QUEUE_ADD,null,lastUtterance)==TextToSpeech.SUCCESS)return;
        }catch(RuntimeException refused){
            android.util.Log.w("WileyTts","utterance_submit_failed");
            }
        prepared=null;stopEngine();error.accept("Движок Android не принял текст для озвучки");complete();
    }
    private boolean prepareVoice(String name,boolean reuse){
        long now=System.nanoTime();
        if(reuse&&prepared!=null&&prepared.requested().equals(name)&&now-prepared.expiresAt()<0)return true;
        prepared=null;
        List<Voice> available=voices();
        if(available.isEmpty()){
            error.accept("Установленный русский офлайн-голос не найден. Добавьте его в настройках синтеза речи Android. Сетевой голос автоматически не используется.");
            return false;
        }
        Voice selected=name.isEmpty()?available.get(0):available.stream().filter(voice->voice.getName().equals(name)).findFirst().orElse(null);
        if(selected==null){error.accept("Выбранный офлайн-голос удалён. Выберите другой голос.");return false;}
        if(tts.setVoice(selected)!=TextToSpeech.SUCCESS){error.accept("Системный движок не смог включить выбранный офлайн-голос");return false;}
        if(reuse)prepared=new Prepared(name,now+REUSE_NANOS);
        return true;
    }
    private void cancelUtterance() {
        speechGeneration++;
        afterSpeech = null;
        if (!lastUtterance.isEmpty()) stopEngine();
        clearUtterance();
    }
    private void stopEngine(){
        if(tts==null)return;
        try{tts.stop();}catch(RuntimeException unavailable){android.util.Log.w("WileyTts","utterance_stop_failed");}
    }
    void stop() { cancelUtterance(); waiting.clear(); }
    boolean speaking(){return afterSpeech!=null||output!=null;}
    void close() { closed = true; prepared=null; version++; stop(); if (tts != null) tts.shutdown(); tts = null; }
}
