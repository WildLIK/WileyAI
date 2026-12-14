package ru.wildlik.wileyai.mobile;

import android.Manifest;
import android.app.Activity;
import android.content.pm.PackageManager;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.util.Log;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.util.concurrent.Executors;

/** Built only into the local, separately installed N02 diagnostic APK. */
public final class WakeProbeActivity extends Activity {
    private static final String QA = "ru.wildlik.wileyai.mobile.n02diag";
    private static final long WINDOW_MS = 7000;
    private static final long INIT_MS = 15000;
    private final Handler main = new Handler(Looper.getMainLooper());
    private WakeEngine wake;
    private Button start;
    private TextView status;
    private boolean foreground;
    private boolean ready;
    private long trial;
    private int outcome;
    private Path model;
    private final Runnable budget = () -> {
        if (wake != null) {
            outcome = ready ? 2 : 3;
            mark(4, outcome);
            wake.pause(() -> {});
        }
    };

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        if (!QA.equals(getPackageName())) { finish(); return; }
        status = new TextView(this);
        status.setText("Модель готовится");
        start = new Button(this);
        start.setText("Начать пробу");
        start.setEnabled(false);
        start.setOnClickListener(v -> {
            if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED)
                requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, 1);
            else begin();
        });
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setPadding(24, 24, 24, 24);
        layout.addView(status);
        layout.addView(start);
        setContentView(layout);
        var worker = Executors.newSingleThreadExecutor();
        worker.execute(() -> {
            boolean valid = false;
            Path destination = getFilesDir().toPath().resolve("wake-probe-model");
            try {
                unpack("wake-probe-model", destination);
                valid = true;
            } catch (IOException ignored) {
                // Refuse to start with an incomplete model.
            } finally { worker.shutdown(); }
            boolean installed = valid;
            runOnUiThread(() -> {
                if (isDestroyed()) return;
                if (installed) model = destination;
                status.setText(installed ? "Готово к пробе" : "Модель недоступна");
                start.setEnabled(installed);
            });
        });
    }

    private void unpack(String asset, Path destination) throws IOException {
        String[] entries = getAssets().list(asset);
        if (entries != null && entries.length != 0) {
            Files.createDirectories(destination);
            for (String entry : entries) unpack(asset + "/" + entry, destination.resolve(entry));
        } else {
            try (var source = getAssets().open(asset)) {
                Files.copy(source, destination, StandardCopyOption.REPLACE_EXISTING);
            }
        }
    }

    private void begin() {
        if (!foreground || model == null || wake != null) return;
        // Arm no recording feature and start no assistant or STT.
        WakeActivationJournal.setEnabled(this, false);
        WakeSettings.setWakeEngine(this, WakeSettings.ENGINE_VOSK);
        if (AcousticDiagnostics.current() != null || H2Shadow.active() ||
                WakeComparison.forBlock(WakePhrase.SHORT) != null || !DiagnosticLog.enabled()) {
            status.setText("Недоступен числовой режим");
            return;
        }
        start.setEnabled(false);
        trial = SystemClock.elapsedRealtimeNanos();
        outcome = 0;
        ready = false;
        wake = new WakeEngine(this);
        mark(1, 0);
        wake.start(model, WakePhrase.SHORT, () -> {
            ready = true;
            mark(2, 0);
            status.setText("Окно захвата открыто");
            main.removeCallbacks(budget);
            main.postDelayed(budget, WINDOW_MS);
        }, true, (candidate, pcm) -> {
            if (pcm != null) pcm.close();
            outcome = 1;
            mark(3, candidate.detectedAt());
        }, error -> {
            outcome = 4;
            mark(4, outcome);
        }, this::finishTrial);
        main.postDelayed(budget, INIT_MS);
    }

    private void finishTrial() {
        main.removeCallbacks(budget);
        WakeEngine finished = wake;
        if (finished == null) return;
        wake = null;
        finished.close();
        // Queue the marker after the journal writer has processed WakeEngine's final events.
        DiagnosticLog.preview(ignored -> {
            mark(5, outcome);
            if (!isDestroyed()) {
                status.setText(outcome == 1 ? "Кандидат принят" : "Проба завершена");
                start.setEnabled(true);
            }
        });
    }

    private void mark(int stage, long value) {
        long a = SystemClock.elapsedRealtimeNanos();
        long wall = System.currentTimeMillis();
        long b = SystemClock.elapsedRealtimeNanos();
        Log.i("WileyN02", "N02_PROBE " + trial + " " + stage + " " + a + " " +
                wall + " " + b + " " + value);
    }

    @Override protected void onResume() { super.onResume(); foreground = true; }
    @Override protected void onPause() {
        foreground = false;
        main.removeCallbacks(budget);
        if (wake != null) {
            outcome = 5;
            mark(4, outcome);
            wake.pause(() -> {});
        }
        super.onPause();
    }
}
