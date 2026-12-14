"""Wake -> shared PCM handoff with deterministic fake microphone and recognizer."""
from pathlib import Path
import shutil
import subprocess
import pytest


def test_wake_keeps_same_capture_until_consumer_closes(tmp_path):
    javac, java = shutil.which('javac'), shutil.which('java')
    if not javac or not java:
        pytest.skip('JDK required')
    stubs = {
        'android/Manifest.java': 'package android; public class Manifest { public static class permission { public static final String RECORD_AUDIO="audio"; }}',
        'android/content/Context.java': 'package android.content; public class Context { public static final String ACTIVITY_SERVICE="activity"; public Context getApplicationContext(){return this;} public int checkSelfPermission(String s){return 0;} public Object getSystemService(String n){return new android.app.ActivityManager();} }',
        'android/app/ActivityManager.java': 'package android.app; public class ActivityManager { public static class MemoryInfo { public long availMem=1073741824; public boolean lowMemory; } public void getMemoryInfo(MemoryInfo m){} }',
        'android/content/pm/PackageManager.java': 'package android.content.pm; public class PackageManager { public static final int PERMISSION_GRANTED=0; }',
        'android/os/Looper.java': 'package android.os; public class Looper { public static Looper getMainLooper(){return new Looper();} }',
        'android/os/Handler.java': 'package android.os; public class Handler { public Handler(Looper l){} public boolean post(Runnable r){r.run();return true;} }',
        'android/os/Debug.java': 'package android.os; public class Debug { public static long threadCpuTimeNanos(){return 0;} }',
        'org/json/JSONException.java': 'package org.json; public class JSONException extends Exception {}',
        'android/os/SystemClock.java': 'package android.os; public class SystemClock { public static long elapsedRealtime(){return 100;} public static long elapsedRealtimeNanos(){return 100000000;} }',
        'android/util/Log.java': 'package android.util; public class Log {public static int i(String a,String b){return 0;}}',
        'android/media/AudioFormat.java': 'package android.media; public class AudioFormat { public static final int CHANNEL_IN_MONO=1, ENCODING_PCM_16BIT=2; }',
        'android/media/MediaRecorder.java': 'package android.media; public class MediaRecorder { public static class AudioSource { public static final int VOICE_RECOGNITION=1; }}',
        'android/media/AudioRecord.java': '''package android.media; public class AudioRecord {
            public static final int STATE_INITIALIZED=1,RECORDSTATE_RECORDING=3;public static int count=0;private int reads;private volatile boolean stopped;
            public AudioRecord(int a,int b,int c,int d,int e){count++;} public static int getMinBufferSize(int a,int b,int c){return 8192;}
            public int getState(){return 1;}public void startRecording(){}public int getRecordingState(){return 3;}
            public static int limit=2;
            public int read(short[] b,int off,int n){if(reads<limit){int base=reads++*2048;for(int i=0;i<2048;i++)b[i]=(short)(base+i);return 2048;}
                while(!stopped){try{Thread.sleep(5);}catch(Exception e){break;}}throw new IllegalStateException();}
            public void stop(){stopped=true;}public void release(){} }''',
        'org/json/JSONObject.java': '''package org.json; public class JSONObject {
          public static int block;
           private final String result;
           public JSONObject(String s){result=s;}
           public JSONArray optJSONArray(String s){return block==38?null:new JSONArray();}
           public String optString(String s){return result.equals("merged")?"время время":block==40?"не вайли":"вайли";}
          public double optDouble(String s,double fallback){return s.equals("end")?(block==41?5.15125:0.03125):block==39?0.74:1.0;}}''',
        'org/json/JSONArray.java': 'package org.json; public class JSONArray {public int length(){return 1;}public JSONObject getJSONObject(int i){return new JSONObject("");}}',
        'org/vosk/LibVosk.java': 'package org.vosk; public class LibVosk { public static void setLogLevel(LogLevel l){} }',
        'org/vosk/LogLevel.java': 'package org.vosk; public enum LogLevel { WARNINGS }',
        'org/vosk/Model.java': 'package org.vosk; public class Model {}',
        'org/vosk/Recognizer.java': '''package org.vosk; public class Recognizer implements AutoCloseable {
           private boolean command;
           private int commandBlocks;
          public Recognizer(Object m,int s,String g){} public Recognizer(Object m,int s){command=true;}
          public void reset(){} public void setWords(boolean b){}public boolean acceptWaveForm(short[] b,int n){
             if(command){
               switch(++commandBlocks){
                 case 1 -> {if(n!=3||b[0]!=500||b[1]!=501||b[2]!=502)throw new AssertionError("retained PCM");return false;}
                 case 2 -> {if(n!=2||b[0]!=503||b[1]!=504)throw new AssertionError("continued PCM");return true;}
                 default -> throw new AssertionError("read past final");
               }
             }
            return android.media.AudioRecord.limit==2 || ++org.json.JSONObject.block>=38;}
           public String getResult(){return command?"merged":"{}";} public String getFinalResult(){return "{}";} public String getPartialResult(){return "{}";} public void close(){} }''',
        'ru/wildlik/wileyai/mobile/WakeStubs.java': '''package ru.wildlik.wileyai.mobile; import java.nio.file.Path;
          class SpeechRuntime {static Lease acquire(Path p){return new Lease();}static class Lease implements AutoCloseable {Object model(){return new Object();}public void close(){}}}
          class WakeComparison {
            static WakeComparison active; volatile int samples, decisions;
            record VoskFinal(boolean exact, boolean prefix, double confidence, double prefixConfidence, String reason) {}
            static WakeComparison forBlock(String phrase){return active;}
            void offer(android.media.AudioRecord mic,long id,long start,short[] pcm,int n,VoskFinal decision,long wall,long cpu,String grammar){
              samples+=n;
              if(decision!=null && decision.exact())decisions++;
            }
            static long open(String m){return 0;}
            static float score(long h,short[] p){return 0f;}
            static void close(long h){}
          }
          class WakeComparisonPcm { static final int BLOCK = 1280; }
          class WakeSettings {
            static final int ENGINE_VOSK=0, ENGINE_LIVEKIT_V2=1, ENGINE_LIVEKIT_V2_CAM=2;
            static int wakeEngine(android.content.Context c){return 0;}
            static float liveKitThreshold(android.content.Context c){return 0.98f;}
          }
          class WakeModelAssets {
            static boolean liveKitEligible(android.content.Context c,int engine,String phrase){return false;}
            static Path ensureLiveKitV2(android.content.Context c){return java.nio.file.Paths.get("c_v2");}
            static Path ensureCamPlus(android.content.Context c){return java.nio.file.Paths.get("cam");}
          }
          class OwnerSpeakerFilter implements AutoCloseable {
            record Result(boolean accepted,float similarity,float threshold,long elapsedUs,String reason){}
            static boolean isEnabled(android.content.Context c){return false;}
            static boolean hasEnrolledProfile(android.content.Context c){return false;}
            static float threshold(android.content.Context c){return 0.38f;}
            static OwnerSpeakerFilter open(Path p,int t){return new OwnerSpeakerFilter();}
            Result verify(android.content.Context c,short[] p,int l){return new Result(true,1f,0.38f,0,"ok");}
            public void close(){}
          }
          class WakeActivationJournal {
            static final int PRE_SAMPLES=24000, POST_SAMPLES=24000;
            static String recordEventAsync(android.content.Context c,String e,double cf,double ss,double st,double lt,String m,boolean t,long wl,long cl,String o,String r,short[] p){return null;}
            static void savePostAudioAsync(android.content.Context c,String id,short[] p,int l){}
          }
          class AudioRouteManager {
            static class EffectsSession implements AutoCloseable { boolean aecAttached,nsAttached; public void close(){} }
            static EffectsSession attachEffects(android.content.Context c,android.media.AudioRecord r,boolean f){return new EffectsSession();}
            static String describeMicRoute(android.media.AudioRecord r){return "STUB";}
            static int routedInput(android.media.AudioRecord r){return 0;}
            static boolean clientSilenced(android.media.AudioRecord r){return false;}
            static boolean microphoneUnavailable(android.content.Context c){return false;}
            static int commandAudioSource(android.content.Context c){return 1;}
            static class Watch implements AutoCloseable { public void close(){} }
            static Watch watchCapture(android.content.Context c,VoiceTelemetry.Capture owner,android.media.AudioRecord r,Runnable cb){return new Watch();}
          }
          class GigaAmSpeechEngine { enum Stage { ENDPOINT } }
          class VoiceSpectrum {float[] analyze(short[] b,int n){return new float[0];}}
          class NeonWaveMath {static class LevelNormalizer {float observe(double level){return 0;}}}
          class HandsFreeService { static boolean acousticSpeaking(){return false;} }
          class WakeVocabulary {static String grammar(Object m,String p){return "";}}
          class H2Shadow {
            static int samples,accepted;
            static void feed(long id,long first,short[] b,int n){samples+=n;}
            static void end(long id){}
            static void voskAccepted(){accepted++;}
          }
          class DiagnosticLog {
            static final long STAMP = 1700000000000L;
            static final java.util.concurrent.ExecutorService io = java.util.concurrent.Executors
                .newSingleThreadExecutor(r -> { Thread t = new Thread(r); t.setDaemon(true); return t; });
            static DiagnosticJournal journal;
            static void event(DiagnosticJournal.Event event,long value){
              DiagnosticJournal target = journal;
              if (target == null) return;
              switch(event) {
                case WAKE_READ_SAMPLES, WAKE_DECODER_FINALS, WAKE_REJECTED_FINALS, WAKE_FINAL_REJECTION, WAKE_STOP_REASON ->
                  io.execute(() -> {
                    try { target.append(STAMP, 1, event, value); }
                    catch (java.io.IOException error) { throw new java.io.UncheckedIOException(error); }
                  });
              }
            }
            static void lifecycle(DiagnosticJournal.Event e,int v){}}
          class AcousticDiagnostics {
            static AcousticDiagnostics active; int samples, candidates;
            static AcousticDiagnostics current(){return active;} boolean capturingInput(){return true;}
            void feed(android.media.AudioRecord mic,long epoch,long at,short[] data,int n,String grammar,String preset){samples+=n;}
            void partial(org.vosk.Recognizer r,long id){}
            boolean candidate(long id,WakeActivation e,String g,String p,org.json.JSONObject j,String reason,double conf,long n,long us){candidates++;return false;}
            void captureEnd(long id,int reason){} boolean suppresses(){return false;} void stop(String reason){}
          }''',
        'ru/wildlik/wileyai/mobile/WakeHandoffProbe.java': '''package ru.wildlik.wileyai.mobile;
          import java.nio.file.Paths;import java.util.concurrent.*;import java.util.concurrent.atomic.*;
          public class WakeHandoffProbe {public static void main(String[] args)throws Exception{
            WakeEngine wake=new WakeEngine(new android.content.Context());AtomicReference<Throwable> fail=new AtomicReference<>();
            WakeActivation.Gate gate=new WakeActivation.Gate();
            WakeActivation first=new WakeActivation(1,100,2,false,750,50), second=new WakeActivation(2,120,3,false,900,60);
            if(!gate.reserve(first)||!gate.waiting()||gate.reserve(second)||gate.matches(2)||!gate.matches(1)||gate.take()!=first
               ||gate.waiting()||!gate.reserve(second)||gate.take()!=second)throw new AssertionError("window claim and expiry");
            for(int cycle=0;cycle<3;cycle++){ CountDownLatch consumed=new CountDownLatch(1), idle=new CountDownLatch(1);
            if(cycle==2)AcousticDiagnostics.active=new AcousticDiagnostics();
            wake.start(Paths.get("fake"),WakePhrase.SHORT,()->{},true,(event,pcm)->{
              if(event.id()<=0||event.lagMillis()!=96||event.variant()!=1||event.confidenceMilli()!=1000||event.conversation())
                throw new AssertionError("candidate metadata");
              new Thread(()->{try{short[] actual=new short[3596], buf=new short[777];int offset=0;while(offset<actual.length){int n=pcm.read(buf,2000);if(n<=0)throw new AssertionError("missing PCM");System.arraycopy(buf,0,actual,offset,n);offset+=n;}
                for(int i=0;i<actual.length;i++)if(actual[i]!=(short)(i+500))throw new AssertionError("PCM mismatch "+i);
              }catch(Throwable t){fail.set(t);}finally{pcm.close();consumed.countDown();}}).start();
            },msg->fail.set(new AssertionError(msg)),()->idle.countDown());
            if(!consumed.await(5,TimeUnit.SECONDS))throw new AssertionError("consumer timeout");wake.pause(()->{});
            if(!idle.await(5,TimeUnit.SECONDS))throw new AssertionError("capture not released");
            if(fail.get()!=null)throw new AssertionError(fail.get());}
            AcousticDiagnostics observer = AcousticDiagnostics.active;
            AcousticDiagnostics.active=null;
            WakeComparison comparison = new WakeComparison();
            WakeComparison.active=comparison;
            CountDownLatch quietIdle=new CountDownLatch(1);
            AtomicInteger callbacks=new AtomicInteger();
            wake.start(Paths.get("fake"),WakePhrase.SHORT,()->{},true,(event,pcm)->callbacks.incrementAndGet(),
                msg->fail.set(new AssertionError(msg)),()->quietIdle.countDown());
            long deadline=System.nanoTime()+TimeUnit.SECONDS.toNanos(2);
            while(comparison.samples<4096 && System.nanoTime()<deadline)Thread.sleep(10);
            wake.pause(()->{});
            if(!quietIdle.await(5,TimeUnit.SECONDS)||fail.get()!=null||callbacks.get()!=0
                ||comparison.samples!=4096||comparison.decisions!=2)throw new AssertionError("comparison activation isolation");
            if(H2Shadow.samples!=3*2048 || H2Shadow.accepted!=3)throw new AssertionError("observer must not consume handoff tail");
            if(observer.samples!=4096||observer.candidates!=1)
              throw new AssertionError("acoustic tap must see the same capture and the handoff tail");
            // Block 40 closes the 81,920-sample window. Its rejection belongs to
            // that window. Block 41 must wake exactly once and keep its head.
            WakeComparison.active=null;
            android.media.AudioRecord.limit=42;
            var logPath=Paths.get(args[0],"wake-events.txt");
            DiagnosticLog.journal=new DiagnosticJournal(logPath);
            CountDownLatch accepted=new CountDownLatch(1), released=new CountDownLatch(1);
            wake.start(Paths.get("fake"),WakePhrase.SHORT,()->{},true,(event,pcm)->{
              try {
                if(org.json.JSONObject.block!=41 || callbacks.incrementAndGet()!=1)
                  throw new AssertionError("false or duplicate activation");
                short[] head=new short[1548];
                if(pcm==null||pcm.read(head,1000)!=head.length)throw new AssertionError("missing head");
                for(int i=0;i<head.length;i++)if(head[i]!=(short)(81920+500+i))throw new AssertionError("head mismatch");
              }catch(Throwable t){fail.set(t);}finally{if(pcm!=null)pcm.close();accepted.countDown();}
            },msg->fail.set(new AssertionError(msg)),()->released.countDown());
            boolean finishedWake=accepted.await(5,TimeUnit.SECONDS)&&released.await(5,TimeUnit.SECONDS);
            wake.close();
            if(!finishedWake||fail.get()!=null)
              throw new AssertionError("wake after rejection",fail.get());
            // Read through a fresh journal on the same FIFO writer, as a diagnostic
            // export queued after capture shutdown would do.
            var logged=DiagnosticLog.io.submit(()->new DiagnosticJournal(logPath).read(DiagnosticLog.STAMP)
                .stream().map(line->line.substring((DiagnosticLog.STAMP+"|1|").length()).replace('|','=')).toList())
                .get(5,TimeUnit.SECONDS);
            DiagnosticLog.io.shutdown();
            DiagnosticLog.journal=null;
            if(!logged.equals(java.util.List.of("WAKE_FINAL_REJECTION=1","WAKE_FINAL_REJECTION=2",
              "WAKE_FINAL_REJECTION=3","WAKE_READ_SAMPLES=81920","WAKE_DECODER_FINALS=3","WAKE_REJECTED_FINALS=3",
              "WAKE_READ_SAMPLES=2048","WAKE_DECODER_FINALS=1","WAKE_REJECTED_FINALS=0","WAKE_STOP_REASON=2")))
              throw new AssertionError("wake accounting "+logged);
            if(android.media.AudioRecord.count!=5)throw new AssertionError("capture lifecycle");
            android.media.AudioRecord.limit=2;
            org.json.JSONObject.block=0;
            PcmHandoff source=new PcmHandoff(8,16);
            source.append(new short[]{-1,500,501,502},4);
            source.activate(1);
             // Contiguous continuation in the same capture. Only the decoder
             // final ends this turn, and the next queued block is discarded.
             source.append(new short[]{503,504},2);
             source.append(new short[]{505,506},2);
            OfflineSpeechEngine engine=new OfflineSpeechEngine(new android.content.Context());
            CountDownLatch completed=new CountDownLatch(1);
            AtomicReference<String> output=new AtomicReference<>();
            AtomicInteger readyCalls=new AtomicInteger();
             AtomicInteger results=new AtomicInteger();
             AtomicLong endReason=new AtomicLong();
            engine.startFromPcm(Paths.get("fake"),new OfflineSpeechEngine.Listener(){
               public void captureEvent(DiagnosticJournal.Event event,long value){
                 if(event==DiagnosticJournal.Event.TURN_STT_END_REASON)endReason.set(value);
               }
              public void ready(Runnable start){readyCalls.incrementAndGet();start.run();}
              public void state(String text){}
              public void partial(String text){}
               public void result(String text){output.set(text);results.incrementAndGet();}
              public void error(String text){fail.set(new AssertionError(text));}
              public void finished(){completed.countDown();}
            },15000,source);
             boolean finishedStt=completed.await(5,TimeUnit.SECONDS);
            engine.close();
             if(!finishedStt||fail.get()!=null||!"время время".equals(output.get())
                 ||results.get()!=1||endReason.get()!=1||readyCalls.get()!=0||android.media.AudioRecord.count!=5||source.isActive()
                 ||source.stats().deliveredSamples()!=5||source.stats().discardedSamples()!=2)
               throw new AssertionError("One Vosk final must end one contiguous PCM turn",fail.get());
          }}''',
    }
    paths = []
    for name, code in stubs.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(code, encoding='utf8')
        paths.append(path)
    src = Path(__file__).resolve().parents[1] / 'android/app/src/main/java/ru/wildlik/wileyai/mobile'
    paths += [src / x for x in ('PcmRingBuffer.java', 'PcmHandoff.java', 'VoiceTelemetry.java', 'WakePhrase.java', 'WakeActivation.java', 'WakeFinalPrefix.java', 'WakeEngine.java', 'OfflineSpeechEngine.java', 'DiagnosticJournal.java')]
    result = subprocess.run([javac, '-encoding', 'UTF-8', '-d', str(tmp_path), *map(str, paths)], capture_output=True, text=True, timeout=45)
    assert result.returncode == 0, result.stderr
    result = subprocess.run([java, '-cp', str(tmp_path), 'ru.wildlik.wileyai.mobile.WakeHandoffProbe', str(tmp_path)], capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stdout + result.stderr


def test_wake_asr_homophone_routes_only_a_complete_command(tmp_path):
    javac, java = shutil.which('javac'), shutil.which('java')
    if not javac or not java:
        pytest.skip('JDK required')
    root = Path(__file__).resolve().parents[1]
    src = root / 'android/app/src/main/java/ru/wildlik/wileyai/mobile'
    paths = [src / x for x in ('WakePhrase.java', 'PhoneCommands.java', 'MediaCommands.java', 'SpokenNames.java')]
    paths.append(root / 'tests/android/WakeConfusableProbe.java')
    result = subprocess.run([javac, '-encoding', 'UTF-8', '-d', str(tmp_path), *map(str, paths)], capture_output=True, text=True, timeout=45)
    assert result.returncode == 0, result.stderr
    result = subprocess.run([java, '-cp', str(tmp_path), 'ru.wildlik.wileyai.mobile.WakeConfusableProbe'], capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stdout + result.stderr
