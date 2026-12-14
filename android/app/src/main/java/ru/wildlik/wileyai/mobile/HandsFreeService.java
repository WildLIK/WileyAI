package ru.wildlik.wileyai.mobile;

import android.Manifest;
import android.app.*;
import android.content.*;
import android.content.pm.*;
import android.media.*;
import android.net.Uri;
import android.os.*;
import java.nio.file.Path;
import java.util.*;

/** User-enabled microphone foreground service. Keyword -> short command -> action/local answer -> spoken reply. */
public final class HandsFreeService extends Service {
    static final String ENABLE = "wiley.assistant.ENABLE", STOP = "wiley.assistant.STOP", SESSION = "wiley.assistant.SESSION", CALL = "wiley.assistant.CALL";
    static final String SETTINGS = "wiley.assistant.SETTINGS";
    private static final String ACOUSTIC_STOP = "wiley.assistant.ACOUSTIC_STOP";
    private static final String START_TICKET = "activation_start_ticket";
    private static final int NOTIFICATION = 77;
    private static final Handler RECOVERY = new Handler(Looper.getMainLooper());
    static final LiveBarState.Source LIVE = new LiveBarState.Source();
    private static final WakeLifecycle ACTIVATION = new WakeLifecycle();
    static { ACTIVATION.observeStatus(LIVE::changed); }
    private String activeWakeEngine = "";
    interface Host { void show(String state, String heard, String answer); void choices(List<AppRegistry.App> apps); default void level(float value) {} default void spectrum(float[] bands) {} default void videos(List<YoutubeSearch.Video> videos) {} void launch(Intent intent); void dismiss(); default boolean voiceOverlay(){return false;} default void confirm(String plan,java.util.function.Consumer<Boolean> reply){reply.accept(false);} }
    private static volatile HandsFreeService current; private static Host pendingHost;
    private static long requestSequence,pendingWindowWake;
    private final WakeActivation.Gate wakeWindow=new WakeActivation.Gate();
    private long activeWake, quietUntil, recognitionEpoch;
    private long wakeGeneration, inputReadyAt, healthySince;
    private final WakeLifecycle.InputHealth inputHealth = new WakeLifecycle.InputHealth();
    private String activeJournalEventId;
    private boolean firstWakeCommand;
    private final Runnable retryWake=this::resumeWake;
    private final Runnable healthCheck = new Runnable() {
        @Override public void run() {
            checkWakeHealth();
            if (!destroyed && !stopping) main.postDelayed(this, 1000);
        }
    };
    private static String lastState = "Голосовая активация выключена";
    private final Handler main = new Handler(Looper.getMainLooper());
    private android.content.SharedPreferences settings; private WakeEngine wake; private OfflineSpeechEngine speech; private GigaAmSpeechEngine gigaAm; private LocalVoice voice; private LocalLlm llm; private AppCatalog apps; private AssistantConversation history; private PcmHandoff pendingWakeAudio;
    private PowerManager.WakeLock lock; private AudioManager audio;
    private AudioRouteManager.Watch audioWatch;
    private int[] routeTopology = new int[0];
    private int wakeInputDevice;
    private boolean bluetoothRouteOwned;
    private String audioBlock = "";
    private Host host; private boolean destroyed, engaged, launched, failed; private int cycle, voiceEpoch; private String heard = "", answer = "", chat = ""; private List<AppRegistry.App> options;
    private StreamingLocalReply streamedReply;
    private boolean conversation,followup; private int turns; private long conversationBegan;
    private boolean stopping, restartAfterStop;
    private List<YoutubeSearch.Video> videoOptions;
    private final AppSelection appSelection=new AppSelection();
    private CloudChat cloud;
    private GatewayClient remoteGateway;
    private BrainController brain;
    private TurnTiming turnTiming;
    private java.util.function.Consumer<Boolean> pendingPlan;
    private java.util.List<PersonalPreferences.Memory> pendingMemoryMatches;
    private final Runnable renewal = new Runnable() { public void run() { if (destroyed) return; if (lock != null) lock.acquire(10 * 60 * 1000L); main.postDelayed(this, 5 * 60 * 1000L); } };
    static boolean running() { return current != null && !current.destroyed; }
    static boolean answering() { return running() && current.engaged; }
    static boolean acousticSpeaking() {
        HandsFreeService service = current;
        return service != null && service.voice != null && service.voice.speaking();
    }
    static void refreshAcousticNotice() {
        HandsFreeService service = current;
        if (service != null && !service.destroyed)
            ((NotificationManager)service.getSystemService(NOTIFICATION_SERVICE)).notify(NOTIFICATION, service.notification());
    }
    static String status() { return lastState; }
    static boolean desired(Context context) {
        return context.getSharedPreferences("wiley-mobile", MODE_PRIVATE).getBoolean("handsfree_enabled", false);
    }
    private static boolean microphoneGranted(Context context) {
        return context.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED;
    }
    private static WakeLifecycle.State blocker(Context context, boolean enabled) {
        return WakeLifecycle.blocker(enabled, WileyVoiceService.selected(context),
                WileyVoiceService.ready(), microphoneGranted(context));
    }
    static WakeLifecycle.State activationState(Context context) {
        WakeLifecycle.State blocked = blocker(context, desired(context));
        if (blocked != null) return blocked;
        HandsFreeService service = current;
        if (service != null && service.wake != null && service.wake.clientSilenced()) return WakeLifecycle.State.MIC_BUSY;
        return ACTIVATION.display(VoiceTelemetry.wakeFramesRecent(SystemClock.elapsedRealtime()));
    }
    static LiveBarState.Status liveActivation(Context context) {
        LiveBarState.Stage stage = switch (activationState(context)) {
            case OFF -> LiveBarState.Stage.OFF;
            case NEED_MIC -> LiveBarState.Stage.PERMISSION;
            case NEED_MODEL -> LiveBarState.Stage.MISSING_MODEL;
            case NEED_ROLE, WAITING_BIND, START_ERROR, ENGINE_ERROR -> LiveBarState.Stage.SERVICE;
            case LISTENING -> LiveBarState.Stage.WAKE;
            case MIC_BUSY -> LiveBarState.Stage.MIC_BUSY;
            case STARTING, RECOVERING -> LiveBarState.Stage.RECOVERING;
            case SESSION -> null;
        };
        HandsFreeService service = current;
        return stage == null ? null : LiveBarState.status(stage,
                stage == LiveBarState.Stage.WAKE && service != null ? service.activeWakeEngine : "");
    }
    static boolean foreground() { return ACTIVATION.inForeground(); }
    static long activationGeneration() { return ACTIVATION.generation(); }
    static String audioStatus() {
        HandsFreeService service = current;
        return "микрофон=" + VoiceTelemetry.micOwner() + ", фокус=" + VoiceTelemetry.playbackStatus()
                + (service == null || service.wake == null ? "" : ", маршрут wake=" + service.wake.inputRoute()
                    + ", пауза=" + service.audioBlock);
    }

