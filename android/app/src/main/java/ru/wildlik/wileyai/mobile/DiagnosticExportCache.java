package ru.wildlik.wileyai.mobile;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.time.Duration;
import java.util.UUID;

/** One cache file per temporary share grant, with no predictable path for the next export. */
final class DiagnosticExportCache {
    static final String LOG = "log.txt";
    static final String WAKE = "wake-journal.zip";
    private static final String PREFIX = "wileyai-share-";
    private static final long TTL_MS = Duration.ofMinutes(10).toMillis();

    @FunctionalInterface interface Writer { void write(Path path) throws IOException; }

    static synchronized String create(Path cache, String name, Writer writer) throws IOException {
        prune(cache, null);
        String id = UUID.randomUUID().toString().replace("-", "");
        Path target = path(cache, id, name);
        if (target == null) throw new IOException("Unknown diagnostic export");
        Path temporary = Files.createTempFile(cache, PREFIX, ".part");
        try {
            writer.write(temporary);
            Files.move(temporary, target, StandardCopyOption.ATOMIC_MOVE);
            return id;
        } finally {
            Files.deleteIfExists(temporary);
        }
    }

    static Path open(Path cache, String id, String name) throws IOException {
        Path source = path(cache, id, name);
        return source != null && Files.isRegularFile(source) && !expired(source) ? source : null;
    }

    static void remove(Path cache, String id, String name) {
        Path source = path(cache, id, name);
        try { if (source != null) Files.deleteIfExists(source); } catch (IOException ignored) { }
    }

    static synchronized void prune(Path cache, String clear) throws IOException {
        try (var files = Files.newDirectoryStream(cache, PREFIX + "*")) {
            for (Path file : files) {
                String name = file.getFileName().toString();
                if (!name.matches("wileyai-share-[0-9a-f]{32}-(log\\.txt|wake-journal\\.zip)")
                        && !name.matches("wileyai-share-[0-9]+\\.part")) continue;
                if ((clear != null && name.endsWith("-" + clear)) || expired(file)) Files.deleteIfExists(file);
            }
        }
        if (clear == null || LOG.equals(clear)) Files.deleteIfExists(cache.resolve("wileyai-diagnostic-share.txt"));
        if (clear == null || WAKE.equals(clear)) Files.deleteIfExists(cache.resolve("wileyai-wake-journal.zip"));
    }

    private static boolean expired(Path file) throws IOException {
        return System.currentTimeMillis() - Files.getLastModifiedTime(file).toMillis() >= TTL_MS;
    }

    private static Path path(Path cache, String id, String name) {
        if (!id.matches("[0-9a-f]{32}") || (!LOG.equals(name) && !WAKE.equals(name))) return null;
        return cache.resolve(PREFIX + id + "-" + name);
    }
}
