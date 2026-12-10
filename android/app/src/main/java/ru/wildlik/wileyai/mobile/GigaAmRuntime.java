package ru.wildlik.wileyai.mobile;

import android.app.ActivityManager;
import android.content.*;
import android.content.res.Configuration;
import java.io.IOException;
import java.nio.file.Path;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.atomic.AtomicBoolean;

/** Application-scoped ASR cache; no Activity, utterance or listener is retained when a request ends. */
final class GigaAmRuntime implements ComponentCallbacks2 {
    private static GigaAmRuntime instance;
    private final Context app;
    private final AndroidModelResources resources;
    final GigaAmSession session;
    private GigaAmRuntime(Context context) {
        app = context.getApplicationContext();
        resources = AndroidModelResources.get(app);
        session = new GigaAmSession(new GigaAmSherpa(), () -> memory(app),
            ModelResourcePolicy.idleMillis(profile(), resources.snapshot(), false, resources.visible), this::observe);
        resources.subscribe(this::profileChanged);
        app.registerComponentCallbacks(this);
    }
    static synchronized GigaAmRuntime get(Context context) { if (instance == null) instance = new GigaAmRuntime(context); return instance; }
    static synchronized void releaseIfCreated(String reason) { if (instance != null) instance.session.release(reason, false); }
    /** Panel-open preload; no-op unless GigaAM is the selected engine and the model is installed. */
    static void preloadIfSelected(Context context) {
        if (context.getSharedPreferences("wiley-mobile", Context.MODE_PRIVATE).getInt("asr_engine", 0) != 3) return;
        get(context).prepare();
    }
    static GigaAmSession.Memory memory(Context context) throws IOException {
        ActivityManager manager = (ActivityManager)context.getSystemService(Context.ACTIVITY_SERVICE);
        if (manager == null) throw new IOException("Не удалось проверить свободную память телефона");
        ActivityManager.MemoryInfo m = new ActivityManager.MemoryInfo(); manager.getMemoryInfo(m);
        return new GigaAmSession.Memory(m.availMem, m.totalMem, m.lowMemory);
    }
    static GigaAmSession.Model model(Path directory) throws IOException {
        Path real = directory.toRealPath();
        String identity = real + "|" + GigaAmModel.ENCODER.bytes();
        return new GigaAmSession.Model(identity, real.resolve(GigaAmModel.ENCODER.name()).toString(),
            real.resolve(GigaAmModel.DECODER.name()).toString(), real.resolve(GigaAmModel.JOINER.name()).toString(),
            real.resolve(GigaAmModel.TOKENS.name()).toString());
    }
    private String profile() {
        return app.getSharedPreferences("wiley-mobile", Context.MODE_PRIVATE).getString("stt_memory_profile", "balanced");
    }
    private long idleMillis() {
        return ModelResourcePolicy.idleMillis(profile(), resources.snapshot(), session.reusedRecently(), resources.visible);
    }
    void profileChanged() { session.idleTimeout(idleMillis()); }
    private void observe(GigaAmSession.Metrics metrics) {
        android.util.Log.i("WileyAsr", metrics.safeLine());
        if (!"unloaded".equals(metrics.result())) profileChanged();
    }
    /** Model weights may be prepared before the user speaks; failures surface at recognition time. */
    boolean prepare() {
        if (!ModelResourcePolicy.allowPreload(profile(), resources.snapshot()) || LocalLlmRuntime.hasWorkIfCreated()) return false;
        try {
            Path active = GigaAmModelManager.activeModel(app);
            return active != null && session.prepareIfIdle(model(active));
        }
        catch (IOException missing) { /* Honest error surfaces when the engine is actually used. */ }
        return false;
    }
    GigaAmSession.Ticket recognize(float[] samples, int sampleRate, double audioMs) throws IOException {
        Path active = GigaAmModelManager.activeModel(app);
        if (active == null) throw new IOException("Модель GigaAM v3 не установлена. Установите её в «Компоненты → Голос → Распознавание».");
        profileChanged();
        return session.recognize(model(active), samples, sampleRate, audioMs);
    }
    CompletableFuture<Void> probe(AtomicBoolean cancel) throws IOException {
        Path active = GigaAmModelManager.activeModel(app);
        if (active == null) throw new IOException("Модель GigaAM v3 не установлена");
        return session.probe(model(active), cancel);
    }
    String diagnostic() {
        GigaAmSession.Metrics last = session.latest();
        String retention = " · удержание: " + idleMillis() / 1000 + " с";
        return (last == null ? "Распознаваний GigaAM ещё не было" : last.safeLine()) + retention;
    }
    @Override public void onTrimMemory(int level) {
        if (level == TRIM_MEMORY_UI_HIDDEN) resources.visibility(false);
        else if (level == TRIM_MEMORY_RUNNING_LOW || level == TRIM_MEMORY_RUNNING_CRITICAL || level >= TRIM_MEMORY_MODERATE)
            session.release("memory_pressure", false);
    }
    @Override public void onLowMemory() { session.release("low_memory", false); }
    @Override public void onConfigurationChanged(Configuration configuration) {}
}
