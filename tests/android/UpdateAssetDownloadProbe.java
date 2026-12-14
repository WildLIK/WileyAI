package ru.wildlik.wileyai.mobile;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;

public final class UpdateAssetDownloadProbe {
    public static void main(String[] args) throws Exception {
        Path part = Path.of(args[0]);
        try {
            UpdateAssetDownload.copy(new InputStream() {
                private boolean read;
                @Override public int read(byte[] bytes) throws IOException {
                    if (read) throw new IOException("disconnected");
                    read = true;
                    bytes[0] = 'a';
                    bytes[1] = 'b';
                    return 2;
                }
                @Override public int read() { throw new UnsupportedOperationException(); }
            }, part, 0, 5, () -> false, ignored -> {});
            throw new AssertionError("Expected network interruption");
        } catch (UpdateAssetDownload.InterruptedTransfer expected) {
            check(Files.readString(part).equals("ab"));
        }
        long offset = UpdateAssetDownload.responseOffset(206, "bytes 2-4/5", "identity", 2, 5);
        copy(part, offset, "cde");
        check(Files.readString(part).equals("abcde"));

        offset = UpdateAssetDownload.responseOffset(200, null, null, 2, 5);
        copy(part, offset, "12345");
        check(Files.readString(part).equals("12345"));
        reject(206, "bytes 3-4/5", "identity", 2);
        reject(206, "bytes 2-4/6", "identity", 2);
        reject(206, "bytes 0-4/5", "identity", 0);
        reject(200, null, "gzip", 0);
        try {
            copy(part, 0, "oversize");
            throw new AssertionError("Expected signed size rejection");
        } catch (UpdateAssetDownload.InterruptedTransfer wrong) {
            throw new AssertionError("Oversize must not be resumable", wrong);
        } catch (IOException expected) { }
    }

    private static void copy(Path part, long offset, String body) throws IOException {
        UpdateAssetDownload.copy(new ByteArrayInputStream(body.getBytes(StandardCharsets.US_ASCII)),
                part, offset, 5, () -> false, ignored -> {});
    }

    private static void reject(int status, String range, String encoding, long offset) throws Exception {
        try {
            UpdateAssetDownload.responseOffset(status, range, encoding, offset, 5);
            throw new AssertionError("Unexpected response accepted");
        } catch (IOException expected) { }
    }

    private static void check(boolean value) {
        if (!value) throw new AssertionError("Unexpected update partial contents");
    }
}
