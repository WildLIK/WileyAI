package ru.wildlik.wileyai.mobile;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.attribute.FileTime;

public final class DiagnosticExportCacheProbe {
    public static void main(String[] args) throws Exception {
        Path cache = Path.of(args[0]);
        String log = DiagnosticExportCache.LOG, wake = DiagnosticExportCache.WAKE;
        Files.writeString(cache.resolve("other-cache.txt"), "keep");
        String first = DiagnosticExportCache.create(cache, log, path -> Files.writeString(path, "old"));
        String second = DiagnosticExportCache.create(cache, log, path -> Files.writeString(path, "new"));
        String archive = DiagnosticExportCache.create(cache, wake, path -> Files.writeString(path, "archive"));
        check(!first.equals(second));
        Path prior = DiagnosticExportCache.open(cache, first, log);
        check("old".equals(Files.readString(prior)));
        check("new".equals(Files.readString(DiagnosticExportCache.open(cache, second, log))));
        check(DiagnosticExportCache.open(cache, first, wake) == null);
        check(DiagnosticExportCache.open(cache, "../other-cache.txt", log) == null);
        Files.setLastModifiedTime(prior, FileTime.fromMillis(System.currentTimeMillis() - 660000));
        check(DiagnosticExportCache.open(cache, first, log) == null);
        DiagnosticExportCache.prune(cache, null);
        check(!Files.exists(prior));
        try {
            DiagnosticExportCache.create(cache, log, path -> { throw new IOException("cancelled"); });
            throw new AssertionError("Unexpected successful export");
        } catch (IOException expected) {
            try (var files = Files.list(cache)) {
                check(files.noneMatch(path -> path.getFileName().toString().endsWith(".part")));
            }
        }
        DiagnosticExportCache.prune(cache, log);
        check(DiagnosticExportCache.open(cache, second, log) == null);
        check(DiagnosticExportCache.open(cache, archive, wake) != null);
        check(Files.readString(cache.resolve("other-cache.txt")).equals("keep"));
    }

    private static void check(boolean value) {
        if (!value) throw new AssertionError("Diagnostic export cache invariant");
    }
}