    static void setDesired(Context context, boolean enabled) {
        context.getSharedPreferences("wiley-mobile", MODE_PRIVATE).edit().putBoolean("handsfree_enabled", enabled).apply();
        ACTIVATION.reset();
        if (enabled) recover(context, false);
        else if (current != null) current.terminate(WakeLifecycle.State.OFF, "Голосовая активация выключена", false);
        else context.stopService(new Intent(context, HandsFreeService.class));
    }
    static void bindingReady(Context context) {
        ACTIVATION.reset();
        recover(context, false);
    }
    static void bindingLost() {
        ACTIVATION.reset();
        if (current != null) current.terminate(WakeLifecycle.State.WAITING_BIND, "Ожидаю подключения помощника Android", false);
    }
    private static String wakePhrase(Context context) {
        String phrase = context.getSharedPreferences("wiley-mobile", MODE_PRIVATE)
                .getString("wake_phrase", WakeSettings.defaultPhrase(context));
        return WakePhrase.valid(phrase) ? phrase : WakePhrase.DEFAULT;
    }
    private static Path wakeModel(Context context) throws java.io.IOException {
        return VerifiedModelInstaller.active(context.getFilesDir().toPath().resolve("speech-models"));
    }
    static void recover(Context context, boolean manual) {
        Context app = context.getApplicationContext();
        if (blocker(app, desired(app)) != null) return;
        if (manual) ACTIVATION.stable();
        HandsFreeService service = current;
        if (service != null) {
            if (service.stopping) service.restartAfterStop = true;
            else if (ACTIVATION.inForeground()) service.resumeWake();
            return;
        }
        try {
            if (!WakeModelAssets.liveKitEligible(app, WakeSettings.wakeEngine(app), wakePhrase(app)) && wakeModel(app) == null) {
                ACTIVATION.state(WakeLifecycle.State.NEED_MODEL);
                return;
            }
        } catch (Exception invalid) {
            ACTIVATION.state(WakeLifecycle.State.NEED_MODEL);
            return;
        }
        long ticket = ACTIVATION.claimStart();
        if (ticket == 0) return;
        if (ACTIVATION.state() != WakeLifecycle.State.STARTING) ACTIVATION.state(WakeLifecycle.State.RECOVERING);
        try {
            app.startForegroundService(new Intent(app, HandsFreeService.class).setAction(ENABLE).putExtra(START_TICKET, ticket));
        } catch (RuntimeException denied) {
            retryAfterFailure(app, WakeLifecycle.State.START_ERROR);
            return;
        }
        RECOVERY.postDelayed(() -> {
            if (ACTIVATION.pending(ticket)) retryAfterFailure(app, WakeLifecycle.State.START_ERROR);
        }, 10000);
    }
    private static void retryAfterFailure(Context app, WakeLifecycle.State reason) {
        long delay = ACTIVATION.fail(reason);
        android.util.Log.i("WileyActivation", "blocked=" + reason.name() + " retry_ms=" + delay);
        if (delay == 0) return;
        long ticket = ACTIVATION.generation();
        RECOVERY.postDelayed(() -> {
            if (ACTIVATION.retryReady(ticket)) recover(app, false);
        }, delay);
    }
    static void request(Context context,Host host,boolean conversation,long wakeId) {
        pendingHost=host;pendingWindowWake=wakeId;
        try {
            context.startForegroundService(new Intent(context,HandsFreeService.class).setAction(SESSION)
                .putExtra("conversation",conversation).putExtra("wake_id",wakeId).putExtra("session_request",++requestSequence));
        } catch (RuntimeException denied) {
            pendingHost = null;
            pendingWindowWake = 0;
            throw denied;
        }
    }
    static void detached(Host host) {
        HandsFreeService service=current;
        if(pendingHost==host){
            long wakeId=pendingWindowWake;pendingHost=null;pendingWindowWake=0;
            if(service!=null&&wakeId>0&&service.wakeWindow.matches(wakeId)){
                service.dropPendingWake(4);service.scheduleWake(650);
            }
        }
        if(service!=null&&service.host==host){
            service.host=null;
            if(!service.launched)service.finishRequest();
        }
    }
    static void choose(AppRegistry.App app) { if (current != null && current.appSelection.list(SystemClock.elapsedRealtime()).contains(app)) { String phrase=current.appSelection.phrase(SystemClock.elapsedRealtime()); current.appSelection.clear(); current.options=null; current.open(app,phrase,"tap"); } }
    static void chooseVideo(YoutubeSearch.Video video) { if(current!=null&&current.videoOptions!=null&&current.videoOptions.contains(video))current.playVideo(video,current.cycle); }
    static void stop(Context context) { setDesired(context, false); }
    static boolean pauseExternal(Context context, Object owner, Runnable after) {
        if (ACTIVATION.externalAudioHeld() || answering() || AudioRouteManager.microphoneUnavailable(context)) return false;
        long lease = ACTIVATION.holdExternalAudio(owner);
        HandsFreeService service = current;
        Runnable ready = () -> AudioRouteManager.afterOutputTail(RECOVERY, () -> {
            if (ACTIVATION.holdsExternalAudio(owner, lease)) after.run();
        });
        if (service == null) { ready.run(); return true; }
        service.wakeGeneration++;
        if (!service.engaged) ACTIVATION.state(WakeLifecycle.State.MIC_BUSY);
        service.wake.pause(ready);
        return true;
    }
    static void resumeExternal(Object owner) {
        if (Looper.myLooper() != Looper.getMainLooper()) {
            RECOVERY.post(() -> resumeExternal(owner));
            return;
        }
        if (ACTIVATION.releaseExternalAudio(owner) && current != null) current.resumeWake();
    }
    static void pauseWakeForPlayback(Runnable after) {
        HandsFreeService service = current;
        if (service == null || service.engaged || service.stopping) { after.run(); return; }
        service.wakeGeneration++;
        service.dropPendingWake(5);
        service.wake.pause(after);
    }
    static void reload(Context context) {
        HandsFreeService service = current;
        if (service != null && !service.stopping && !service.engaged) {
            service.wakeGeneration++;
            service.wake.pause(service::resumeWake);
        } else if (service == null) recover(context, true);
    }
    static void sessionFailed(long wakeId) {
        HandsFreeService service=current;
        if(service==null)return;
        if(wakeId>0){
            if(service.wakeWindow.matches(wakeId)){service.dropPendingWake(3);service.scheduleWake(650);}
        }else if(!service.engaged&&!service.wakeWindow.waiting()){
            service.terminate(WakeLifecycle.State.START_ERROR, "Android не открыл помощника. Откройте настройки голосового помощника.", true);
        }
    }
    @Override public void onCreate() {
        super.onCreate(); current = this; settings = getSharedPreferences("wiley-mobile", MODE_PRIVATE);
        DiagnosticLog.lifecycle(DiagnosticJournal.Event.HANDSFREE_CREATE,desired(this)?1:0);
        wake = new WakeEngine(this); speech = new OfflineSpeechEngine(this); gigaAm = new GigaAmSpeechEngine(this, GigaAmRuntime.get(this)); voice = new LocalVoice(this, settings, message -> { VoiceDiagnostics.ttsError("ошибка озвучки"); update(message); }); llm = new LocalLlm(this); cloud=new CloudChat(this);remoteGateway=new GatewayClient(this); history = new AssistantConversation(this);voice.ready(()->{});
        apps = new AppCatalog(this, settings, () -> {}); audio = (AudioManager)getSystemService(AUDIO_SERVICE);
        brain=new BrainController(this,apps);
        lock = ((PowerManager)getSystemService(POWER_SERVICE)).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "WileyAI:voice-activation"); lock.setReferenceCounted(false);
        ((NotificationManager)getSystemService(NOTIFICATION_SERVICE)).createNotificationChannel(new NotificationChannel("voice-activation", "Голосовая активация", NotificationManager.IMPORTANCE_LOW));
    }
    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        String action = intent == null ? ENABLE : intent.getAction();
        if (STOP.equals(action)) { setDesired(this, false); return START_NOT_STICKY; }
        if (stopping) return START_NOT_STICKY;
        if (SESSION.equals(action) && (pendingHost == null || intent.getLongExtra("session_request",0) != requestSequence)) {
            if (!ACTIVATION.inForeground()) stopSelfResult(startId);
            return desired(this) ? START_STICKY : START_NOT_STICKY;
        }
        long launch = intent == null ? 0 : intent.getLongExtra(START_TICKET, 0);
        if (launch != 0 && !ACTIVATION.pending(launch)) {
            if (!ACTIVATION.inForeground()) stopSelfResult(startId);
            return desired(this) ? START_STICKY : START_NOT_STICKY;
        }
        WakeLifecycle.State blocked = blocker(this, SESSION.equals(action) || desired(this));
        if (blocked != null) {
            terminate(blocked, activationLabel(blocked), false);
            return START_NOT_STICKY;
        }
        if (!ACTIVATION.inForeground()) {
            try {
                if (Build.VERSION.SDK_INT >= 30) startForeground(NOTIFICATION, notification(), ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE);
                else startForeground(NOTIFICATION, notification());
            } catch (RuntimeException denied) {
                terminate(WakeLifecycle.State.START_ERROR, activationLabel(WakeLifecycle.State.START_ERROR), desired(this));
                return START_NOT_STICKY;
            }
            ACTIVATION.foreground();
            DiagnosticLog.lifecycle(DiagnosticJournal.Event.HANDSFREE_FOREGROUND,launch==0?0:1);
            android.util.Log.i("WileyActivation", "foreground=true generation=" + ACTIVATION.generation());
            renewal.run();
            routeTopology = AudioRouteManager.inputTopology(this);
            audioWatch = new AudioRouteManager.Watch(this, this::handleAudioEnvironment);
            main.post(healthCheck);
        }
        if (SESSION.equals(action)) {
            if(pendingHost!=null&&intent.getLongExtra("session_request",0)==requestSequence){
                Host selected=pendingHost;pendingHost=null;pendingWindowWake=0;
                begin(selected,intent.getBooleanExtra("conversation",false),intent.getLongExtra("wake_id",0));
            }
        }
        else if (CALL.equals(action)) { if (!WileyVoiceService.invoke()) update("Откройте раздел «Голосовой помощник» и повторите вызов"); }
        else if (ACOUSTIC_STOP.equals(action)) {
            AcousticDiagnostics diagnostics = AcousticDiagnostics.current();
            if (diagnostics != null) diagnostics.stop("notification_stop");
            if (desired(this)) resumeWake();
            else stopSelf();
        }
        else if (desired(this)) resumeWake();
        else stopSelf();
        return desired(this) ? START_STICKY : START_NOT_STICKY;
    }
    private Notification notification() {
        int immutable = PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT;
        PendingIntent open = PendingIntent.getActivity(this, 77, new Intent(this, MainActivity.class).setAction(SETTINGS), immutable);
        PendingIntent stop = PendingIntent.getService(this, 78, new Intent(this, HandsFreeService.class).setAction(STOP), immutable);
        PendingIntent speak = PendingIntent.getService(this, 79, new Intent(this, HandsFreeService.class).setAction(CALL), immutable);
        String title = AcousticDiagnostics.capturing() ? "Уайли · акустическая диагностика активна" : "Уайли · голосовой помощник";
        Notification.Builder note = new Notification.Builder(this, "voice-activation").setSmallIcon(android.R.drawable.ic_btn_speak_now).setContentTitle(title).setContentText(lastState).setContentIntent(open).setOngoing(true).setOnlyAlertOnce(true).setCategory(Notification.CATEGORY_SERVICE).addAction(new Notification.Action.Builder(null, "Сказать команду", speak).build()).addAction(new Notification.Action.Builder(null, "Остановить", stop).build());
        if (AcousticDiagnostics.capturing()) {
            PendingIntent stopRecording = PendingIntent.getService(this, 80, new Intent(this, HandsFreeService.class).setAction(ACOUSTIC_STOP), immutable);
            note.addAction(new Notification.Action.Builder(null, "Остановить запись", stopRecording).build());
        }
        return note.build();
    }
    private void update(String state) { lastState = state; if (!destroyed) { Host visible = host == null ? pendingHost : host; if (visible != null) visible.show(state, heard, answer); ((NotificationManager)getSystemService(NOTIFICATION_SERVICE)).notify(NOTIFICATION, notification()); } }
    static String activationLabel(WakeLifecycle.State state) {
        return switch (state) {
            case OFF -> "Голосовая активация выключена.";
            case NEED_ROLE -> "Назначьте WileyAI цифровым помощником в настройках Android.";
            case WAITING_BIND -> "Ожидание подключения службы Android. Если она не подключится, откройте настройки цифрового помощника.";
            case NEED_MIC -> "Для голосовой активации требуется разрешение на микрофон.";
            case NEED_MODEL -> "Для голосовой активации установите русский комплект Vosk.";
            case STARTING -> "Запускаю голосовой движок…";
            case LISTENING -> "Прослушивание активно.";
            case MIC_BUSY -> "Микрофон временно недоступен. Освободите микрофон или проверьте, включён ли он в Android.";
            case SESSION -> "Идёт голосовой сеанс. Ожидание фразы вызова приостановлено.";
            case RECOVERING -> "Восстанавливаю голосовую активацию…";
            case START_ERROR -> "Android не запустил голосовую службу. Нажмите «Повторить запуск» в открытом приложении.";
            case ENGINE_ERROR -> "Голосовой движок не получает звук. Проверьте микрофон и модель, затем нажмите «Повторить запуск».";
        };
    }
    private void terminate(WakeLifecycle.State reason, String message, boolean retry) {
        if (destroyed || stopping) return;
        cancelStreamingReply();
        stopping = true;
        failed = reason != WakeLifecycle.State.OFF;
        LIVE.finish(cycle);
        wakeGeneration++;
        cycle++;
        recognitionEpoch++;
        main.removeCallbacks(retryWake);
        main.removeCallbacks(healthCheck);
        dropPendingWake(4);
        wake.pause(() -> {});
        update(message);
        if (retry) retryAfterFailure(getApplicationContext(), reason);
        else {
            ACTIVATION.cancelPending();
            ACTIVATION.state(reason);
        }
        stopSelf();
    }
    private boolean microphoneBusy() {
        return ACTIVATION.externalAudioHeld() || AudioRouteManager.microphoneUnavailable(this);
    }
    private void handleAudioEnvironment() {
        if (destroyed || stopping) return;
        int[] routes = AudioRouteManager.inputTopology(this);
        int actualInput = wake.inputDevice();
        boolean changed = !Arrays.equals(routes, routeTopology)
                || (wakeInputDevice != 0 && actualInput != 0 && wakeInputDevice != actualInput);
        routeTopology = routes;
        if (actualInput != 0) wakeInputDevice = actualInput;
        String blocked = AudioRouteManager.othersNeedMic(this) ? "CALL"
                : audio.isMicrophoneMute() ? "MIC_MUTED" : "";
        if (blocked.isEmpty() && !audioBlock.isEmpty()) {
            android.util.Log.i("WileyAudio", "wake resume=" + audioBlock + " owner=" + VoiceTelemetry.micOwner());
            audioBlock = "";
            scheduleWake(400);
        }
        if (!blocked.isEmpty() && blocked.equals(audioBlock)) return;
        // Independent command captures watch their own input. During route negotiation
        // or playback there may be no AudioRecord, so only interrupt an active wake reader here.
        if (blocked.isEmpty() && (!changed || (engaged && !wake.busy()))) return;
        audioBlock = blocked;
        String reason = blocked.isEmpty() ? "ROUTE_CHANGED" : blocked;
        android.util.Log.i("WileyAudio", "wake paused=" + reason + " owner=" + VoiceTelemetry.micOwner()
                + " route=" + wake.inputRoute());
        if (engaged) finishRequest();
        healthySince = 0;
        wakeGeneration++;
        dropPendingWake(5);
        wake.pause(() -> scheduleWake(400));
        ACTIVATION.state(WakeLifecycle.State.MIC_BUSY);
    }
    private void releaseBluetoothRoute() {
        if (!bluetoothRouteOwned) return;
        bluetoothRouteOwned = false;
        AudioRouteManager.releaseBluetoothRoute(this);
    }
    private void checkWakeHealth() {
        if (destroyed || stopping) return;
        WakeLifecycle.State blocked = blocker(this, engaged || desired(this));
        if (blocked != null) {
            terminate(blocked, activationLabel(blocked), false);
            return;
        }
        if (microphoneBusy()) {
            inputHealth.reset();
            if (ACTIVATION.state() == WakeLifecycle.State.MIC_BUSY) return;
            if (engaged) finishRequest();
            healthySince = 0;
            wakeGeneration++;
            dropPendingWake(5);
            wake.pause(() -> {});
            ACTIVATION.state(WakeLifecycle.State.MIC_BUSY);
            update(activationLabel(WakeLifecycle.State.MIC_BUSY));
            return;
        }
        if (engaged || wakeWindow.waiting()) return;
        long now = SystemClock.elapsedRealtime();
        if (wake.busy()) {
            if (wake.clientSilenced()) {
                inputHealth.reset();
                healthySince = 0;
                if (ACTIVATION.state() != WakeLifecycle.State.MIC_BUSY) {
                    ACTIVATION.state(WakeLifecycle.State.MIC_BUSY);
                    update(activationLabel(WakeLifecycle.State.MIC_BUSY));
                }
            } else if (VoiceTelemetry.wakeFramesRecent(now)) {
                inputHealth.reset();
                if (ACTIVATION.state() == WakeLifecycle.State.MIC_BUSY) ACTIVATION.state(WakeLifecycle.State.RECOVERING);
                if (healthySince == 0) {
                    healthySince = now;
                    android.util.Log.i("WileyActivation", "wake_pcm_ready generation=" + wakeGeneration
                            + " audio_records=" + VoiceTelemetry.snapshot().captureCount() + " route=" + wake.inputRoute());
                    update("Скажите «" + WakePhrase.label(wakePhrase(this)) + "»");
                }
                if (now - healthySince >= 10000) ACTIVATION.stable();
            } else {
                healthySince = 0;
                if (inputHealth.stalled(now, inputReadyAt, ACTIVATION.state() == WakeLifecycle.State.MIC_BUSY)) {
                    terminate(WakeLifecycle.State.ENGINE_ERROR, activationLabel(WakeLifecycle.State.ENGINE_ERROR), true);
                }
            }
        } else if (ACTIVATION.state() == WakeLifecycle.State.MIC_BUSY
                || ACTIVATION.state() == WakeLifecycle.State.RECOVERING
                || VoiceTelemetry.snapshot().captureCount() == 0) {
            resumeWake();
        }
    }
    private void scheduleWake(long millis){main.removeCallbacks(retryWake);main.postDelayed(retryWake,millis);}
    private void dropPendingWake(int reason){
        WakeActivation pending=wakeWindow.take();
        if(pending!=null)DiagnosticLog.event(DiagnosticJournal.Event.WAKE_WINDOW_OUTCOME,reason,pending.id());
        AcousticDiagnostics acoustic = AcousticDiagnostics.current();
        if (pending != null && acoustic != null) acoustic.window(pending.id(),
                switch (reason) { case 2 -> "timeout"; case 3 -> "android_rejected"; case 4 -> "cancelled"; default -> "busy"; });
        if(pendingWakeAudio!=null){pendingWakeAudio.close();pendingWakeAudio=null;}
    }
    private void resumeWake() {
        if (destroyed || stopping || engaged || wake.busy() || wakeWindow.waiting()) return;
        WakeLifecycle.State blocked = blocker(this, desired(this));
        if (blocked != null) {
            terminate(blocked, activationLabel(blocked), false);
            return;
        }
        long now=SystemClock.elapsedRealtime();
        long remaining=Math.max(quietUntil-now, VoiceTelemetry.captureDelay(now));
        if (remaining > 0 || speech.busy() || gigaAm.busy() || voice.speaking()) {
            scheduleWake(Math.max(100,remaining));
            return;
        }
        if (microphoneBusy() || VoiceTelemetry.playbackPending() || VoiceTelemetry.captureReserved()
                || VoiceTelemetry.snapshot().wakeRunning()) {
            if (ACTIVATION.state() != WakeLifecycle.State.MIC_BUSY) {
                ACTIVATION.state(WakeLifecycle.State.MIC_BUSY);
                update(activationLabel(WakeLifecycle.State.MIC_BUSY));
            }
            return;
        }
        try {
            String phrase = wakePhrase(this);
            int selectedEngine = WakeSettings.wakeEngine(this);
            boolean liveKitEligible = WakeModelAssets.liveKitEligible(this, selectedEngine, phrase);
            Path model = liveKitEligible ? null : wakeModel(this);
            if (model == null && !liveKitEligible) {
                terminate(WakeLifecycle.State.NEED_MODEL, activationLabel(WakeLifecycle.State.NEED_MODEL), false);
                return;
            }
            WakeLifecycle.State start = ACTIVATION.state() == WakeLifecycle.State.STARTING
                    ? WakeLifecycle.State.STARTING : WakeLifecycle.State.RECOVERING;
            ACTIVATION.state(start);
            update(activationLabel(start));
            long generation = ++wakeGeneration;
            inputReadyAt = healthySince = 0;
            inputHealth.reset();
            wakeInputDevice = 0;
            boolean recoverPrefix = settings.getBoolean(WakeFinalPrefix.PREFERENCE,false);
            wake.start(model, phrase, () -> {
                if (wakeCallbackCurrent(generation)) {
                    inputReadyAt = SystemClock.elapsedRealtime();
                    activeWakeEngine = liveKitEligible ? "LiveKit WakeWord" : "Vosk";
                    LIVE.changed();
                }
            }, true, recoverPrefix, (event,pcm) -> {
                if (!wakeCallbackCurrent(generation)) { if (pcm != null) pcm.close(); return; }
                long id=event.id();
                DiagnosticLog.event(DiagnosticJournal.Event.WAKE_CANDIDATE_AT_MS,event.detectedAt(),id);
                DiagnosticLog.event(DiagnosticJournal.Event.WAKE_CANDIDATE_VARIANT,event.variant(),id);
                DiagnosticLog.event(DiagnosticJournal.Event.WAKE_CANDIDATE_CONF_MILLI,event.confidenceMilli(),id);
                DiagnosticLog.event(DiagnosticJournal.Event.WAKE_CANDIDATE_LAG_MS,event.lagMillis(),id);
                DiagnosticLog.event(DiagnosticJournal.Event.WAKE_CANDIDATE_FINAL,event.conversation()?2:1,id);
                boolean speaking=voice.speaking();
                boolean microphoneUnavailable = microphoneBusy() || wake.clientSilenced() || VoiceTelemetry.playbackPending()
                        || ACTIVATION.state() == WakeLifecycle.State.MIC_BUSY;
                DiagnosticLog.event(DiagnosticJournal.Event.WAKE_SERVICE_STATE,1|(engaged?2:0)|(speaking?4:0)|(microphoneUnavailable?8:0)|(locked()?16:0),id);
                if (engaged || microphoneUnavailable || speaking || !wakeWindow.reserve(event)) {
                    if(pcm!=null)pcm.close();
                    DiagnosticLog.event(DiagnosticJournal.Event.WAKE_WINDOW_OUTCOME,5,id);
                    AcousticDiagnostics observer = AcousticDiagnostics.current();
                    if (observer != null) observer.window(id, "busy");
                    return;
                }
                DiagnosticLog.event(DiagnosticJournal.Event.VOICE_WAKE,event.conversation()?1:0,id);update("Вызываю Уайли…");
                pendingWakeAudio=pcm;
                main.postDelayed(()->{if(wakeWindow.matches(id)){dropPendingWake(2);scheduleWake(100);}},15000);
                if (!WileyVoiceService.invoke(event.conversation(),id)) {
                    dropPendingWake(3);
                    terminate(WakeLifecycle.State.WAITING_BIND, activationLabel(WakeLifecycle.State.WAITING_BIND), false);
                }
            }, message -> {
                if (wakeCallbackCurrent(generation)) terminate(WakeLifecycle.State.ENGINE_ERROR, message, true);
            }, () -> {
                if (wakeCallbackCurrent(generation) && !engaged && !wakeWindow.waiting()) scheduleWake(100);
            });
        } catch (Exception problem) {
            terminate(WakeLifecycle.State.NEED_MODEL, activationLabel(WakeLifecycle.State.NEED_MODEL), false);
        }
    }
    private boolean wakeCallbackCurrent(long generation) {
        return !destroyed && !stopping && wakeGeneration == generation && blocker(this, desired(this)) == null;
    }
    private void begin(Host selected,boolean dialogue,long wakeId) {
        if(wakeId!=0&&!(engaged&&wakeId==activeWake)&&!wakeWindow.matches(wakeId)){
            if(!engaged||host!=selected)selected.dismiss();
            return;
        }
        if (microphoneBusy() || VoiceTelemetry.playbackPending()) {dropPendingWake(5);selected.show("Микрофон занят или звук ещё воспроизводится. Повторите вызов позже.", "", ""); return;}
        if(engaged){host=selected;host.show(lastState,heard,answer);if(options!=null)host.choices(options);return;}
        AcousticDiagnostics acoustic = AcousticDiagnostics.current();
        if (acoustic != null) acoustic.cancelAnalysis();
        if(wakeId==0)dropPendingWake(4);
        WakeActivation decision=wakeWindow.take();
        activeWake=decision==null?0:decision.id();
        activeJournalEventId=decision==null?null:decision.journalEventId();
        firstWakeCommand=activeWake!=0;
        if(decision!=null){
            DiagnosticLog.event(DiagnosticJournal.Event.WAKE_WINDOW_OUTCOME,1,activeWake);
            if (acoustic != null) acoustic.window(activeWake, "opened");
            DiagnosticLog.event(DiagnosticJournal.Event.WAKE_WINDOW_LATENCY_MS,SystemClock.elapsedRealtime()-decision.detectedAt(),activeWake);
        }
        DiagnosticLog.event(DiagnosticJournal.Event.VOICE_BEGIN,0,activeWake);
        ACTIVATION.state(WakeLifecycle.State.SESSION);
        cancelStreamingReply();
        cycle++; int ticket = cycle; speech.cancel(); gigaAm.cancel(); llm.cancel(); cloud.cancel();remoteGateway.cancel(); voice.stop(); engaged = true; launched = false; host = selected; options = appSelection.active(SystemClock.elapsedRealtime())?new ArrayList<>(appSelection.list(SystemClock.elapsedRealtime())):null; videoOptions=null; chat = ""; heard = ""; answer = "";
        conversation=dialogue; followup=false; turns=0;conversationBegan=SystemClock.elapsedRealtime();
        LIVE.begin(ticket, LiveBarState.Stage.PREPARING, "", SystemClock.elapsedRealtime());
        update("Готовлю микрофон…");
        if (settings.getInt("asr_engine", 0) == 3 && GigaAmRuntime.get(this).prepare())
            LIVE.update(ticket, LiveBarState.Stage.PREPARING, "GigaAM");
        PcmHandoff captured=pendingWakeAudio;pendingWakeAudio=null;
        if(captured!=null && !dialogue && captured.isActive()) {
            listen(ticket,captured,decision);
        }
        else {
            if(captured!=null)captured.close();
            wake.pause(() -> {
                if (!valid(ticket) || microphoneBusy()) {
                    if (valid(ticket)) finishRequest();
                    return;
                }
                bluetoothRouteOwned = AudioRouteManager.acquireBluetoothRoute(this);
                afterBluetoothRoute(ticket,SystemClock.elapsedRealtime()+1000,() -> {
                    if(dialogue)process("давай поговорим",ticket);else listen(ticket);
                });
            });
        }
    }
    private void afterBluetoothRoute(int ticket,long deadline,Runnable start) {
        if (!valid(ticket)) return;
        if (microphoneBusy()) { finishRequest(); return; }
        if (!bluetoothRouteOwned || AudioRouteManager.bluetoothRouteReady(this)) { start.run(); return; }
        if (SystemClock.elapsedRealtime() >= deadline) {
            android.util.Log.i("WileyAudio", "capture resume=BLUETOOTH_TIMEOUT_DEFAULT_ROUTE");
            releaseBluetoothRoute();
            start.run();
            return;
        }
        main.postDelayed(() -> afterBluetoothRoute(ticket,deadline,start),100);
    }
    private boolean valid(int ticket) { return !destroyed && !stopping && engaged && cycle == ticket; }
    private void listen(int ticket) { listen(ticket,null,null); }
    private void listen(int ticket, PcmHandoff captured, WakeActivation activation) {
        if (!valid(ticket)) {if(captured!=null)captured.close();return;}
        if (microphoneBusy()) { if(captured!=null)captured.close();finishRequest();return; }
        if (speech.busy() || gigaAm.busy()) {
            long waitingEpoch=recognitionEpoch;
            main.postDelayed(()->{if(waitingEpoch==recognitionEpoch)listen(ticket,captured,activation);else if(captured!=null)captured.close();},100);
            return;
        }
        long epoch=++recognitionEpoch;
        try {
            int waiting=followup?ConversationMode.waitMillis(conversation,settings.getBoolean("assistant_followup",true),
                settings.getInt("followup_seconds",8),settings.getInt("conversation_seconds",30),turns,SystemClock.elapsedRealtime()-conversationBegan):15000;
            if(waiting==0){if(captured!=null)captured.close();finishRequest();return;}
            String engine = settings.getInt("asr_engine", 0) == 3 ? "GigaAM" : "Vosk";
            boolean confirmedNameHandoff = captured != null && activation != null && activation.id() == activeWake
                    && activation.personalName();
            long sttBegan = SystemClock.elapsedRealtime();
            TurnTiming timing = new TurnTiming();
            turnTiming = timing;
            if(activeWake!=0)DiagnosticLog.event(DiagnosticJournal.Event.WAKE_TURN_LINK,timing.id(),activeWake);
            timing.mark(DiagnosticJournal.Event.TURN_BEGIN_MS);
            timing.capture(DiagnosticJournal.Event.TURN_STT_ENGINE,engine.equals("GigaAM")?3:1);
            timing.capture(DiagnosticJournal.Event.TURN_PCM_HANDOFF,captured==null?0:1);
            if(captured!=null)timing.capture(DiagnosticJournal.Event.TURN_MIC_SOURCE,android.media.MediaRecorder.AudioSource.VOICE_RECOGNITION);
            if(activation!=null)timing.capture(DiagnosticJournal.Event.WAKE_DETECTION_LAG_MS,activation.lagMillis());
            int audioContext=(audio.isMusicActive()?1:0)|(VoiceTelemetry.playbackPending()?2:0)
                    |(VoiceTelemetry.captureDelay(sttBegan)>0?4:0)|(settings.getBoolean("assistant_listening_prompt",true)?8:0)
                    |(VoiceTelemetry.playbackStatus().startsWith("GRANTED")?16:0);
            timing.capture(DiagnosticJournal.Event.TURN_AUDIO_CONTEXT,audioContext);
            VoiceDiagnostics.begin(ticket); VoiceDiagnostics.stt(ticket, engine, "слушаю", false, 0);
            LIVE.begin(ticket, LiveBarState.Stage.PREPARING, engine, sttBegan);
            OfflineSpeechEngine.Listener listener = new OfflineSpeechEngine.Listener() {
                public void captureEvent(DiagnosticJournal.Event event,long value){
                    timing.capture(event,value);
                    if (event == DiagnosticJournal.Event.TURN_PCM_FIRST_MS)
                        main.post(() -> { if (currentTurn()) LIVE.update(ticket, LiveBarState.Stage.LISTENING, engine); });
                }
                public void speechEnded(long stamp){if(currentTurn())timing.markAt(DiagnosticJournal.Event.TURN_SPEECH_END_MS,stamp);}
                public void gigaStage(GigaAmSpeechEngine.Stage stage,long value){
                    if(!currentTurn())return;
                    switch(stage){
                        case ENDPOINT -> timing.markAt(DiagnosticJournal.Event.TURN_ENDPOINT_MS,value);
                        case PCM_DRAINED -> timing.markAt(DiagnosticJournal.Event.TURN_PCM_DRAINED_MS,value);
                        case SUBMITTED -> { timing.markAt(DiagnosticJournal.Event.TURN_STT_SUBMIT_MS,value); LIVE.update(ticket, LiveBarState.Stage.RECOGNIZING, engine); }
                        case QUEUE_DURATION -> timing.duration(DiagnosticJournal.Event.TURN_STT_QUEUE_DURATION_MS,value);
                        case DECODE_DURATION -> timing.duration(DiagnosticJournal.Event.TURN_STT_DECODE_DURATION_MS,value);
                        case TEXT_READY -> timing.markAt(DiagnosticJournal.Event.TURN_STT_TEXT_READY_MS,value);
                    }
                }
                private long lastLevelEvent;
                private boolean currentTurn(){return valid(ticket)&&recognitionEpoch==epoch;}
                public void level(float value){if(currentTurn()&&host!=null)host.level(value);long now=SystemClock.elapsedRealtime();if(now-lastLevelEvent>=1000){lastLevelEvent=now;DiagnosticLog.event(DiagnosticJournal.Event.VOICE_LEVEL_MILLI,(long)(Math.max(0,Math.min(1,value))*1000));}}
                public boolean wantsSpectrum(){return host!=null && host.voiceOverlay();}
                public void spectrum(float[] bands){if(currentTurn()&&host!=null)host.spectrum(bands);}
                public void ready(Runnable startMicrophone) {
                    if (!currentTurn()) return;
                    if (!settings.getBoolean("assistant_listening_prompt", true)) {
                        AudioRouteManager.afterOutputTail(main, () -> { if (currentTurn()) startMicrophone.run(); });
                        return;
                    }
                    update("Распознаватель готов…");
                    java.util.concurrent.atomic.AtomicBoolean once = new java.util.concurrent.atomic.AtomicBoolean();
                    Runnable begin = () -> {
                        if (currentTurn() && once.compareAndSet(false, true)) {
                            voice.stop();
                            AudioRouteManager.afterOutputTail(main, () -> { if (currentTurn()) startMicrophone.run(); });
                        }
                    };
                    voice.speakCompleted("Слушаю", begin); main.postDelayed(begin, 5000);
                }
                public void state(String text) { if (currentTurn()) update(text.startsWith("Слушаю") ? followup?"Слушаю следующий вопрос · "+waiting/1000+" сек.":"Слушаю команду…" : text); }
                public void partial(String text) { if (currentTurn()) { heard = text; update("Слушаю…"); } }
                public void result(String text) {
                    if(!currentTurn())return;
                    timing.mark(DiagnosticJournal.Event.TURN_STT_DONE_MS);
                    afterHandoff(()->acceptText(text));
                }
                private void afterHandoff(Runnable completion) {
                    if(captured==null)completion.run();
                    else wake.pause(()->{if(currentTurn())completion.run();});
                }
                private void acceptText(String text) {
                    recognitionEpoch++;
                    boolean hadWords=!text.isBlank();
                    timing.capture(DiagnosticJournal.Event.TURN_STT_HYPOTHESIS,hadWords?text.trim().split("\\s+").length:0);
                    if(activeJournalEventId!=null && hadWords){
                        WakeActivationJournal.updateAsrTextAsync(HandsFreeService.this,activeJournalEventId,text);
                    }
                    if(firstWakeCommand){
                        firstWakeCommand=false;
                        String phrase=settings.getString("wake_phrase",WakeSettings.defaultPhrase(HandsFreeService.this));
                        text=WakePhrase.firstCommand(text,phrase,candidate->{
                            PhoneCommands.Action command=PhoneCommands.parse(candidate,true);
                            return command!=null&&!command.kind.equals("open")&&!command.kind.equals("media_search")
                                &&!command.kind.equals("media_play_search")&&!StructuredActionAdapter.requiresPlan(candidate);
                        }, confirmedNameHandoff);
                        if(text.isEmpty()&&hadWords){
                            wakeResult(7);
                            update("Слушаю команду…");
                            wake.pause(()->{if(valid(ticket))listen(ticket);});
                            return;
                        }
                    }
                    VoiceDiagnostics.stt(ticket,engine,text.isBlank()?"пустой результат":"готово",!text.isBlank(),SystemClock.elapsedRealtime()-sttBegan);
                    if(text.isBlank()){
                        wakeResult(1);
                        respond("Не удалось распознать речь. Попробуйте ещё раз.",ticket,false,false);
                        return;
                    }
                    timing.mark(DiagnosticJournal.Event.TURN_COMMAND_TEXT_MS);
                    LIVE.update(ticket, LiveBarState.Stage.ROUTING, "");
                    heard=text;followup=false;update("Поняла: «"+text+"»");
                    if(videoOptions!=null){
                        int choice=option(text);
                        if(text.matches("да|да включи|включи|включай|включи первое|первое|первое видео"))choice=0;
                        if(choice>=0&&choice<videoOptions.size())playVideo(videoOptions.get(choice),ticket);
                        else if(text.matches("нет|отмена|не включай|закончили")){videoOptions=null;respond("Хорошо, видео не включаю.",ticket,false);}
                        else{videoOptions=null;process(text,ticket);}
                        return;
                    }
                    if(appSelection.active(SystemClock.elapsedRealtime()))handleAppSelection(text,ticket);
                    else process(text,ticket);
                }
                public void error(String text) {
                    if(!currentTurn())return;
                    afterHandoff(()->{
                        recognitionEpoch++;
                        VoiceDiagnostics.stt(ticket,engine,"ошибка распознавания",false,SystemClock.elapsedRealtime()-sttBegan);
                        wakeResult(5);
                        LIVE.update(ticket, LiveBarState.Stage.ERROR, engine);
                        respond(text,ticket,false);
                    });
                }
                public void finished() {}
            };
            if (settings.getInt("asr_engine", 0) == 3) {
                if (captured != null) {
                    if (activation != null) DiagnosticLog.event(DiagnosticJournal.Event.WAKE_GIGA_HANDOFF_MS,
                        SystemClock.elapsedRealtime() - activation.detectedAt(),activeWake);
                    gigaAm.startFromPcm(waiting,listener,captured);
                } else gigaAm.start(waiting, listener);
                return;
            }
            Path model = VerifiedModelInstaller.active(getFilesDir().toPath().resolve("speech-models")); if (model == null) throw new IllegalStateException();
            if(captured!=null)speech.startFromPcm(model,listener,waiting,captured);
            else speech.start(model, listener, waiting);
        } catch (Exception missing) { if(captured!=null)captured.close();respond("Не удалось подготовить распознавание речи. Повторите запрос.", ticket,false); }
    }
    private void handleAppSelection(String text,int ticket){
        long now=SystemClock.elapsedRealtime();int choice=appSelection.select(text,now);
        if(choice==-2){appSelection.clear();options=null;respond("Хорошо, не открываю.",ticket,false);return;}
        if(choice>=0){AppRegistry.App chosen=appSelection.list(now).get(choice);String phrase=appSelection.phrase(now);appSelection.clear();options=null;open(chosen,phrase,"voice");return;}
        if(choice==-3){options=null;process(text,ticket);return;}
        if(PhoneCommands.parse(text,true)!=null && !text.toLowerCase(Locale.ROOT).matches(".*(?:перв|втор|трет|четвер|пят|последн).*")){appSelection.clear();options=null;process(text,ticket);return;}
        options=new ArrayList<>(appSelection.list(now));String message="Уточните номер или название приложения, либо скажите отмена.";update(message);speak(message,ticket,()->listen(ticket));
    }
    static int option(String text) { String value = text.toLowerCase(Locale.ROOT).trim(); String[] names = {"первый", "второй", "третий", "четвертый", "пятый"}; for (int i = 0; i < names.length; i++) if (value.replace('ё','е').matches("(?:вариант )?(?:" + names[i] + "|" + (i + 1) + ")")) return i; return -1; }
    private boolean locked() { return ((KeyguardManager)getSystemService(KEYGUARD_SERVICE)).isDeviceLocked(); }
    private void process(String text, int ticket) {
        if(pendingPlan!=null){markLocalRoute();String choice=text.toLowerCase(Locale.ROOT).trim();if(choice.matches("да|выполни|выполняй|подтверждаю|согласен|хорошо")){finishPlanConfirmation(true);return;}if(choice.matches("нет|отмена|отмени|стоп|закончили")){finishPlanConfirmation(false);return;}finishPlanConfirmation(false);return;}
        if(pendingMemoryMatches!=null){
            var matches=pendingMemoryMatches;pendingMemoryMatches=null;
            if(text.toLowerCase(Locale.ROOT).matches("отмена|нет|отмени")){respond("Хорошо, ничего не удаляю.",ticket,false,false);return;}
            int index=MemoryCommand.selection(text);
            if(index<0||index>=matches.size()){respond("Не удалось выбрать запись. Повторите запрос.",ticket,false,false);return;}
            confirmMemoryDelete(matches.get(index),ticket);return;
        }
        int blocked=PhoneCommands.blockedVoice(text);
        if(blocked!=0){
            wakeResult(4);
            respond(blocked==1?"Хорошо, ничего не делаю.":"Уточните команду.",ticket,false,false);
            return;
        }
        PersonalPreferences personal=new PersonalPreferences(this);
        String identity=ProfileIdentity.answer(text,personal.name(),personal.address());
        if(identity!=null){markLocalRoute();respond(locked()?"Разблокируйте телефон для просмотра профиля.":identity,ticket,false,false);return;}
        MemoryCommand.Request memoryRequest=MemoryCommand.parse(text);
        if(memoryRequest!=null){markLocalRoute();handleMemoryCommand(memoryRequest,ticket);return;}
        if(MemoryCommand.ambiguousMutation(text)){respond("Для изменения памяти скажите запомни, что, или забудь, что.",ticket,false,false);return;}
        Host screenHost=host;
        update("Думаю…");
        if(ScreenDispatcher.dispatch(this,apps,text,()->valid(ticket)&&host==screenHost,screenHost!=null&&screenHost.voiceOverlay(),reply->respond(reply,ticket,true,false)))return;
        VoiceDiagnostics.route("", "планировщик", "не распознано как запрос к экрану");
        history.submit(text, (id, context) -> {
            if (!valid(ticket)) return; chat = id; dispatch(text,ticket,context);
        }, error -> {
            if (!valid(ticket)) return; chat = "";
            if (LocalArithmetic.answer(text) != null
                    || (!StructuredActionAdapter.requiresPlan(text) && PhoneCommands.parse(text, true) != null)
                    || ConversationMode.parse(text) != 0)
                dispatch(text,ticket,Collections.emptyList());
            else respond(error,ticket,false);
        });
    }
    private void handleMemoryCommand(MemoryCommand.Request request,int ticket){
        if(locked()||host==null){respond("Разблокируйте телефон для работы с памятью.",ticket,false,false);return;}
        if(request.kind()==MemoryCommand.Kind.OPT_OUT||request.kind()==MemoryCommand.Kind.NO_CHANGE){
            respond(request.kind()==MemoryCommand.Kind.OPT_OUT
                ?"Этот разговор не используется для автоматического запоминания."
                :"Память не изменена.",ticket,false,false);
            return;
        }
        if(request.kind()==MemoryCommand.Kind.NEEDS_TARGET){
            respond("Укажите конкретный факт или выберите запись в разделе Память WileyAI.",ticket,false,false);return;
        }
        PersonalPreferences memory=new PersonalPreferences(this);
        if(request.kind()==MemoryCommand.Kind.SAVE){
            confirmMemory("Запомнить: "+request.text(),ticket,()->memory.saveMemory(null,request.text()),"Воспоминание сохранено.");return;
        }
        LIVE.update(ticket,LiveBarState.Stage.MEMORY_SEARCH,"Телефон");
        PersonalPreferences.useMemory(()->switch(request.kind()){
            case PROJECT -> memory.searchMemories(request.text(),"project",5);
            case PREFERENCES -> memory.memories("preference",false,5,0);
            case LIST -> memory.memories("",false,5,0);
            default -> memory.memories();
        },records->{
            if(valid(ticket)&&!locked())showMemoryCommand(request,records,ticket);
            else if(valid(ticket))respond("Разблокируйте телефон для работы с памятью.",ticket,false,false);
        },message->{if(valid(ticket))respond(message,ticket,false,false);});
    }
    private void showMemoryCommand(MemoryCommand.Request request,java.util.List<PersonalPreferences.Memory> records,int ticket){
        if(request.kind()!=MemoryCommand.Kind.FORGET){
            String result=records.isEmpty()?"Подходящих воспоминаний пока нет.":"Помню: "+android.text.TextUtils.join(". ",records.stream().map(PersonalPreferences.Memory::text).toArray(String[]::new));
            if(records.isEmpty())respond(result,ticket,false,false);
            else respond(result,"Помню: "+records.get(0).text()+(records.size()>1?". Остальные записи на экране.":""),ticket,false,false);
            return;
        }
        java.util.List<PersonalPreferences.Memory> matches=new java.util.ArrayList<>();
        for(var record:records)if(MemoryCommand.matches(record.text(),request.text()))matches.add(record);
        if(matches.isEmpty()){respond("Подходящее воспоминание не найдено.",ticket,false,false);return;}
        if(matches.size()==1){confirmMemoryDelete(matches.get(0),ticket);return;}
        pendingMemoryMatches=matches.subList(0,Math.min(5,matches.size()));
        StringBuilder prompt=new StringBuilder("Нашла несколько записей. Скажите номер или отмена. ");
        for(int i=0;i<pendingMemoryMatches.size();i++)prompt.append(i+1).append(": ").append(pendingMemoryMatches.get(i).text()).append(". ");
        answer=prompt.toString();update("Выберите воспоминание");speak(answer,ticket,()->listen(ticket));
    }
    private void confirmMemoryDelete(PersonalPreferences.Memory record,int ticket){
        confirmMemory("Удалить воспоминание: "+record.text(),ticket,()->new PersonalPreferences(this).removeMemory(record),"Воспоминание удалено.");
    }
    private void confirmMemory(String prompt,int ticket,Runnable action,String success){
        Host surface=host;
        if(surface==null||!valid(ticket))return;
        pendingPlan=approved->{
            if(!valid(ticket))return;
            if(!approved){respond("Отменено.",ticket,false,false);return;}
            if(locked()){respond("Разблокируйте телефон для работы с памятью.",ticket,false,false);return;}
            LIVE.update(ticket,LiveBarState.Stage.MEMORY_WRITE,"Телефон");
            PersonalPreferences.useMemory(()->{action.run();return true;},unused->{if(valid(ticket))respond(success,ticket,false,false);},
                message->{if(valid(ticket))respond(message,ticket,false,false);});
        };
        java.util.function.Consumer<Boolean> expected=pendingPlan;
        surface.confirm(prompt,approved->{if(valid(ticket)&&pendingPlan==expected)finishPlanConfirmation(approved);});
        LIVE.update(ticket,LiveBarState.Stage.CONFIRM,"Телефон");
        answer=prompt;update("Подтвердите: «да» или «отмена»");
        speak(prompt+". Подтвердите: да или отмена.",ticket,()->listen(ticket));
    }
    private void dispatch(String text,int ticket,List<LocalChatRepository.Message> context) {
            if (!valid(ticket)) return;
            String calculation = LocalArithmetic.answer(text);
            if (calculation != null) {
                markLocalRoute();
                respond(calculation, ticket);
                return;
            }
            PhoneCommands.Action action = StructuredActionAdapter.requiresPlan(text)?null:PhoneCommands.parse(text, true);
            int mode=ConversationMode.parse(text);
            if(mode!=0||action!=null)markLocalRoute();
            if(mode==ConversationMode.START){conversation=true;respond("Давай поговорим. Скажи, что тебя интересует. Чтобы закончить, скажи «закончили».",ticket);return;}
            if(mode==ConversationMode.END){conversation=false;respond("Хорошо, закончили. Позови меня, когда понадоблюсь.",ticket,false);return;}
            if (action != null) {
                LIVE.update(ticket, action.kind.startsWith("media") ? LiveBarState.Stage.MEDIA_COMMAND : LiveBarState.Stage.EXECUTING, "Телефон");
                if (action.kind.equals("open")) { if (locked()) { respond("Разблокируйте телефон для открытия приложения.", ticket); return; } openTarget(action.value, ticket); }
                else if(action.kind.equals("media_search")||action.kind.equals("media_play_search")){
                    if(locked()||host==null){respond("Разблокируйте телефон для поиска музыки и видео.",ticket);return;}
                    update("Ищу музыку или видео…");
                    MediaNavigation.executeDetailed(this,action,intent->{if(!valid(ticket)||host==null||locked())throw new IllegalStateException();launched=true;host.launch(intent);},(display,spoken)->respond(display,spoken,ticket),videos->{
                        if(!valid(ticket)||host==null)return;videoOptions=videos;host.videos(videos);
                        LIVE.update(ticket, LiveBarState.Stage.CONFIRM, "YouTube");
                        answer="1. "+videos.get(0).title()+"\n"+videos.get(0).channel();update("Включить найденное видео?");
                        speak("Нашла: "+videos.get(0).title()+". Включить? Скажи «да», номер другого варианта или «отмена».",ticket,()->listen(ticket));
                    });
                }
                else {
                    java.util.function.Consumer<Intent> openPlayer=locked()?null:intent->{if(!valid(ticket)||host==null||locked())throw new IllegalStateException();launched=true;host.launch(intent);};
                    TurnTiming timing=turnTiming;
                    PhoneActionCore.execute(this,action,text,openPlayer,()->valid(ticket),new PhoneActionReply(){
                        @Override public void result(String display,String spoken){respondWithOutcome(display,spoken,2);}
                        @Override public void confirmed(String display,String spoken){respondWithOutcome(display,spoken,1);}
                        private void respondWithOutcome(String display,String spoken,int status){
                            if(valid(ticket)&&timing!=null)timing.capture(DiagnosticJournal.Event.TURN_ACTION_OUTCOME,status);
                            respond(display,spoken,ticket);
                        }
                    });
                }
            } else if (locked()) respond("Разблокируйте телефон для разговора с моделью. Время, музыка и громкость доступны сразу.", ticket);
            else if (text.toLowerCase(Locale.ROOT).matches(".*на (?:пк|компьютере)[.! ]*$")) respond("Сейчас я управляю телефоном. Режим компьютера доступен в приложении.", ticket);
            else {
                try {
                    wakeResult(3);
                    ModelManager manager=new ModelManager(this);
                    boolean earlySpeech=settings.getBoolean(VerifiedVoiceText.SETTING,false)&&settings.getBoolean("assistant_spoken",true)
                        &&manager.selected()==BrainProvider.Kind.LOCAL&&!manager.automatic()
                        &&!StructuredActionAdapter.shouldPlan(text)&&!StructuredActionAdapter.requiresPlan(text)
                        &&(StructuredActionAdapter.isNonAction(text)||BrainRouting.simple(text));
                    if(!earlySpeech&&(manager.automatic()||manager.toolsAllowed()||manager.selected()==BrainProvider.Kind.ACCOUNT_OAUTH)){
                        Host surface=host;brain.generate(context,new BrainController.Host(){
                            public boolean active(){return valid(ticket);}
                            public void state(String value){if(valid(ticket))update(value);}
                            public void phase(LiveBarState.Stage stage,String source){if(valid(ticket))LIVE.update(ticket,stage,source);}
                            public void failure(ProviderStatus.Failure failure){if(valid(ticket)){LIVE.update(ticket,LiveBarState.failure(failure.code),"");respond(failure.getMessage(),ticket);}}
                            public void confirm(String plan,java.util.function.Consumer<Boolean> reply){if(!valid(ticket)||surface==null){reply.accept(false);return;}pendingPlan=reply;surface.confirm(plan,approved->{if(valid(ticket)&&pendingPlan==reply)finishPlanConfirmation(approved);});answer=plan;update("Подтвердите план: «да» или «отмена»");speak(plan+". Выполнить? Скажите да или отмена.",ticket,()->listen(ticket));}
                            public void launch(Intent intent){if(!valid(ticket)||surface==null||locked())throw new IllegalStateException();launched=true;surface.launch(intent);}
                            public void done(String value){if(!valid(ticket))return;VoiceDiagnostics.answer(ticket, "получен");respond(value,ticket);}
                            public void error(String value){if(!valid(ticket))return;VoiceDiagnostics.answer(ticket, value.contains("отмен") ? "отменён" : "ошибка модели");respond(value,ticket);}
                            public void finished(){}
                        },turnTiming==null?new TurnTiming():turnTiming);return;
                    }
                    TurnTiming timing=turnTiming;
                    if(timing!=null){timing.intent(3);timing.route(4);}
                    boolean gateway=GatewayClient.enabled(this),remote=CloudChat.enabled(this);Path model = gateway||remote?null:LlmModels.readActive(getFilesDir().toPath().resolve("llm-models")); if (!gateway&&!remote&&model == null) { respond("Установите разговорную модель или подключите облачный чат в разделе «Компоненты». Команды телефону уже доступны.", ticket); return; }
                    String source = gateway ? "WileyAI Gateway" : remote ? "Облако" : "Телефон · " + model.getFileName();
                    if(gateway||remote)LIVE.update(ticket,LiveBarState.Stage.REMOTE,source);
                    update(gateway?"Отвечаю через WileyAI Gateway…":remote?"Отвечаю через выбранный облачный сервис…":"Отвечаю на телефоне…");
                    LocalLlm.Listener listener = new LocalLlm.Listener() {
                        private boolean first;
                        public void phase(LiveBarState.Stage stage) { if (valid(ticket)) LIVE.update(ticket, stage, source); }
                        public void state(String text) { if (valid(ticket)) update(text); }
                        public void partial(String text) { if (valid(ticket)) {
                            if(!first&&!text.isEmpty()){first=true;LIVE.update(ticket, LiveBarState.Stage.GENERATING, source);if(timing!=null)timing.mark(DiagnosticJournal.Event.TURN_MODEL_FIRST_MS);}
                            answer = text; update("Отвечаю…");
                        } }
                        public void done(String text, boolean stopped) { if (valid(ticket)) respond(text.isEmpty() ? "Не удалось получить ответ. Повторите вопрос." : text, ticket,true,!(gateway&&remoteGateway.savedResponse())); }
                        public void error(String text) { if (valid(ticket)) { LIVE.update(ticket, LiveBarState.Stage.ERROR, source); respond(text, ticket); } }
                        public void failure(ProviderStatus.Failure failure) { if(valid(ticket)){LIVE.update(ticket,LiveBarState.failure(failure.code),source);respond(failure.getMessage(),ticket);} }
                        public void interrupted(String text) { if(valid(ticket)){LIVE.update(ticket,LiveBarState.Stage.PARTIAL,source);respond(text+"\n\n[Частичный ответ сохранён]",ticket,true,!(gateway&&remoteGateway.savedResponse()));} }
                        public void finished() {}
                    };
                    if(gateway||remote){
                        if(timing!=null)timing.mark(DiagnosticJournal.Event.TURN_MODEL_BEGIN_MS);
                        if(gateway)remoteGateway.generate(chat,context,listener);else cloud.generate(context,listener);
                    }else{
                        PersonalPreferences personal=new PersonalPreferences(this);
                        if(personal.memoryEnabled())LIVE.update(ticket,LiveBarState.Stage.MEMORY_SEARCH,"Телефон");
                        PersonalPreferences.useMemory(()->personal.localResponseContext(text),localContext->{
                            if(!valid(ticket))return;
                            if(locked()){respond("Разблокируйте телефон для разговора с моделью.",ticket);return;}
                            LIVE.update(ticket,LiveBarState.Stage.MODEL,source);
                            if(timing!=null)timing.mark(DiagnosticJournal.Event.TURN_MODEL_BEGIN_MS);
                            if(earlySpeech&&settings.getBoolean(VerifiedVoiceText.SETTING,false)&&settings.getBoolean("assistant_spoken",true)){
                                String outputRule="\nЭтот ответ будет озвучен. Пиши только видимый ответ обычными словами, без разметки, инструментов, скрытых инструкций и рассуждений. "
                                    +"Помести весь текст ответа между "+VerifiedVoiceText.OPEN+" и "+VerifiedVoiceText.CLOSE+".";
                                streamedReply=new StreamingLocalReply(ticket,timing,source,chat);
                                llm.generate(model,LocalLlm.prompt(context,localContext+outputRule),VerifiedVoiceText.GRAMMAR,streamedReply);
                            }else llm.generate(model,LocalLlm.prompt(context,localContext),listener);
                        },message->{if(valid(ticket))respond(message,ticket);});
                    }
                } catch (Exception missing) { respond("Не удалось открыть разговорную модель. Проверьте её в приложении.", ticket); }
            }
    }
    private void wakeResult(int code){
        if(activeWake!=0)DiagnosticLog.event(DiagnosticJournal.Event.WAKE_RESULT,code,activeWake);
    }
    private void markLocalRoute(){
        wakeResult(2);
        if(turnTiming!=null){turnTiming.intent(1);turnTiming.route(1);}
    }
    private void openTarget(String target, int ticket) {
        apps.resolve(target, matches -> {
            if (!valid(ticket)) return;
            if (matches.size() == 1) { open(matches.get(0)); return; }
            if (matches.size() > 1) { options = new ArrayList<>(matches.subList(0, Math.min(5, matches.size()))); appSelection.offer(options,SystemClock.elapsedRealtime(),target); if (host != null) host.choices(options); StringBuilder prompt = new StringBuilder("Какое приложение? "); for (int i = 0; i < options.size(); i++) prompt.append(i+1).append(": ").append(options.get(i).label()).append(". "); prompt.append("Скажите номер."); speak(prompt.toString(), ticket, () -> listen(ticket)); return; }
            String url = target.matches("(?i)^https?://[^\\s]+$") ? target : "";
            if (url.isEmpty()) {
                List<AppRegistry.App> suggestions=AppRegistry.suggest(apps.entries(),target);
                if(!suggestions.isEmpty()){
                    options=new ArrayList<>(suggestions);appSelection.offer(options,SystemClock.elapsedRealtime(),target);if(host!=null)host.choices(options);
                    StringBuilder prompt=new StringBuilder(options.size()==1?"Нашла похожее приложение. Скажите да или отмена. ":"Есть похожие названия. ");for(int i=0;i<options.size();i++)prompt.append(i+1).append(": ").append(options.get(i).label()).append(". ");prompt.append("Скажите номер или выберите на экране.");
                    speak(prompt.toString(),ticket,()->listen(ticket));return;
                }
                respond("Приложение не найдено. Скажите его название иначе или добавьте название в «Команды → Мои приложения».", ticket); return;
            }
            try { Uri uri = Uri.parse(url); if (uri.getHost() == null || uri.getUserInfo() != null || locked() || host == null) throw new IllegalStateException(); launched = true; host.launch(new Intent(Intent.ACTION_VIEW, uri)); respond("Открываю сайт на телефоне.", ticket); } catch (Exception failed) { launched = false; respond("Не удалось открыть сайт. Проверьте адрес и разблокируйте телефон.", ticket); }
        });
    }
    private void open(AppRegistry.App app) { open(app,"",""); }
    private void open(AppRegistry.App app,String phrase,String source) {
        int ticket = cycle; if (!valid(ticket)) return;
        if (locked() || host == null) { respond("Разблокируйте телефон и повторите команду открытия.", ticket); return; }
        try {
            ComponentName component = new ComponentName(app.packageName(), app.activity()); ActivityInfo actual = getPackageManager().getActivityInfo(component, 0);
            if (!actual.enabled || !actual.exported || !actual.applicationInfo.enabled) throw new IllegalStateException();
            Intent intent = new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER).setComponent(component).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_RESET_TASK_IF_NEEDED);
            long requestedAt=System.currentTimeMillis();launched = true; host.launch(intent); if(!phrase.isEmpty())main.postDelayed(()->rememberVerifiedLaunch(app,phrase,source,requestedAt),2500); respond("Открываю «" + app.label() + "» на телефоне.", ticket);
        } catch (Exception failed) { launched = false; respond("Не удалось открыть приложение. Проверьте его доступность.", ticket); }
    }
    private void rememberVerifiedLaunch(AppRegistry.App app,String phrase,String source,long requestedAt){
        try{
            android.app.AppOpsManager ops=(android.app.AppOpsManager)getSystemService(APP_OPS_SERVICE);
            if(ops.checkOpNoThrow(android.app.AppOpsManager.OPSTR_GET_USAGE_STATS,android.os.Process.myUid(),getPackageName())!=android.app.AppOpsManager.MODE_ALLOWED)return;
            android.app.usage.UsageStatsManager usage=(android.app.usage.UsageStatsManager)getSystemService(USAGE_STATS_SERVICE);
            android.app.usage.UsageEvents events=usage.queryEvents(requestedAt,System.currentTimeMillis()+1);android.app.usage.UsageEvents.Event event=new android.app.usage.UsageEvents.Event();boolean observed=false;
            while(events.hasNextEvent()){events.getNextEvent(event);if(event.getEventType()==android.app.usage.UsageEvents.Event.ACTIVITY_RESUMED&&app.packageName().equals(event.getPackageName())&&app.activity().equals(event.getClassName()))observed=true;}
            if(!observed)return;ActivityInfo info=getPackageManager().getActivityInfo(new ComponentName(app.packageName(),app.activity()),0);if(!info.enabled||!info.exported||!info.applicationInfo.enabled)return;
            new AppNameMemory(settings).record(phrase,app,source);
        }catch(Exception ignored){ /* No verified launch means no learning. */ }
    }
    private void playVideo(YoutubeSearch.Video video,int ticket){
        if(!valid(ticket)||locked()||host==null){respond("Разблокируйте телефон для запуска видео.",ticket,false);return;}
        speech.cancel();voice.stop();videoOptions=null;
        MediaNavigation.playDetailed(this,video,intent->{if(!valid(ticket)||host==null||locked())throw new IllegalStateException();launched=true;host.launch(intent);},(display,spoken)->respond(display,spoken,ticket));
    }
    private void respond(String text,int ticket){respond(text,ticket,true);}
    private void respond(String display,String spoken,int ticket){respond(display,spoken,ticket,true,true);}
    private void finishPlanConfirmation(boolean approved){java.util.function.Consumer<Boolean> callback=pendingPlan;pendingPlan=null;recognitionEpoch++;speech.cancel();gigaAm.cancel();voice.stop();voiceEpoch++;if(host!=null)host.choices(Collections.emptyList());if(callback!=null)callback.accept(approved);}
    private void respond(String text, int ticket,boolean more){respond(text,ticket,more,true);}
    private void respond(String text, int ticket,boolean more,boolean saveHistory) { respond(text,text,ticket,more,saveHistory); }
    private void respond(String text,String spoken,int ticket,boolean more,boolean saveHistory) {
        if(!valid(ticket))return;
        recordResponse(text,ticket,saveHistory);
        update("Ответ готов");
        speak(spoken,ticket,()->{if(valid(ticket)){VoiceDiagnostics.tts(ticket,"завершена");afterResponse(ticket,more);}});
    }
    private void recordResponse(String text,int ticket,boolean saveHistory){
        wakeResult(6);
        if(turnTiming!=null)turnTiming.mark(DiagnosticJournal.Event.TURN_REPLY_READY_MS);
        answer=text;options=null;
        if(saveHistory)history.reply(chat,text);
        VoiceDiagnostics.answer(ticket,"получен");
    }
    private void afterResponse(int ticket,boolean more){
        if(!valid(ticket))return;
        turns++;
        int waiting=ConversationMode.waitMillis(conversation,settings.getBoolean("assistant_followup",true),
            settings.getInt("followup_seconds",8),settings.getInt("conversation_seconds",30),turns,SystemClock.elapsedRealtime()-conversationBegan);
        if(!more||launched||waiting==0){finishRequest();return;}
        followup=true;heard="";listen(ticket);
    }

    private void cancelStreamingReply(){
        StreamingLocalReply old=streamedReply;
        streamedReply=null;
        if(old!=null)old.cancel();
    }

    private final class StreamingLocalReply implements LocalLlm.Listener {
        private final int ticket;
        private final TurnTiming timing;
        private final String source;
        private final String chatId;
        private final VerifiedVoiceText verified=new VerifiedVoiceText();
        private LocalVoice.Stream stream;
        private VerifiedVoiceText.Reply latest;
        private int utterance;
        private boolean modelStarted, audible, finalized, outputDone, continuation, more;
        private final Runnable timeout=this::stopOutput;

        StreamingLocalReply(int ticket,TurnTiming timing,String source,String chatId){
            this.ticket=ticket;this.timing=timing;this.source=source;this.chatId=chatId;
        }

        public void phase(LiveBarState.Stage stage){if(valid(ticket)&&!audible)LIVE.update(ticket,stage,source);}
        public void state(String value){if(valid(ticket)&&!audible)update(value);}

        public void partial(String raw){
            if(!valid(ticket)||finalized)return;
            latest=verified.accept(raw,false);
            if(latest.rejected()){
                stopOutput();
                llm.cancel();
                return;
            }
            if(!latest.visible().isEmpty()){
                if(!modelStarted){
                    modelStarted=true;
                    LIVE.update(ticket,LiveBarState.Stage.GENERATING,source);
                    if(timing!=null)timing.mark(DiagnosticJournal.Event.TURN_MODEL_FIRST_MS);
                }
                answer=latest.visible();update(audible?"Отвечаю голосом…":"Отвечаю…");
            }
            offer(latest.speech());
        }

        private void offer(List<String> segments){
            if(segments.isEmpty()||outputDone)return;
            if(locked()||!settings.getBoolean("assistant_spoken",true)){stopOutput();return;}
            if(stream==null){
                utterance=++voiceEpoch;
                stream=voice.beginStream(this::playbackFinished,stage->{
                    if(!valid(ticket)||voiceEpoch!=utterance)return;
                    if(stage==LocalVoice.Stage.PLAYING)audible=true;
                    showSpeechStage(ticket,timing,stage);
                });
                main.postDelayed(timeout,60000);
            }
            for(String segment:segments)stream.offer(segment);
        }

        public void done(String raw,boolean stopped){
            if(!valid(ticket)||finalized)return;
            latest=verified.accept(raw,true);
            boolean complete=!stopped&&latest.complete()&&!latest.rejected();
            if(complete)offer(latest.speech());else stopOutput();
            finalizeReply(complete,latest.visible());
        }

        public void failure(ProviderStatus.Failure failure){
            if(valid(ticket))LIVE.update(ticket,LiveBarState.failure(failure.code),source);
            error("");
        }

        public void interrupted(String raw){
            if(!valid(ticket)||finalized)return;
            latest=verified.accept(raw,true);
            error("");
        }

        public void error(String ignored){
            if(!valid(ticket)||finalized)return;
            stopOutput();
            finalizeReply(false,latest==null?"":latest.visible());
        }

        public void finished(){}

        private void cancel(){
            main.removeCallbacks(timeout);
            if(stream!=null)stream.cancel();
            if(!finalized&&latest!=null&&!latest.visible().isEmpty())
                history.reply(chatId,latest.visible()+"\n\n[Частичный ответ сохранён]");
            finalized=true;
        }

        private void finalizeReply(boolean complete,String text){
            if(!valid(ticket)||finalized)return;
            if(text.isEmpty()){
                finalized=true;
                if(streamedReply==this)streamedReply=null;
                respond("Не удалось получить подтверждённый текст локального ответа.",ticket,false,false);
                return;
            }
            finalized=true;
            more=complete;
            if(!complete)LIVE.update(ticket,LiveBarState.Stage.PARTIAL,source);
            recordResponse(complete?text:text+"\n\n[Частичный ответ сохранён]",ticket,true);
            update(audible&&!outputDone?"Отвечаю голосом…":"Ответ готов");
            if(stream!=null&&!outputDone)stream.finish();else playbackFinished();
        }

        private void stopOutput(){
            if(stream!=null)stream.cancel();
            playbackFinished();
        }

        private void playbackFinished(){
            main.removeCallbacks(timeout);
            outputDone=true;
            if(!valid(ticket)||!finalized||continuation)return;
            continuation=true;
            if(streamedReply==this)streamedReply=null;
            if(audible)VoiceDiagnostics.tts(ticket,"завершена");
            continueAfterTail(SystemClock.elapsedRealtime()+1500);
        }

        private void continueAfterTail(long deadline){
            if(!valid(ticket))return;
            long now=SystemClock.elapsedRealtime(),tail=VoiceTelemetry.captureDelay(now);
            if(locked()||tail>0&&now>=deadline){finishRequest();return;}
            if(tail==0)afterResponse(ticket,more);
            else main.postDelayed(()->continueAfterTail(deadline),Math.min(tail,deadline-now));
        }
    }

    private void speak(String text, int ticket, Runnable after) {
        if (!valid(ticket)) return;
        var status = LIVE.snapshot();
        if (status != null && status.stage().priority < 95)
            LIVE.finish(ticket);
        int utterance = ++voiceEpoch;
        if (!settings.getBoolean("assistant_spoken", true)) { main.postDelayed(() -> { if (valid(ticket)&&voiceEpoch==utterance) {voiceEpoch++;after.run();} }, 2500); return; }
        TurnTiming timing=turnTiming;
        voice.speakTimed(text, () -> main.postDelayed(() -> { if (valid(ticket) && voiceEpoch == utterance) { voiceEpoch++; after.run(); } }, 400),
            stage->{if(valid(ticket)&&voiceEpoch==utterance)showSpeechStage(ticket,timing,stage);});
        main.postDelayed(() -> { if (valid(ticket) && voiceEpoch == utterance) { voiceEpoch++; voice.stop(); after.run(); } }, 60000);
    }
    private void showSpeechStage(int ticket,TurnTiming timing,LocalVoice.Stage stage){
        if(stage==LocalVoice.Stage.PLAYING){
            VoiceDiagnostics.tts(ticket,"начата");
            if(LIVE.snapshot()==null)LIVE.begin(ticket,LiveBarState.Stage.SPEAKING,voice.engineLabel(),SystemClock.elapsedRealtime());
            else if(LIVE.snapshot().stage().priority<95)LIVE.update(ticket,LiveBarState.Stage.SPEAKING,voice.engineLabel());
            update("Отвечаю голосом…");
        }
        if(timing!=null)timing.mark(switch(stage){
            case PREPARE -> DiagnosticJournal.Event.TURN_TTS_PREPARE_MS;
            case SUBMIT -> DiagnosticJournal.Event.TURN_TTS_SUBMIT_MS;
            case SYNTHESIS -> DiagnosticJournal.Event.TURN_TTS_SYNTHESIS_MS;
            case FIRST_AUDIO -> DiagnosticJournal.Event.TURN_TTS_FIRST_AUDIO_MS;
            case PLAYING -> DiagnosticJournal.Event.TURN_TTS_PLAY_START_MS;
        });
    }
    private void finishRequest() {
        if(destroyed||stopping||!engaged)return;
        cancelStreamingReply();
        DiagnosticLog.event(DiagnosticJournal.Event.VOICE_END,0,activeWake);
        LIVE.finish(cycle);
        cycle++;recognitionEpoch++;voiceEpoch++;engaged=false;activeWake=0;activeJournalEventId=null;firstWakeCommand=false;
        quietUntil=SystemClock.elapsedRealtime()+650;
        if(brain!=null)brain.cancel();
        if(pendingPlan!=null)finishPlanConfirmation(false);
        pendingMemoryMatches=null;appSelection.clear();conversation=false;followup=false;options=null;videoOptions=null;
        dropPendingWake(4);
        speech.cancel();gigaAm.cancel();llm.cancel();cloud.cancel();remoteGateway.cancel();voice.stop();
        releaseBluetoothRoute();
        Host previous = host; host = null; if (previous != null) previous.dismiss();
        scheduleWake(650);
    }
    @Override public void onDestroy() {
        cancelStreamingReply();
        DiagnosticLog.lifecycle(DiagnosticJournal.Event.HANDSFREE_DESTROY,desired(this)?1:0);
        WakeComparison.stop("foreground_service_stopped");
        AcousticDiagnostics acoustic = AcousticDiagnostics.current();
        if (acoustic != null) acoustic.stop("foreground_service_stopped");
        destroyed=true;cycle++;recognitionEpoch++;dropPendingWake(4);
        if(brain!=null)brain.close();if(pendingPlan!=null)finishPlanConfirmation(false);
        if (current == this) {
            current = null;
            LIVE.clear();
            ACTIVATION.stopped();
            android.util.Log.i("WileyActivation", "foreground=false desired=" + desired(this));
        }
        pendingHost = null;pendingWindowWake=0;
        Host previous = host; host = null; if (!failed && previous != null) previous.dismiss();
        if (audioWatch != null) audioWatch.close();
        main.removeCallbacksAndMessages(null); wake.close(); speech.close(); gigaAm.close(); llm.close(); cloud.close();remoteGateway.close();voice.close(); apps.close(); history.close(); if (lock != null && lock.isHeld()) lock.release();
        releaseBluetoothRoute();
        if (!failed) lastState = desired(this) ? "Голосовая служба остановлена" : "Голосовая активация выключена";
        stopForeground(STOP_FOREGROUND_REMOVE); super.onDestroy();
        if (restartAfterStop) recover(getApplicationContext(), false);
    }
    @Override public IBinder onBind(Intent intent) { return null; }
    @Override public void onTrimMemory(int level){super.onTrimMemory(level);if(level>=TRIM_MEMORY_RUNNING_LOW)SpeechRuntime.trim();}
}
