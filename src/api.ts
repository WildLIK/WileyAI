import type { ConversationState, Phase } from "./voice/conversation";
import { validateConnection, type Connection } from "./connection";
import {
  SpeechCooldown,
  SpeechUnavailable,
  retryAfterMs,
} from "./voice/ttsErrors";
const speechCooldown = new SpeechCooldown();

export type ResponseStyle = "default" | "concise" | "stepwise" | "detailed";

export interface Settings {
  ui_theme: "aurora" | "ice" | "ember" | "nebula";
  ui_motion: "full" | "reduced";
  ui_glass: boolean;
  name: string;
  grammatical_gender: "feminine" | "masculine" | "neutral";
  personality: string;
  response_style: ResponseStyle;
  provider: "ollama" | "compatible" | "chatgpt";
  chatgpt_connection: string;
  base_url: string;
  model: string;
  llm_enabled: boolean;
  fast_model: string;
  profile: "eco" | "balanced" | "quality";
  voice_idle_timeout: "profile" | "never" | "1m" | "5m" | "15m";
  context_tokens: number;
  response_tokens: number;
  temperature: number;
  stt_model: "tiny" | "base" | "small" | "gigaam-v3";
  stt_quality: "fast" | "balanced" | "accurate";
  tts_engine: "silero" | "silero_v5_6" | "piper" | "sapi" | "qwen3" | "cloud";
  tts_service: "openrouter" | "routerai" | "compatible";
  tts_base_url: string;
  tts_model: string;
  tts_cloud_voice: string;
  tts_format: "auto" | "mp3" | "pcm" | "wav";
  tts_style: string;
  tts_use_reference: boolean;
  tts_connections?: Partial<
    Record<Settings["tts_service"], Omit<CloudOptions, "tts_service">>
  >;
  tts_saved_voices?: SavedSpeechVoice[];
  openvoice_enabled: boolean;
  openvoice_voice: "mita" | "kind-mita" | "serena" | "custom";
  tts_device: "auto" | "cpu" | "cuda";
  tts_voice: string;
  speak_answers: boolean;
  action_speech: "brief" | "full" | "off";
  memory_suggestions: boolean;
  allow_file_open: boolean;
  allow_app_open: boolean;
  allow_web_open: boolean;
  allow_audio_control: boolean;
  music_player: "auto" | "yandex";
  media_source: string;
  yandex_auto_connect: boolean;
  yandex_auto_play: boolean;
  command_understanding: boolean;
  semantic_commands: boolean;
  intent_gate: boolean;
  task_understanding: boolean;
  plan_understanding: boolean;
  search_enabled: boolean;
  search_provider: "searxng" | "brave";
  search_base_url: string;
  search_filter: "off" | "moderate" | "strict";
  web_read_enabled: boolean;
  web_dns: "system" | "cloudflare";
  weather_enabled: boolean;
  weather_city: string;
  currency_enabled: boolean;
  embedding_enabled: boolean;
  embedding_base_url: string;
  embedding_model: string;
  background_timezone: string;
  quiet_enabled: boolean;
  quiet_start: string;
  quiet_end: string;
  backup_schedule: "off" | "daily" | "weekly";
  backup_time: string;
  backup_weekday: number;
  backup_keep: number;
  audio_input_device_id: string;
  audio_output_device_id: string;
  conversation_silence_ms: number;
  conversation_threshold: number;
  stt_environment: "normal" | "music";
  voice_diagnostics: boolean;
  conversation_listen_while_thinking: boolean;
  conversation_queue_mode: "sequential" | "latest" | "queue";
  conversation_endpoint_mode:
    "auto" | "commands" | "conversation" | "dictation";
  conversation_vad: "auto" | "silero" | "rms";
  conversation_smart_turn: boolean;
  conversation_barge_in: boolean;
  conversation_wake_required: boolean;
  conversation_wake_word: string;
  conversation_max_seconds: number;
  avatar_path: string;
  avatar_motion: boolean;
  avatar_gaze: boolean;
  avatar_music: boolean;
  avatar_expressions: boolean;
  avatar_expression_strength: number;
  avatar_fps: 15 | 30 | 60;
  has_api_key?: boolean;
  api_key?: string;
  has_search_api_key?: boolean;
  search_api_key?: string;
}
export type CloudOptions = Pick<
  Settings,
  | "tts_service"
  | "tts_base_url"
  | "tts_model"
  | "tts_cloud_voice"
  | "tts_format"
  | "tts_style"
  | "tts_use_reference"
