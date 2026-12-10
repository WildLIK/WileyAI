package ru.wildlik.wileyai.mobile;

import android.content.Context;
import android.os.Debug;
import java.nio.file.Path;
import java.util.concurrent.TimeUnit;
import org.json.JSONArray;
import org.json.JSONObject;

/** Reloads only the application's local model, using a neutral prompt and no user history. */
final class ResourceModelProbe {
    private static final String PROMPT = "<|im_start|>system\nОтветь одним словом. /no_think<|im_end|>\n"
        + "<|im_start|>user\nКак называется столица России?<|im_end|>\n"
        + "<|im_start|>assistant\n<think>\n\n</think>\n\n";

    static String run(Context context) throws Exception {
        Path path = LlmModels.readActive(context.getFilesDir().toPath().resolve("llm-models"));
        if (path == null) throw new IllegalStateException("Local model unavailable on this test device");
        LocalLlmRuntime runtime = LocalLlmRuntime.get(context);
        LocalModelSession.Model model = LocalLlmRuntime.model(path);
        JSONArray measurements = new JSONArray();
        for (int attempt = 0; attempt < 25; attempt++) {
            boolean cold = attempt < 5;
            if (cold) runtime.session.release("benchmark", false);
            long pssBefore = Debug.getPss();
            var request = runtime.session.generate(model, PROMPT, null, ignored -> {}, ignored -> {});
            var output = request.result.get(80, TimeUnit.SECONDS);
            var metrics = output.metrics();
            if (output.stopped() || output.text().isBlank() || metrics.cold() != cold || metrics.firstTokenMs() < 0) {
                throw new AssertionError("Unexpected local model phase or empty output at trial " + attempt);
            }
            measurements.put(new JSONObject().put("cold", metrics.cold()).put("load_ms", metrics.loadMs())
                .put("first_ms", metrics.firstTokenMs()).put("total_ms", metrics.totalMs())
                .put("pss_before_kib", pssBefore).put("pss_after_kib", Debug.getPss()));
        }
        runtime.session.release("benchmark_done", false);
        return measurements.toString();
    }

    private ResourceModelProbe() {}
}
