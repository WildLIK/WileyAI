const stages = {
  permission: [100, "Микрофон недоступен", "Проверьте разрешение микрофона и выбранное устройство в настройках."],
  micBusy: [100, "Микрофон не открылся", "Проверьте, подключён ли выбранный микрофон и не занят ли он другим приложением."],
  disconnected: [100, "Соединение потеряно", "Поток ответа прервался. Проверьте подключение и повторите запрос."],
  failed: [100, "Запрос завершился с ошибкой", "Посмотрите сообщение в чате и проверьте доступность текущего источника."],
  partial: [100, "Частичный ответ сохранён", "Поток закончился до завершения генерации. Полученный текст доступен в истории чата."],
  authorization: [100, "Нужна авторизация", "Войдите заново или проверьте ключ и доступ к выбранной модели."],
  quota: [100, "Квота провайдера исчерпана", "Проверьте лимиты в аккаунте провайдера."],
  rateLimit: [100, "Провайдер ограничил частоту", "Повторите запрос позднее."],
  modelMissing: [100, "Модель недоступна", "Проверьте, установлена ли выбранная модель и доступны ли ей ресурсы."],
  stopUnknown: [100, "Остановка не подтверждена", "Ядро ещё освобождает ресурсы или связь с ним прервана."],
  stopping: [90, "Останавливаю запрос", "Ожидаю подтверждения остановки от ядра."],
  cancelled: [90, "Запрос отменён", "Генерация для этого запроса остановлена."],
  speaking: [80, "Озвучиваю ответ", "Началось воспроизведение звука."],
  recognizing: [80, "Распознаю речь", "Записанные кадры переданы распознавателю."],
  recovering: [78, "Восстанавливаю соединение", "Провайдер повторно подключается к потоку ответа."],
  listening: [75, "Слушаю команду", "Микрофон принимает реплику."],
  preparing: [72, "Готовлю голосовой сеанс", "Голосовой режим ещё готовит нужные компоненты."],
  executing: [70, "Обрабатываю команду", "Запрос передан обработчику системного действия."],
  memorySearch: [64, "Ищу воспоминания", "Отбираю записи, относящиеся к текущему запросу и разрешённые для выбранного источника."],
  memoryConfirm: [70, "Ожидаю подтверждения", "Изменение памяти требует подтверждения."],
  routing: [60, "Обрабатываю запрос", "WileyAI определяет, какой обработчик нужен."],
  model: [62, "Ожидаю первый фрагмент", "Запрос передан локальному серверу. Он может загружать модель или обрабатывать ввод."],
  remote: [62, "Ожидаю провайдера", "Запрос передан выбранному провайдеру. Первый фрагмент ответа ещё не получен."],
  generating: [65, "Генерирую ответ", "Получен первый фрагмент ответа модели."],
  fallback: [78, "Подключаю резервную модель", "Маршрутизатор выбрал разрешённое подключение до появления ответа."],
  downloading: [40, "Загружаю компоненты", "Загрузка подтверждена менеджером моделей."],
  migrating: [40, "Переношу данные", "Менеджер хранилища перемещает данные между каталогами."],
  updating: [40, "Проверяю обновления", "Менеджер обновлений проверяет опубликованную версию."],
  music: [30, "Воспроизводится музыка", "Источник определён по активной медиасессии."],
  unknownMusic: [30, "Воспроизводится звук", "Активное воспроизведение обнаружено без доступной медиасессии."],
  wake: [10, "Жду обращения", "Голосовой режим ожидает новую реплику."],
  off: [5, "Голосовой режим выключен", "Автоматическое прослушивание в этом окне выключено."],
  done: [0, "", ""],
} as const;

export type LiveStatus = {
  stage: keyof typeof stages;
  source: string;
  id?: string;
  startedAt?: number;
  progress?: { current: number; total: number };
  cancellable?: boolean;
  retryAfter?: number;
};

export function turnStatus(status: LiveStatus) {
  const [priority, label, why] = stages[status.stage];
  const progress = status.progress;
  return { priority, label, why, progress: progress && progress.total > 0 &&
    progress.current >= 0 && progress.current <= progress.total
    ? Math.floor(progress.current * 100 / progress.total) : undefined };
}

export function liveOrder(statuses: (LiveStatus | null)[]) {
  return statuses.filter((status): status is LiveStatus => !!status && status.stage !== "done")
    .sort((a, b) => turnStatus(b).priority - turnStatus(a).priority);
}

const terminal = new Set(["cancelled", "failed", "disconnected", "done", "partial",
  "authorization", "quota", "rateLimit", "modelMissing", "stopUnknown"]);

export function turnFinished(stage: LiveStatus["stage"]) { return terminal.has(stage); }

export function providerStage(code: string | undefined, saved: boolean): LiveStatus["stage"] {
  if (saved) return "partial";
  if (code === "authorization") return "authorization";
  if (code === "quota") return "quota";
  if (code === "rate_limit") return "rateLimit";
  if (code === "model_missing" || code === "resources") return "modelMissing";
  if (["offline", "connection", "connect_timeout", "interrupted"].includes(code || "")) return "disconnected";
  return "failed";
}

export function applyTurn(previous: LiveStatus | null, next: LiveStatus, begin = false) {
  if (begin) return next;
  if (!previous || previous.id !== next.id || terminal.has(previous.stage)) return previous;
  if (previous.stage === next.stage && previous.source === next.source) return previous;
  return { ...next, source: next.source || previous.source, startedAt: previous.startedAt };
}
