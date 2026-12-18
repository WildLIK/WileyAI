package ru.wildlik.wileyai.mobile;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;

import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLException;
import java.security.cert.CertificateException;

/** Pinned PC transport. Never retries a request after its body may have been sent. */
final class PcGateway {
    private volatile String lastWorkingHost = "";
    volatile HttpsURLConnection activeChat;
    private HttpsURLConnection open(JSONObject config, String host, String path, String method) throws Exception {
        if (!SettingsRepository.privateIp(host)) throw new Exception("Недопустимый адрес");
        return PinnedTls.open(host, config.getInt("port"), config.getString("fingerprint"), path, method, config.optString("token", ""));
    }
    interface ConnectionWork<T> { T run(HttpsURLConnection connection) throws Exception; }
    <T> T withConnection(JSONObject config, String path, String method, ConnectionWork<T> work) throws Exception {
        SettingsRepository.validateProfile(config, !path.equals("/pair"));
        JSONArray hosts = config.getJSONArray("hosts");
        Exception last = null;
        List<String> ordered = new ArrayList<>();
        for (int i = 0; i < hosts.length(); i++) if (hosts.getString(i).equals(lastWorkingHost)) ordered.add(lastWorkingHost);
        for (int i = 0; i < hosts.length(); i++) if (!ordered.contains(hosts.getString(i))) ordered.add(hosts.getString(i));
        for (String host : ordered) {
            HttpsURLConnection connection = null;
            try { connection = open(config, host, path, method); T result = work.run(connection); lastWorkingHost = host; return result; }
            catch (ApiException e) { throw e; }
            catch (Exception e) { last = e; }
            finally { if (connection != null) connection.disconnect(); }
        }
        if (last instanceof SSLException || (last != null && last.getCause() instanceof CertificateException)) throw new Exception("Сертификат компьютера не совпал. Создайте новый код на компьютере.");
        throw new Exception("Не удалось подключиться к компьютеру. Проверьте, что WileyAI включён и устройства находятся в одной сети Wi-Fi или Tailscale.");
    }
    static final class ApiException extends Exception { ApiException(String message) { super(message); } }
    static byte[] read(InputStream input, int maximum) throws Exception {
        try (InputStream source = input; ByteArrayOutputStream output = new ByteArrayOutputStream()) {
            byte[] block = new byte[8192]; int n;
            while ((n = source.read(block)) != -1) { if (output.size() + n > maximum) throw new Exception("Ответ слишком большой"); output.write(block, 0, n); }
            return output.toByteArray();
        }
    }
    static void checked(HttpsURLConnection c) throws Exception {
        int code = c.getResponseCode();
        if (code < 200 || code >= 300) {
            String message = "Ошибка компьютера (" + code + ")";
            try { message = new JSONObject(new String(read(c.getErrorStream(), 32768), StandardCharsets.UTF_8)).optString("detail", message); } catch (Exception ignored) {}
            throw new ApiException(message);
        }
    }
    byte[] request(JSONObject config, String path, String method, byte[] body, String contentType) throws Exception {
        return withConnection(config, path, method, c -> {
            if (path.equals("/ping")) { c.setConnectTimeout(2000); c.setReadTimeout(3000); }
            if (body != null) {
                c.setDoOutput(true); c.setRequestProperty("Content-Type", contentType); c.setFixedLengthStreamingMode(body.length);
                c.connect(); // TLS and pin verification happen before the request body is sent.
                try {
                    try (OutputStream out = c.getOutputStream()) { out.write(body); }
                    checked(c); return read(c.getInputStream(), 15 * 1024 * 1024);
                } catch (ApiException e) { throw e; }
                catch (Exception e) { throw new ApiException("Связь прервалась во время запроса. Проверьте результат в WileyAI перед повтором."); }
            }
            checked(c); return read(c.getInputStream(), 15 * 1024 * 1024);
        });
    }
    /** One explicit observation. A challenge is consumed by at most one POST. */
    final class ScreenRead {
        private volatile boolean cancelled;
        private volatile HttpsURLConnection active;
        static final long TIMEOUT_MS = 8_000;
        private final long deadline = System.nanoTime() + java.util.concurrent.TimeUnit.MILLISECONDS.toNanos(TIMEOUT_MS);

        void cancel() {
            cancelled = true;
            HttpsURLConnection connection = active;
            if (connection != null) connection.disconnect();
        }

        private JSONObject exchange(JSONObject config, String route, JSONObject payload) throws Exception {
            return exchange(config, route, payload, 4096);
        }

