package ru.wildlik.wileyai.mobile;

import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.SocketTimeoutException;
import java.time.ZonedDateTime;
import java.time.format.DateTimeFormatter;
import java.util.Locale;

/** Typed, content-free reasons shared by the existing Android provider adapters. */
final class ProviderStatus {
    enum Code {
        READY, CHECKING, CONNECTING, LOADING, RUNNING, UNKNOWN,
        OFFLINE, CONNECTION, FIRST_TIMEOUT, NEXT_TIMEOUT, TOTAL_TIMEOUT,
        AUTHORIZATION, RATE_LIMIT, QUOTA, MODEL_MISSING, RESOURCES, CONFIGURATION,
        FORMAT, SERVER, INTERRUPTED, CANCELLED, STOP_UNCONFIRMED, TOOL_NOT_SENT, TOOL_UNKNOWN
    }

    static final class Failure extends IOException {
        final Code code;
        final long retryAfter;
        Failure(Code code) { this(code, -1); }
        Failure(Code code, long retryAfter) {
            super(message(code));
            this.code = code;
            this.retryAfter = retryAfter;
        }
    }

    static Failure http(HttpURLConnection connection, int http) throws IOException {
        if (http == 401 || http == 403 || http == 402) return http(http, null, "");
        String body = "";
        try (InputStream error = connection.getErrorStream()) {
            if (error != null) {
                byte[] bytes = new byte[8192];
                int used = 0;
                while (used < bytes.length) {
                    int count = error.read(bytes, used, bytes.length - used);
                    if (count <= 0) break;
                    used += count;
                }
                body = new String(bytes, 0, used, java.nio.charset.StandardCharsets.UTF_8);
            }
        }
        return http(http, connection.getHeaderField("Retry-After"), body);
    }

    static Failure http(int status, String retry, String body) {
        String detail = body.substring(0, Math.min(body.length(), 8192)).toLowerCase(Locale.ROOT);
        Code code;
        if (status == 401 || status == 403) code = Code.AUTHORIZATION;
        else if (status == 402 || detail.contains("insufficient_quota") || detail.contains("billing_hard_limit")
                || detail.contains("quota_exceeded")) code = Code.QUOTA;
        else if (status == 429) code = Code.RATE_LIMIT;
        else if (detail.contains("out of memory") || detail.contains("insufficient vram") || status == 507) code = Code.RESOURCES;
        else if (status == 404 || detail.contains("model_not_found")) code = Code.MODEL_MISSING;
        else if (status >= 500) code = Code.SERVER;
        else code = Code.CONFIGURATION;
        return new Failure(code, code == Code.RATE_LIMIT || code == Code.SERVER ? retryAfter(retry) : -1);
    }

    private static long retryAfter(String header) {
        if (header == null) return -1;
        try { return Math.multiplyExact(Math.max(0, Long.parseLong(header.trim())), 1000); }
        catch (RuntimeException invalid) {
            try { return Math.max(0, ZonedDateTime.parse(header, DateTimeFormatter.RFC_1123_DATE_TIME)
                    .toInstant().toEpochMilli() - System.currentTimeMillis()); }
            catch (RuntimeException badDate) { return -1; }
        }
    }

    static Failure fromNetwork(IOException error, boolean headersReceived) {
        if (error instanceof Failure classified) return classified;
        if (error instanceof javax.net.ssl.SSLException) return new Failure(Code.CONFIGURATION);
        if (error instanceof java.net.NoRouteToHostException) return new Failure(Code.OFFLINE);
        if (error instanceof SocketTimeoutException) return new Failure(headersReceived ? Code.NEXT_TIMEOUT : Code.FIRST_TIMEOUT);
        if (error instanceof java.net.ConnectException || error instanceof java.net.UnknownHostException)
            return new Failure(Code.CONNECTION);
        return new Failure(Code.INTERRUPTED);
    }

    static long resumeDelay(Failure error, int attempts) {
        if (attempts >= 3) return -1;
        if (error.code == Code.RATE_LIMIT)
            return error.retryAfter >= 0 && error.retryAfter <= 2500 ? Math.max(250, error.retryAfter) : -1;
        if (error.code == Code.SERVER && error.retryAfter > 2500) return -1;
        return switch (error.code) {
            case CONNECTION, INTERRUPTED, FIRST_TIMEOUT, NEXT_TIMEOUT, SERVER ->
                    Math.max(400L * attempts, error.retryAfter);
            default -> -1;
        };
    }

    static String message(Code code) {
        return switch (code) {
            case READY -> "Модель доступна для запроса.";
            case CHECKING -> "Проверяю источник.";
            case CONNECTING -> "Подключаюсь к серверу модели.";
            case LOADING -> "Загружаю модель.";
            case RUNNING -> "Выполняется запрос.";
            case OFFLINE -> "Сеть недоступна. Проверьте подключение.";
            case CONNECTION -> "Не удалось подключиться к серверу модели.";
            case FIRST_TIMEOUT -> "Источник не прислал начало ответа вовремя.";
            case NEXT_TIMEOUT -> "Поток ответа перестал обновляться.";
            case TOTAL_TIMEOUT -> "Достигнуто ограничение времени запроса.";
            case AUTHORIZATION -> "Источник требует входа или действующего ключа.";
            case RATE_LIMIT -> "Провайдер ограничил частоту запросов. Повторите позже.";
            case QUOTA -> "Квота провайдера исчерпана. Проверьте лимит в аккаунте.";
            case MODEL_MISSING -> "Выбранная модель недоступна.";
            case RESOURCES -> "Не хватает ресурсов для модели.";
            case CONFIGURATION -> "Проверьте адрес, сертификат и параметры источника.";
            case FORMAT -> "Провайдер вернул неподдерживаемый формат ответа.";
            case SERVER -> "Сервер модели временно недоступен.";
            case INTERRUPTED -> "Поток ответа прервался.";
            case CANCELLED -> "Запрос остановлен.";
            case STOP_UNCONFIRMED -> "Движок ещё освобождает ресурсы. Остановка не подтверждена.";
            case TOOL_NOT_SENT -> "Ожидание остановлено до передачи действия исполнителю.";
            case TOOL_UNKNOWN -> "Действие было передано, итог неизвестен. Проверьте состояние перед повтором.";
            case UNKNOWN -> "Готовность генерации ещё не подтверждена.";
        };
    }

    private ProviderStatus() {}
}