>;
export type SpeechSettings = Pick<
  Settings,
  | "tts_engine"
  | "tts_voice"
  | "tts_device"
  | "speak_answers"
  | "action_speech"
  | "openvoice_enabled"
  | "openvoice_voice"
> &
  CloudOptions;
export interface SavedSpeechVoice {
  id: string;
  name: string;
  voice: string;
  service: Settings["tts_service"];
  base_url: string;
  model: string;
}
export function cloudOptions(config: Settings): CloudOptions {
  return {
    tts_service: config.tts_service,
    tts_base_url: config.tts_base_url,
    tts_model: config.tts_model,
    tts_cloud_voice: config.tts_cloud_voice,
    tts_format: config.tts_format,
    tts_style: config.tts_style,
    tts_use_reference: config.tts_use_reference,
  };
}
export interface Message {
  id: string;
  role: string;
  content: string;
  created: string;
  memory_context?: { id: string; content: string; revision: number }[];
  web_search?: WebSearch;
  conversation_id?: string;
  document_context?: DocumentFragment[];
}
export interface DocumentFragment {
  document_id: string;
  name: string;
  offset: number;
  text: string;
  total: number;
  purpose?: "context" | "summary_evidence";
}
export interface ReadingProgress {
  phase: "reading" | "reducing" | "answering";
  current: number;
  total: number;
  text: string;
}
export interface Chat {
  id: string;
  title: string;
  project_id: string | null;
  created: string;
  updated: string;
  messages: number;
}
export interface Project {
  id: string;
  name: string;
  chats: number;
}

