package ru.wildlik.wileyai.mobile;

import android.content.Context;
import android.content.ContextWrapper;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;

/** Exercises startup and migration from the preferences that ship in 0.14.45. */
final class FirstRunSetupProbe {
    static String run(Context tests) {
        SharedPreferences state = tests.getSharedPreferences("setup-regression", Context.MODE_PRIVATE);
        Context session = new ContextWrapper(tests) {
            @Override public SharedPreferences getSharedPreferences(String name, int mode) {
                require(name.equals("first-run-setup"), "setup preferences namespace");
                return state;
            }

            @Override public PackageManager getPackageManager() {
                throw new AssertionError("Setup must never inspect package timestamps");
            }
        };
        try {
            state.edit().clear().commit();
            FirstRunSetup setup = new FirstRunSetup(session);
            require(setup.launch() == FirstRunSetup.Launch.OPEN && setup.step() == 0, "fresh install");
            setup.step(2);
            setup = new FirstRunSetup(session);
            require(setup.launch() == FirstRunSetup.Launch.OPEN && setup.step() == 2, "interrupted setup or update");
            setup.finish();
            setup = new FirstRunSetup(session);
            require(setup.launch() == FirstRunSetup.Launch.NONE && setup.step() == 0, "explicit completion after restart");
            setup.step(0);
            require(new FirstRunSetup(session).launch() == FirstRunSetup.Launch.OPEN, "manual reopening");
            setup.finish();

            state.edit().clear().putBoolean("finished", true).commit();
            setup = new FirstRunSetup(session);
            require(setup.launch() == FirstRunSetup.Launch.OFFER, "ambiguous 0.14.45 completion");
            setup.step(0);
            require(new FirstRunSetup(session).launch() == FirstRunSetup.Launch.OPEN, "accepted migration resumes at welcome");
            setup.step(3);
            setup = new FirstRunSetup(session);
            require(setup.launch() == FirstRunSetup.Launch.OPEN && setup.step() == 3, "migration keeps the step");
            setup.finish();
            require(new FirstRunSetup(session).launch() == FirstRunSetup.Launch.NONE, "migration offer does not reappear");

            state.edit().clear().putBoolean("finished", true).commit();
            setup = new FirstRunSetup(session);
            require(setup.launch() == FirstRunSetup.Launch.OFFER, "legacy offer before skip");
            setup.finish();
            require(new FirstRunSetup(session).launch() == FirstRunSetup.Launch.NONE, "explicit skip dismisses the legacy offer");

            state.edit().clear().commit();
            require(new FirstRunSetup(session).launch() == FirstRunSetup.Launch.OPEN, "reinstall with fresh preferences");
            return "fresh install, reinstall, persisted step, legacy upgrade, explicit skip, manual reopening";
        } finally {
            state.edit().clear().commit();
        }
    }

    private static void require(boolean valid, String scenario) {
        if (!valid) throw new AssertionError(scenario);
    }
}