        private JSONObject exchange(JSONObject config, String route, JSONObject payload, int maximum) throws Exception {
            return withConnection(config, route, payload == null ? "GET" : "POST", connection -> {
                active = connection;
                try {
                    int left = (int) java.util.concurrent.TimeUnit.NANOSECONDS.toMillis(deadline - System.nanoTime());
                    if (cancelled || left <= 0) throw new ApiException("Запрос экрана отменён или истёк.");
                    connection.setConnectTimeout(Math.min(left, 2500));
                    connection.setReadTimeout(Math.min(left, 4000));
                    if (payload != null) {
                        byte[] bytes = payload.toString().getBytes(StandardCharsets.UTF_8);
                        connection.setDoOutput(true);
                        connection.setRequestProperty("Content-Type", "application/json");
                        connection.setFixedLengthStreamingMode(bytes.length);
                        connection.connect();
                        if (cancelled) throw new ApiException("Запрос экрана отменён.");
                        try (OutputStream out = connection.getOutputStream()) { out.write(bytes); }
                        catch (Exception exception) { throw new ApiException("Связь прервалась. Запрос не повторялся."); }
                    }
                    try {
                        checked(connection);
                        String answer = new String(read(connection.getInputStream(), maximum), StandardCharsets.UTF_8);
                        if (cancelled || System.nanoTime() >= deadline) throw new ApiException("Запрос экрана отменён или истёк.");
                        return new JSONObject(answer);
                    } catch (ApiException exception) {
                        throw exception;
                    } catch (Exception exception) {
                        if (payload != null) throw new ApiException("Связь прервалась. Запрос не повторялся.");
                        throw exception;
                    }
                } finally {
                    active = null;
                }
            });
        }

        JSONArray initiative(JSONObject config) throws Exception {
            JSONArray items = exchange(config, "/api/initiative", null, 96 * 1024).getJSONArray("events");
            if (items.length() > 10) throw new ApiException("Слишком много предложений.");
            return items;
        }

        void initiativeDecision(JSONObject config, String id, String action) throws Exception {
            if (!id.matches("[0-9a-f]{32}")) throw new ApiException("Некорректное предложение.");
            exchange(config, "/api/initiative/events/" + id, new JSONObject().put("action", action));
        }

        private JSONObject capability(JSONObject config) throws Exception {
            JSONObject offer = exchange(config, "/api/device-context/capabilities", null);
            if (offer.optInt("version", -1) != 1
                    || !"paired_lan_tls".equals(offer.optString("connection"))) {
                throw new ApiException("Компьютер не поддерживает эту версию контекста экрана.");
            }
            return offer;
        }

        JSONObject handoff(JSONObject config) throws Exception {
            String ticket = capability(config).optString("handoff_ticket", "");
            if (!ticket.matches("[0-9a-f]{32}")) throw new ApiException("На ПК нет действующего предложения сводки.");
            JSONObject value = exchange(config, "/api/device-context/handoff", new JSONObject().put("ticket", ticket));
            String summary = value.optString("summary");
            if (value.optInt("version", -1) != 1 || !value.optString("conversation_id").matches("[0-9a-f]{32}")
                    || summary.isBlank() || summary.length() > 500) throw new ApiException("Компьютер вернул неизвестный формат сводки.");
            return value;
        }

        String window(JSONObject config) throws Exception {
            String ticket = capability(config).optString("ticket", "");
            if (!ticket.matches("[0-9a-f]{32}")) {
                throw new ApiException("На компьютере откройте сеанс экрана и разрешите доступ этому телефону.");
            }
            JSONObject value = exchange(config, "/api/device-context/request",
                    new JSONObject().put("version", 1).put("capability", "screen.active_window").put("ticket", ticket));
            String app = value.optString("app"), title = value.optString("title");
            if (value.optInt("version", -1) != 1 || !"windows_foreground".equals(value.optString("source"))
                    || app.isBlank() || app.length() > 120 || title.length() > 120) {
                throw new ApiException("Компьютер вернул неизвестный формат контекста.");
            }
            return app + " · " + title;
        }
    }

    interface StreamListener {
        void delta(String value);
        void stage(String value);
        void done(String value);
        default void speechMode(String mode, String preference) {}
        default void speechResult(String spoken) {}
    }
    void stream(JSONObject config, byte[] data, StreamListener listener) throws Exception {
        withConnection(config, "/api/chat", "POST", c -> {
            c.setDoOutput(true); c.setRequestProperty("Content-Type", "application/json"); c.setFixedLengthStreamingMode(data.length);
            c.connect(); activeChat = c;
            try {
                try (OutputStream out = c.getOutputStream()) { out.write(data); }
                checked(c); boolean complete = false; int events = 0, characters = 0;
                try (BufferedReader reader = new BufferedReader(new InputStreamReader(c.getInputStream(), StandardCharsets.UTF_8))) {
                    String line;
                    while ((line = reader.readLine()) != null) {
                        if (!line.startsWith("data: ")) continue;
                        if (++events > 100000 || line.length() > 1000000 || (characters += line.length()) > 15 * 1024 * 1024) throw new ApiException("Ответ слишком большой");
                        JSONObject event = new JSONObject(line.substring(6));
                        switch (event.optString("type")) {
                            case "delta": listener.delta(event.optString("text")); break;
                            case "stage": listener.stage(event.optString("text")); break;
                            case "speech_mode": listener.speechMode(event.optString("mode"), event.optString("preference", "brief")); break;
                            case "speech_result": JSONObject action = event.optJSONObject("action"); listener.speechResult(action == null ? "" : action.optString("spoken")); break;
                            case "done":
                                complete = true; JSONObject message = event.optJSONObject("message");
                                listener.done(message == null ? null : message.optString("content")); break;
                            case "error": throw new ApiException(event.optString("text", "Не удалось получить ответ"));
                        }
                    }
                }
                if (!complete) throw new ApiException("Ответ прервался. Проверьте подключение и откройте чат заново.");
            } catch (ApiException e) { throw e; }
            catch (Exception e) { throw new ApiException("Ответ прервался. Проверьте результат на компьютере перед повтором."); }
            finally { activeChat = null; }
            return null;
        });
    }
}
