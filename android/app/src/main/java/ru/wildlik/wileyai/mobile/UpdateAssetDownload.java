package ru.wildlik.wileyai.mobile;

import java.io.EOFException;
import java.io.IOException;
import java.io.InputStream;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.util.function.BooleanSupplier;
import java.util.function.IntConsumer;

final class UpdateAssetDownload {
    static long responseOffset(int status, String range, String encoding, long offset, long size) throws IOException {
        if (encoding != null && !"identity".equalsIgnoreCase(encoding)) {
            throw new IOException("Unexpected update content encoding");
        }
        if (status == 200) return 0;
        if (status == 206 && offset > 0 && offset < size &&
                ("bytes " + offset + "-" + (size - 1) + "/" + size).equals(range)) return offset;
        throw new IOException("Unexpected update content range");
    }

    static final class InterruptedTransfer extends IOException {
        InterruptedTransfer(IOException cause) { super(cause); }
    }

    static void copy(InputStream input, Path part, long offset, long size,
                     BooleanSupplier expired, IntConsumer progress) throws IOException {
        var writeMode = offset > 0 ? StandardOpenOption.APPEND : StandardOpenOption.TRUNCATE_EXISTING;
        try (var output = Files.newOutputStream(part, StandardOpenOption.CREATE, writeMode)) {
            byte[] buffer = new byte[65536];
            long total = offset;
            int lastPercent = -1;
            while (true) {
                if (expired.getAsBoolean()) throw new InterruptedTransfer(new IOException("Download deadline"));
                int count;
                try {
                    count = input.read(buffer);
                } catch (IOException error) {
                    throw new InterruptedTransfer(error);
                }
                if (count < 0) break;
                total += count;
                if (total > size) throw new IOException("Download exceeds signed size");
                output.write(buffer, 0, count);
                int percent = (int) (100 * total / size);
                if (percent != lastPercent) {
                    progress.accept(percent);
                    lastPercent = percent;
                }
            }
            if (total != size) throw new InterruptedTransfer(new EOFException("Update download interrupted"));
        }
    }
}
