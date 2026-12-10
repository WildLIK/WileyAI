package ru.wildlik.wileyai.mobile;

/** Retention only. Explicit requests and the wake detector have separate owners. */
final class ModelResourcePolicy {
    private static final long MIB = 1024L * 1024;
    // Android PowerManager thermal statuses MODERATE (2) and SEVERE (3).
    private static final int MODERATE = 2, SEVERE = 3;

    record Signals(boolean powerSave, boolean interactive, int thermal, long available, boolean lowMemory) {
        boolean critical() { return lowMemory || available < 768 * MIB || thermal >= SEVERE; }
        boolean constrained() { return powerSave || !interactive || available < 1536 * MIB || thermal >= MODERATE; }
    }

    static long idleMillis(String profile, Signals signals, boolean reused, boolean visible) {
        long preferred = switch (profile) {
            case "eco" -> 60_000;
            case "quality" -> reused ? 900_000 : 480_000;
            default -> reused ? 300_000 : 180_000;
        };
        if (signals.critical()) return 10_000;
        if (signals.constrained()) return Math.min(preferred, 45_000);
        return visible ? preferred : Math.min(preferred, 75_000);
    }

    static boolean allowPreload(String profile, Signals signals) {
        return !profile.equals("eco") && !signals.critical() && !signals.constrained();
    }

    private ModelResourcePolicy() {}
}
