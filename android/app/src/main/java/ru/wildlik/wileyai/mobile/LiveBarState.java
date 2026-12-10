package ru.wildlik.wileyai.mobile;

import java.util.Arrays;
import java.util.Comparator;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Objects;

final class LiveBarState {
    enum Stage {
        PERMISSION(100, "Нужен доступ к микрофону", "Разрешите микрофон в настройках приложения."),
        SERVICE(100, "Голосовая служба недоступна", "Проверьте назначение WileyAI цифровым помощником и состояние службы в голосовых настройках."),
        MISSING_MODEL(100, "Нужна голосовая модель", "Установите комплект распознавания в настройках WileyAI."),
        STORAGE(100, "Не хватает места", "Освободите место, затем повторите загрузку в разделе «Центр загрузок»."),
        ERROR(100, "Запрос завершился с ошибкой", "Посмотрите сообщение в интерфейсе и проверьте указанный источник."),
        CONFIRM(95, "Жду подтверждения", "WileyAI ожидает вашего выбора перед выполнением действия."),
        AUTHORIZATION(100, "Нужна авторизация", "Войдите снова или проверьте ключ выбранного источника."),
        QUOTA(100, "Квота провайдера исчерпана", "Проверьте лимиты аккаунта в настройках провайдера."),
        RATE_LIMIT(100, "Ограничение провайдера", "Повторите позднее. Сервер мог указать время ожидания."),
        MODEL_UNAVAILABLE(100, "Модель недоступна", "Проверьте выбранную модель и свободные ресурсы."),
        PARTIAL(100, "Частичный ответ сохранён", "Поток закончился до завершения. Текст можно открыть в чате."),
        STOP_UNCONFIRMED(100, "Остановка не подтверждена", "Движок модели ещё освобождает ресурсы."),
        DISCONNECTED(100, "Связь с компьютером потеряна", "Проверьте, запущена ли WileyAI на компьютере, и повторите запрос."),
        STOPPING(90, "Останавливаю генерацию", "Локальный движок ещё освобождает ресурсы."),
        CANCELLED(90, "Запрос отменён", "Поздние ответы отменённого запроса больше не меняют статус."),
        MIC_BUSY(85, "Микрофон временно занят", "Захват приостановлен. Завершите другой сеанс и проверьте доступ к микрофону."),
        SPEAKING(80, "Озвучиваю ответ", "Началось воспроизведение звука."),
        RECOGNIZING(80, "Распознаю речь", "Кадры переданы речевому распознавателю."),
        LISTENING(75, "Слушаю команду", "Микрофон принимает реплику."),
        PREPARING(72, "Готовлю голосовой сеанс", "Голосовой режим готовит распознавание и микрофон."),
        EXECUTING(70, "Выполняю инструмент", "Действие передано исполнителю."),
        MEDIA_COMMAND(70, "Выполняю медиакоманду", "Проверяется ответ проигрывателя."),
        MEMORY_WRITE(70, "Обновляю память", "Подтверждённое изменение записывается локально."),
        GENERATING(65, "Генерирую ответ", "Получен фрагмент вывода выполняющей запрос модели."),
        MEMORY_SEARCH(63, "Ищу воспоминания", "Отбираются подходящие записи на устройстве."),
        REMOTE(62, "Ожидаю провайдера", "Запрос отправляется выбранному удалённому источнику."),
        MODEL(62, "Ожидаю модель", "Запрос передан локальной модели."),
        LOADING(62, "Загружаю модель в память", "Локальный движок сообщил о холодной загрузке."),
        FALLBACK(78, "Подключаю резервную модель", "Автомаршрут переключил запрос на разрешённый локальный источник до появления ответа."),
        RECONNECTING(78, "Восстанавливаю соединение", "Клиент переподключается к потоку удалённого ответа."),
        ROUTING(60, "Обрабатываю запрос", "WileyAI выбирает способ обработки запроса."),
        DOWNLOAD(40, "Загружаю компоненты", "Загрузка подтверждена менеджером моделей."),
        UPDATE(40, "Проверяю обновления", "Выполняется проверка опубликованной версии."),
        MUSIC(30, "Воспроизводится", "Проигрыватель определён по активной медиасессии."),
        UNKNOWN_MUSIC(30, "Звук из неизвестного источника", "Android обнаружил воспроизведение без доступной медиасессии. Управление источником недоступно."),
        RECOVERING(25, "Возвращаю фоновый вызов", "Голосовая служба восстанавливает прослушивание."),
        WAKE(10, "Жду обращения", "Фоновый распознаватель получает звук."),
        OFF(5, "Фоновый вызов выключен", "Включите голосовую активацию в настройках, если хотите вызывать WileyAI по имени.");

        final int priority;
        final String label;
        final String why;
        Stage(int priority, String label, String why) {
            this.priority = priority;
            this.label = label;
            this.why = why;
        }
    }

    record Status(Stage stage, String source, long request, long started) {
        String label() { return source.isBlank() ? stage.label : stage.label + " · " + source; }
    }

    static Stage failure(ProviderStatus.Code code) {
        return switch (code) {
            case AUTHORIZATION -> Stage.AUTHORIZATION;
            case QUOTA -> Stage.QUOTA;
            case RATE_LIMIT -> Stage.RATE_LIMIT;
            case MODEL_MISSING, RESOURCES -> Stage.MODEL_UNAVAILABLE;
            case CANCELLED -> Stage.CANCELLED;
            case STOP_UNCONFIRMED -> Stage.STOP_UNCONFIRMED;
            default -> Stage.ERROR;
        };
    }

    static Status status(Stage stage, String source) { return new Status(stage, source, 0, 0); }

    static List<Status> order(Status... states) {
        return Arrays.stream(states).filter(Objects::nonNull)
                .sorted(Comparator.comparingInt((Status status) -> status.stage.priority).reversed())
                .collect(java.util.stream.Collectors.toList());
    }

    /** One existing producer, with listeners scoped to visible surfaces. */
    static final class Source {
        private final LinkedHashSet<Runnable> observers = new LinkedHashSet<>();
        private Status current;
        private boolean terminal;
        Status snapshot() { return current; }
        void observe(Runnable callback) { observers.add(callback); }
        void unobserve(Runnable callback) { observers.remove(callback); }
        void changed() { for (Runnable callback : List.copyOf(observers)) callback.run(); }
        void begin(long request, Stage stage, String source, long started) {
            terminal = false;
            set(new Status(stage, source, request, started));
        }
        void update(long request, Stage stage, String source) {
            if (matches(request) && !terminal && current.stage != Stage.STOPPING)
                set(new Status(stage, source, request, current.started));
        }
        boolean matches(long request) { return current != null && current.request == request; }
        boolean terminal() { return current != null && terminal; }
        void end(long request, Stage stage) {
            if (!matches(request)) return;
            if (stage == null) finish(request);
            else {
                if (!terminal) set(new Status(stage, current.source, request, current.started));
                terminal = true;
            }
        }
        void finish(long request) { if (matches(request)) set(null); }
        void clear() { set(null); }
        private void set(Status status) {
            if (Objects.equals(current, status)) return;
            current = status;
            changed();
        }
    }
}
