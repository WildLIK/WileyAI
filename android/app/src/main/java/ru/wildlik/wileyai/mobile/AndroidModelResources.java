package ru.wildlik.wileyai.mobile;

import android.app.ActivityManager;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.os.Build;
import android.os.PowerManager;
import java.util.concurrent.CopyOnWriteArrayList;

/** Observe platform signals once for the existing native model owners. */
final class AndroidModelResources {
    private static AndroidModelResources instance;
    private final ActivityManager activity;
    private final PowerManager power;
    private final CopyOnWriteArrayList<Runnable> listeners = new CopyOnWriteArrayList<>();
    volatile boolean visible = true;

    static synchronized AndroidModelResources get(Context context) {
        if (instance == null) instance = new AndroidModelResources(context.getApplicationContext());
        return instance;
    }

    private AndroidModelResources(Context app) {
        activity = app.getSystemService(ActivityManager.class);
        power = app.getSystemService(PowerManager.class);
        if (power != null && Build.VERSION.SDK_INT >= 29) {
            power.addThermalStatusListener(status -> changed());
        }
        var filter = new IntentFilter(PowerManager.ACTION_POWER_SAVE_MODE_CHANGED);
        filter.addAction(Intent.ACTION_SCREEN_OFF);
        filter.addAction(Intent.ACTION_SCREEN_ON);
        var receiver = new BroadcastReceiver() {
            @Override public void onReceive(Context context, Intent intent) { changed(); }
        };
        if (Build.VERSION.SDK_INT >= 33) app.registerReceiver(receiver, filter, Context.RECEIVER_NOT_EXPORTED);
        else app.registerReceiver(receiver, filter);
    }

    ModelResourcePolicy.Signals snapshot() {
        var memory = new ActivityManager.MemoryInfo();
        if (activity != null) activity.getMemoryInfo(memory);
        int thermal = power != null && Build.VERSION.SDK_INT >= 29 ? power.getCurrentThermalStatus() : 0;
        return new ModelResourcePolicy.Signals(power != null && power.isPowerSaveMode(),
            power == null || power.isInteractive(), thermal, memory.availMem, memory.lowMemory);
    }

    void subscribe(Runnable listener) { listeners.add(listener); }

    void visibility(boolean value) {
        if (visible == value) return;
        visible = value;
        changed();
    }

    private void changed() { for (Runnable listener : listeners) listener.run(); }
}