export function scoped(route: string, conversationId: string) {
  return (
    route +
    (route.includes("?") ? "&" : "?") +
    "conversation_id=" +
    encodeURIComponent(conversationId)
  );
}
export function scopedRequest(conversationId: string) {
  return <T = unknown>(
    route: string,
    method = "GET",
    body?: unknown,
    signal?: AbortSignal,
  ) => request<T>(scoped(route, conversationId), method, body, signal);
}
export interface WebSearch {
  query: string;
  provider: string;
  checked_at: string;
  partial: boolean;
  results: { title: string; url: string; snippet: string }[];
}
export interface Memory {
  id: string;
  content: string;
  created: string;
  category: "fact" | "preference" | "profile" | "project" | "event" | "person_relation";
  pinned: number;
  updated: string;
  revision: number;
  source_text: string | null;
  status?: "active" | "archived" | "disputed" | "expired";
  expires_at?: string | null;
  entity?: string | null;
  source_kind?: "legacy" | "manual" | "explicit" | "candidate" | "imported";
}
export interface MemoryCandidate {
  id: string;
  content: string;
  category: Memory["category"];
  source_text: string;
  created: string;
}
export interface Doc {
  id: string;
  name: string;
  characters: number;
  scope: "chat" | "project";
  project_id: string | null;
  preview?: string;
}
export interface Job {
  trusted_gguf?: boolean;
  id: string;
  model: string;
  status: string;
  detail: string;
  total: number;
  completed: number;
}
export interface CatalogItem {
  voice?: string;
  id: string;
  name: string;
  kind: string;
  engine: string;
  description: string;
  size: string;
  languages: string;
  source: string;
  license: string;
}
export interface Alias {
  id: string;
  name: string;
  kind: string;
  target: string;
}
export interface VoiceInfo {
  available: boolean;
  gigaam_available?: boolean;
  voices: { name: string; language: string }[];
  installed_stt: string[];
  tts_available: boolean;
  silero_installed: boolean;
  silero_v5_6_installed: boolean;
  qwen3_available: boolean;
  qwen3_installed: boolean;
  qwen3_voices: { name: string; language: string }[];
  piper_available: boolean;
  piper_voices: { name: string; label: string; installed: boolean }[];
}
export interface BackupPreview {
  ticket: string;
  filename: string;
  created: string;
  counts: Record<string, number>;
  current_counts: Record<string, number>;
  pending_suggestions: number;
  current_pending_suggestions: number;
  name: string;
  provider: string;
  model: string;
  base_url: string;
}
declare global {
  interface Window {
    wiley: {
      windowActivity(): Promise<{ visible: boolean; focused: boolean }>;
      onWindowActivity(
        callback: (state: { visible: boolean; focused: boolean }) => void,
      ): () => void;
      connection(): Promise<{ url: string; token: string }>;
      showWindow(view: string): Promise<void>;
      pickFile(kind: string): Promise<string | null>;
      avatarBytes(): Promise<Uint8Array | null>;
      avatarSize(): Promise<{ width: number; height: number }>;
      resizeAvatar(
        size:
          | { width: number; height: number }
          | { scale: number }
          | { deltaWidth: number; deltaHeight: number },
      ): Promise<{ width: number; height: number }>;
      onAvatarSize(
        callback: (size: { width: number; height: number }) => void,
      ): () => void;
      closeAvatarTest(): Promise<void>;
      avatarCapabilities(): Promise<
        import("./avatarBehavior").AvatarCapabilities | null
      >;
      reportAvatarCapabilities(
        value: import("./avatarBehavior").AvatarCapabilities | null,
      ): Promise<void>;
      onAvatarCapabilities(
        callback: (
          value: import("./avatarBehavior").AvatarCapabilities | null,
        ) => void,
      ): () => void;
      watchAvatarPointer(enabled: boolean): Promise<void>;
      onAvatarPointer(
        callback: (value: {
          x: number;
          y: number;
          width: number;
          height: number;
        }) => void,
      ): () => void;
      avatarDemo(): Promise<import("./avatarBehavior").AvatarDemoState>;
      updateAvatarDemo(
        value: import("./avatarBehavior").AvatarDemo | null,
        renew?: boolean,
      ): Promise<import("./avatarBehavior").AvatarDemoState>;
      releaseAvatarDemo(): Promise<void>;
      onAvatarDemo(
        callback: (value: import("./avatarBehavior").AvatarDemoState) => void,
      ): () => void;
      avatarState(): Promise<
        import("./avatarBehavior").AvatarSignal & { revision: number }
      >;
      updateAvatar(
        value: import("./avatarBehavior").AvatarSignal,
      ): Promise<void>;
      onAvatarState(
        callback: (
          value: import("./avatarBehavior").AvatarSignal & { revision: number },
        ) => void,
      ): () => void;
      nextAvatarDisplay(): Promise<void>;
      clickThrough(
        enabled: boolean,
      ): Promise<import("./avatarBehavior").AvatarWindowState>;
      avatarControls(): Promise<import("./avatarBehavior").AvatarWindowState>;
      onAvatarControls(
        callback: (value: import("./avatarBehavior").AvatarWindowState) => void,
      ): () => void;
      hideAvatar(): Promise<void>;
      minimalAvatar(
        enabled: boolean,
      ): Promise<import("./avatarBehavior").AvatarWindowState>;
      setAvatarControlRegions(
        regions: { x: number; y: number; width: number; height: number }[],
      ): Promise<void>;
      quit(): Promise<void>;
      restart(): Promise<void>;
      startup(): Promise<{ available: boolean; enabled: boolean }>;
      setStartup(
        enabled: boolean,
      ): Promise<{ available: boolean; enabled: boolean }>;
      startOllama(): Promise<void>;
      restartSetupBackend(): Promise<Connection>;
      onStorageMove?(callback: (active: boolean) => void): () => void;
      storageInfo(): Promise<{
        root: string;
        drive: string;
        total: number;
        free: number;
        sizes: { models: number; components: number; cache: number };
        categories?: {
          models: string;
          components: string;
          cache: string;
        };
        pending?: string;
        notice?: string;
      }>;
      openStorage(folder?: string): Promise<void>;
      clearStorageCache(): ReturnType<typeof window.wiley.storageInfo>;
      moveStorage(resume?: boolean): Promise<boolean>;
      moveCategory(name: "models" | "components" | "cache"): Promise<boolean>;
      onCoreReady(callback: (info: Connection) => void): void;
      openSoundSettings(): Promise<void>;
      openMicrophoneSettings(): Promise<void>;
      openUpdate(): Promise<void>;
      installUpdate(): Promise<{ error?: string; manual?: boolean; redownload?: boolean }>;
      saveFeedback(description: string): Promise<boolean>;
      googleCalendarLogin(): Promise<void>;
      chatgptLogin(newAccount?: boolean): Promise<void>;
      chatgptUsage(): Promise<void>;
      gmailLogin(): Promise<void>;
      gmailSendLogin(): Promise<void>;
      gmailDraftsLogin(): Promise<void>;
      exportAttachment(options: {
        ticket: string;
        conversationId: string;
        name: string;
      }): Promise<{ path: string } | null>;
      exportMail(options: {
        id: string;
        conversationId: string;
        updated: string;
      }): Promise<{ path: string } | null>;
      exportBackup(): Promise<{ path: string; bytes: number } | null>;
      previewBackup(): Promise<BackupPreview | null>;
      restoreBackup(options: {
        ticket: string;
        connections: boolean;
        aliases: boolean;
      }): Promise<{ recovery_path: string }>;
      onDataRestored(callback: () => void): () => void;
      conversationState(): Promise<ConversationState>;
      acquireConversation(): Promise<string>;
      updateConversation(id: string, phase: Phase): Promise<void>;
      releaseConversation(id: string): Promise<void>;
      stopConversation(): Promise<void>;
      onConversation(callback: (state: ConversationState) => void): () => void;
      onStop(callback: () => void): () => void;
      onReminder(callback: (title: string) => void): () => void;
      onOffline(callback: () => void): () => void;
    };
  }
}
/** A readable message for any thrown value, without the "Error: " prefix. */
export function errorText(error: unknown) {
  return error instanceof Error ? error.message : String(error);
}
/** One error shape for every endpoint: FastAPI detail, validation list, 5xx or plain text. */
async function errorFrom(
  response: Response,
  fallback = "Проверьте введённые параметры",
) {
  const text = await response.text().catch(() => "");
  let detail: unknown;
  try {
    detail = text ? (JSON.parse(text) as { detail?: unknown })?.detail : "";
  } catch {
    detail = undefined;
  }
  if (typeof detail === "string" && detail.trim()) return new Error(detail);
  if (Array.isArray(detail)) {
    const messages = detail
      .map((item: { msg?: unknown } | null) =>
        typeof item?.msg === "string"
          ? item.msg.replace(/^Value error, /, "")
          : "",
      )
      .filter(Boolean);
    if (messages.length) return new Error([...new Set(messages)].join("; "));
  }
  if (response.status >= 500)
    return new Error(
      `Ошибка локального ядра (${response.status}). Повторите действие или перезапустите WileyAI.`,
    );
  return new Error(fallback);
}
let connection: Connection | undefined;
let watchesCore = false;
export async function restartSetupBackend() {
  connection = validateConnection(await window.wiley.restartSetupBackend());
}
function readyConnection(): Connection {
  if (!connection)
    throw new Error(
      "Нет подключения к локальному ядру WileyAI. Перезапустите программу.",
    );
  return connection;
}
export async function init() {
  connection = undefined;
  if (!window.wiley)
    throw new Error("Запустите установленную программу WileyAI.");
  if (!watchesCore && window.wiley.onCoreReady) {
    watchesCore = true;
    window.wiley.onCoreReady((info) => {
      connection = validateConnection(info);
    });
  }
  connection = validateConnection(await window.wiley.connection());
}
async function authenticatedRequest(
  route: string,
  method: string,
  body?: unknown,
  signal?: AbortSignal,
) {
  const connection = readyConnection();
  const multipart = body instanceof FormData;
  const binary = body instanceof Blob;
  const response = await fetch(connection.url + route, {
    method,
    headers: {
      Authorization: "Bearer " + connection.token,
      ...(binary ? { "Content-Type": body.type } : !multipart && body !== undefined
        ? { "Content-Type": "application/json" }
        : {}),
    },
    body:
      body === undefined ? undefined : multipart || binary ? body : JSON.stringify(body),
    signal,
  });
  if (!response.ok) throw await errorFrom(response);
  return response;
}
export async function binaryRequest(route: string, method: string, body: unknown, signal?: AbortSignal) {
  const response = await authenticatedRequest(route, method, body, signal);
  if (response.headers.get("Content-Type")?.split(";")[0] !== "application/octet-stream") {
    throw new Error("Локальное ядро не вернуло файл.");
  }
  return { blob: await response.blob(), headers: response.headers };
}
export async function request<T = unknown>(
  route: string,
  method = "GET",
  body?: unknown,
  signal?: AbortSignal,
): Promise<T> {
  const response = await authenticatedRequest(route, method, body, signal);
  if (response.status === 204) return undefined as T;
  const text = await response.text();
  if (!text) return undefined as T;
  try {
    return JSON.parse(text) as T;
  } catch {
    throw new Error("Локальное ядро вернуло некорректный ответ");
  }
}
export async function audioRequest(
  text: string,
  voice: string,
  signal: AbortSignal,
  engine: Settings["tts_engine"] = "silero",
  device: Settings["tts_device"] = "auto",
  onDevice?: (device: "cpu" | "cuda") => void,
  session_id?: string,
  cloud?: CloudOptions,
  conversion?: Pick<Settings, "openvoice_enabled" | "openvoice_voice">,
  setupPhase?: (phase: string) => void,
  trace?: { turnId: string; firstPcm: (serverMs: number) => void },
): Promise<Blob> {
  const connection = readyConnection();
  signal.throwIfAborted();
  const cooldownKey = JSON.stringify([
    connection.url,
    engine,
    cloud?.tts_base_url,
    cloud?.tts_model,
  ]);
  speechCooldown.check(cooldownKey);
  const request_id = crypto.randomUUID();
  const progress = new AbortController();
  async function watchPhase() {
    if (progress.signal.aborted || signal.aborted || !setupPhase) return;
    try {
      const { phase } = await request<{ phase?: string }>("/voice/setup-synthesis/" + request_id, "GET", undefined, progress.signal);
      if (phase && !progress.signal.aborted && !signal.aborted) setupPhase(phase);
    } catch { /* Progress is optional; the audio request reports its own error. */ }
    if (!progress.signal.aborted) timer = setTimeout(() => void watchPhase(), 350);
  }
  let timer = setupPhase ? setTimeout(() => void watchPhase(), 150) : undefined;
  const cancel = () => {
    void request("/voice/stop", "POST", { request_id }).catch(() => {});
  };
  signal.addEventListener("abort", cancel, { once: true });
  try {
    const response = await fetch(connection.url + "/voice/synthesize", {
      method: "POST",
      headers: {
        Authorization: "Bearer " + connection.token,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        text,
        voice,
        engine,
        device,
        request_id,
        session_id,
        turn_id: trace?.turnId,
        cloud,
        setup_probe: Boolean(setupPhase),
        ...conversion,
      }),
      signal,
    });
    if (!response.ok) {
      const failure = await errorFrom(response, "Ошибка синтеза речи");
      const wait =
        response.status === 429
          ? retryAfterMs(response.headers.get("Retry-After"))
          : 0;
      if (response.status === 429) speechCooldown.limit(cooldownKey, wait);
      throw new SpeechUnavailable(
        failure.message,
        wait,
        response.status === 429,
      );
    }
    const actualDevice = response.headers.get("X-Wiley-TTS-Device");
    const pcm = response.headers.get("X-Wiley-First-PCM-Ms");
    if (trace && pcm && !signal.aborted && /^\d+(?:\.\d+)?$/.test(pcm)) trace.firstPcm(Number(pcm));
    if (actualDevice === "cpu" || actualDevice === "cuda")
      onDevice?.(actualDevice);
    return await response.blob();
  } catch (error) {
    if (error instanceof TypeError && !signal.aborted)
      throw new SpeechUnavailable(
        "Не удалось связаться с сервисом озвучки. Текстовый ответ сохранён; разговор можно продолжить.",
      );
    throw error;
  } finally {
    clearTimeout(timer);
    progress.abort();
    signal.removeEventListener("abort", cancel);
  }
}
export type ModelDataPreview =
  | { location: "local"; model: string }
  | { location: "cloud"; model: string; ticket: string; account: string; destination: string };

