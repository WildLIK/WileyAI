package ru.wildlik.wileyai.mobile;

public final class ModelResourcePolicyProbe {
    private static final long GIB = 1024L * 1024 * 1024;

    private static void expect(boolean pass) {
        if (!pass) throw new AssertionError();
    }

    public static void main(String[] args) {
        var healthy = new ModelResourcePolicy.Signals(false, true, 0, 3 * GIB, false);
        var powerSave = new ModelResourcePolicy.Signals(true, true, 0, 3 * GIB, false);
        var hot = new ModelResourcePolicy.Signals(false, true, 3, 3 * GIB, false);
        var lowMemory = new ModelResourcePolicy.Signals(false, true, 0, GIB / 2, true);
        var screenOff = new ModelResourcePolicy.Signals(false, false, 0, 3 * GIB, false);
        expect(ModelResourcePolicy.idleMillis("eco", healthy, false, true) == 60_000);
        expect(ModelResourcePolicy.idleMillis("balanced", healthy, false, true) == 180_000);
        expect(ModelResourcePolicy.idleMillis("balanced", healthy, true, true) == 300_000);
        expect(ModelResourcePolicy.idleMillis("quality", healthy, true, true) == 900_000);
        expect(ModelResourcePolicy.idleMillis("quality", healthy, true, false) == 75_000);
        expect(ModelResourcePolicy.idleMillis("quality", powerSave, true, true) == 45_000);
        expect(ModelResourcePolicy.idleMillis("quality", hot, true, true) == 10_000);
        expect(ModelResourcePolicy.idleMillis("quality", lowMemory, true, true) == 10_000);
        expect(!ModelResourcePolicy.allowPreload("balanced", screenOff));
        expect(!ModelResourcePolicy.allowPreload("eco", healthy));
        expect(!ModelResourcePolicy.allowPreload("quality", hot));
        expect(ModelResourcePolicy.allowPreload("balanced", healthy));
    }
}
