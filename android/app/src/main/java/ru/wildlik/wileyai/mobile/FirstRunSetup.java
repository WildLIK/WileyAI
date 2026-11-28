package ru.wildlik.wileyai.mobile;

import android.content.Context;
import android.content.SharedPreferences;

/** Persisted separately so reopening setup doesn't reset any feature preferences. */
final class FirstRunSetup {
    enum Launch { OPEN, OFFER, NONE }
    static final int LAST = 4;
    private final SharedPreferences prefs;

    FirstRunSetup(Context context) { prefs = context.getSharedPreferences("first-run-setup", Context.MODE_PRIVATE); }

    Launch launch() {
        if (prefs.contains("step")) return Launch.OPEN;
        if (prefs.getBoolean("finished_by_user", false)) return Launch.NONE;
        // 0.14.45 reused the legacy flag for both an explicit choice and an automatic skip.
        return prefs.getBoolean("finished", false) ? Launch.OFFER : Launch.OPEN;
    }

    int step() { return Math.min(LAST, Math.max(0, prefs.getInt("step", 0))); }
    void step(int next) { prefs.edit().putInt("step", next).apply(); }
    void finish() { prefs.edit().putBoolean("finished_by_user", true).remove("step").apply(); }
}