export function confirmModelData(preview: ModelDataPreview, contents: string): string | undefined {
  if (preview.location === "local") return undefined;
  if (!preview.ticket || !preview.destination) throw new Error("Не удалось определить назначение данных.");
  const confirmed = window.confirm([
    "Разрешить передачу данных внешней модели для одного ответа?",
    preview.destination, preview.account + " · " + preview.model, "", contents,
  ].join("\n"));
  if (!confirmed) throw new Error("Передача модели отменена.");
  return preview.ticket;
}

export async function stream(
  text: string,
  document_ids: string[],
  signal: AbortSignal,
  onEvent: (event: {
    type: string;
    mode?: string;
    initiative_draft?: { category: "digest" | "feed"; clock?: string | null; timezone?: string | null; topic?: string | null } | null;
    action?: {
      action: string;
      status: string;
      target: string;
      display: string;
      spoken: string;
      details?: Record<string, unknown>;
    };
    emotion?: import("./avatarBehavior").AvatarEmotion;
    gesture?: import("./avatarBehavior").AvatarGesture;
    text?: string;
    message?: Message;
    seconds?: number;
    interpretation_ms?: number;
    queue_ms?: number;
    generator_offset_ms?: number;
    action_begin_ms?: number;
    action_confirmed_ms?: number;
    stage?: "model" | "remote" | "generating" | "fallback" | "recovering" | "memorySearch" | "memoryConfirm";
    code?: string;
    retry_after?: number | null;
    partial_saved?: boolean;
    source?: string;
    model_begin_ms?: number;
    model_first_ms?: number;
    model_tier?: "manual" | "fast" | "selected" | "fast_unavailable";
    llm_ms?: number;
    changed?: string[];
    phase?: ReadingProgress["phase"];
    current?: number;
    total?: number;
  }) => void,
  mode: "text" | "conversation" = "text",
  web_search = false,
  conversation_id?: string,
  full_document = false,
  recognition_id?: string,
  request_id: string = crypto.randomUUID(),
  onStop?: (confirmed: boolean) => void,
) {
  const connection = readyConnection();
  let stopping: Promise<unknown> | undefined;
  const cancel = () => {
    if (!stopping) stopping = request("/chat/stop", "POST", { request_id })
      .then(() => { if (signal.aborted) onStop?.(true); }, () => { if (signal.aborted) onStop?.(false); });
  };
  const body = {
    text, document_ids: [...document_ids], mode, web_search, request_id, conversation_id,
    full_document, recognition_id, timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
  };
  let document_ticket: string | undefined;
  if (body.document_ids.length) {
    const preview = await request<ModelDataPreview & { files: { name: string; characters: number }[] }>(
      "/documents/preflight", "POST", body, signal,
    );
    signal.throwIfAborted();
    const files = preview.files.map(file => JSON.stringify(file.name) + " · " + file.characters + " симв.");
    document_ticket = confirmModelData(preview,
      ["Вопрос и выбранные файлы. Для полного чтения может потребоваться весь текст.", ...files].join("\n"));
  }
  signal.throwIfAborted();
  signal.addEventListener("abort", cancel, { once: true });
  try {
    const response = await fetch(connection.url + "/chat", {
      method: "POST",
      headers: {
        Authorization: "Bearer " + connection.token,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ ...body, document_ticket }),
      signal,
    });
    if (!response.ok)
      throw await errorFrom(response, "Не удалось отправить сообщение");
    const reader = response.body!.getReader();
    const decoder = new TextDecoder();
    let pending = "";
    try {
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        pending += decoder.decode(value, { stream: true });
        const parts = pending.split("\n\n");
        pending = parts.pop() || "";
        for (const part of parts)
          if (part.startsWith("data: ")) onEvent(JSON.parse(part.slice(6)));
      }
    } catch (error) {
      // A malformed event or a failing handler must not leave the model
      // generating on the server: stop it the same way an abort does.
      if (!signal.aborted) {
        void reader.cancel().catch(() => {});
        cancel();
      }
      throw error;
    }
  } finally {
    signal.removeEventListener("abort", cancel);
    await stopping;
  }
}
