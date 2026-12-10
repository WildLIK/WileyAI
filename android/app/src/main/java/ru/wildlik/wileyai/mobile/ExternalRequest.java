package ru.wildlik.wileyai.mobile;

import java.text.Normalizer;
import java.util.regex.Pattern;

final class ExternalRequest {
    private static final Pattern CREDENTIAL = Pattern.compile(
        "\\b(?:sk-[a-z0-9_-]{16,}|(?:gh[pousr]_|github_pat_)[a-z0-9_]{16,}|"
        + "bearer\\s+[a-z0-9._~+/-]{12,}|eyJ[a-z0-9_-]{9,}\\.[a-z0-9_-]{8,}\\.[a-z0-9_-]{8,})\\b"
        + "|-----BEGIN [A-Z ]*PRIVATE KEY-----|https?://[^\\s/@:]+:[^\\s/@]+@"
        + "|\\b(?:пароль|password|api[ _-]?(?:key|ключ)|токен|token)\\s*[:=]\\s*['\"]?[^\\s]{6,}",
        Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CASE);

    private ExternalRequest() {}

    static void validate(String currentUserText) {
        if (currentUserText.isBlank()) throw new IllegalArgumentException("Нет нового сообщения для отправки.");
        if (CREDENTIAL.matcher(Normalizer.normalize(currentUserText, Normalizer.Form.NFKC)).find()) {
            throw new IllegalArgumentException("В сообщении обнаружены учётные данные. Уберите их перед отправкой.");
        }
    }
}
