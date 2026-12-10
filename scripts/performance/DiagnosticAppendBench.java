package ru.wildlik.wileyai.mobile;

import java.nio.file.Files;
import java.util.Arrays;

/** Measures saturated log writes in a temporary file, without user diagnostic events. */
public final class DiagnosticAppendBench {
    public static void main(String[] args) throws Exception {
        var work = Files.createTempDirectory("wiley-diagnostic-bench-");
        var file = work.resolve("journal.txt");
        long now = System.currentTimeMillis();
        String line = now + "|1|PCM_ACCEPTED_SAMPLES|16000\n";
        long[] times = new long[50];
        try {
            Files.writeString(file, line.repeat((DiagnosticJournal.MAX_BYTES - 40) / line.length()));
            var journal = new DiagnosticJournal(file);
            journal.append(now, 1, DiagnosticJournal.Event.VOICE_BEGIN, 0);
            for (int i = 0; i < times.length; i++) {
                long start = System.nanoTime();
                journal.append(now, 1, DiagnosticJournal.Event.PCM_DELIVERED_SAMPLES, i);
                times[i] = (System.nanoTime() - start) / 1000;
                if (journal.size() > DiagnosticJournal.MAX_BYTES) throw new AssertionError("Journal size");
            }
            var rows = journal.read(now);
            if (!rows.get(rows.size()-1).endsWith("PCM_DELIVERED_SAMPLES|49")) throw new AssertionError("Last event missing");
            Arrays.sort(times);
            System.out.printf("{\"runs\":%d,\"p50_us\":%d,\"p95_us\":%d}%n", times.length, times[24], times[47]);
        } finally {
            Files.deleteIfExists(file.resolveSibling("journal.txt.tmp"));
            Files.deleteIfExists(file);
            Files.delete(work);
        }
    }
}
