package ru.wildlik.wileyai.mobile;

import com.sun.management.ThreadMXBean;
import java.lang.management.ManagementFactory;
import java.util.Arrays;

/** JVM benchmark of the real PCM copy path; generated samples for byte-level verification only. */
public final class PcmActivationBench {
    public static void main(String[] args) throws Exception {
        int size = 16000 * 8;
        int retained = 8000;
        short[] input = new short[size], output = new short[2048];
        for (int i = 0; i < size; i++) input[i] = (short)(i * 43);
        ThreadMXBean bean = (ThreadMXBean) ManagementFactory.getThreadMXBean();
        bean.setThreadAllocatedMemoryEnabled(true);
        long thread = Thread.currentThread().getId();
        long[] elapsed = new long[900];
        long bytes = 0;
        for (int i = -300; i < elapsed.length; i++) {
            PcmHandoff pipe = new PcmHandoff(size, size);
            pipe.append(input, size);
            long allocated = bean.getThreadAllocatedBytes(thread);
            long started = System.nanoTime();
            pipe.activate(size-retained);
            long duration = System.nanoTime()-started;
            if (i >= 0) {
                elapsed[i] = duration;
                bytes += bean.getThreadAllocatedBytes(thread)-allocated;
            }
            pipe.seal();
            int pos = size-retained;
            for (int n; (n = pipe.read(output, 0)) > 0; pos += n) {
                for (int j = 0; j < n; j++) if (output[j] != input[pos+j]) throw new AssertionError();
            }
            if (pos != size) throw new AssertionError("Dropped PCM");
            pipe.close();
        }
        Arrays.sort(elapsed);
        System.out.printf(java.util.Locale.ROOT,
                "{\"runs\":%d,\"allocated_bytes_per_activation\":%.1f,\"p50_us\":%.3f,\"p95_us\":%.3f}%n",
                elapsed.length, bytes/(double)elapsed.length, elapsed[449]/1000.0, elapsed[854]/1000.0);
    }
}
