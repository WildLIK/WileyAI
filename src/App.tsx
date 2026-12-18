import {
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useRef,
  useState,
} from "react";
import {
  request,
  scoped,
  audioRequest,
  stream,
  type Settings,
  type Message,
  type Memory,
  type MemoryCandidate,
  type Doc,
  type Job,
  type CatalogItem,
  type Alias,
  type VoiceInfo,
  type Chat,
  type Project,
  type SpeechSettings,
  type ReadingProgress,
  cloudOptions,
} from "./api";
import { Productivity, Capabilities } from "./Productivity";
import { MemoryPanel, MemorySuggestions } from "./Memory";
import { PersonalityStyle } from "./PersonalityStyle";
import { BackupPanel } from "./Backups";
import { ComponentPanel } from "./Components";
import { UpdateNotice, UpdatesPanel } from "./Updates";
import { SetupWizard, type SetupProgress } from "./Setup";
import { SearchSettings } from "./WebSearch";
import { NewsDigest } from "./NewsDigest";
import { SemanticSearch } from "./SemanticSearch";
import { BackgroundSettings } from "./BackgroundSettings";
import { WeatherBar } from "./WeatherBar";
import { activated, inspectActivation, playbackEcho } from "./voice/activation";
import type { CoreTiming, SpeechTimingStage, VoiceEvent } from "./voice/diagnostics";
import { reasonLabels } from "./voice/diagnostics";
import { activationPolicy, sessionPolicy, type VoiceSessionPolicy } from "./voice/policy";
import { VoicePolicyStatus } from "./voice/VoicePolicyStatus";
import { SettingsSwitch } from "./SettingsSwitch";
import { ChatSpaces } from "./ChatSpaces";
import { RoutinePanel, ToolAccess } from "./Routines";
import { DeviceAudio } from "./DeviceAudio";
import { Applications } from "./Applications";
import { Pronunciations } from "./Pronunciations";
import { ActivePlayer } from "./ActivePlayer";
import { YandexMusic } from "./YandexMusic";
import { ActionLog } from "./ActionLog";
import { PlanHistory } from "./PlanHistory";
import { NebulaBackground } from "./NebulaBackground";
import { CalendarPanel } from "./Calendar";
import { MailPanel } from "./Mail";
import { ContactsPanel } from "./Contacts";
import { TelegramPanel } from "./Telegram";
import { HomeAssistantPanel } from "./HomeAssistant";
import { DocumentPanel } from "./Documents";
import { MonitorPanel, ResourceBadge } from "./Monitor";
import { SettingsNavigation, type SettingsSection } from "./SettingsNavigation";
import { StoragePanel } from "./StoragePanel";
import { DownloadsPanel } from "./DownloadsPanel";
import { AppearancePanel, ThemeSwitch } from "./AppearancePanel";
import { applyAppearance, type Appearance } from "./appearance";
import { ProcessStatus, type ProcessKind } from "./ProcessStatus";
import { CloudSpeechSettings } from "./voice/CloudSpeech";
import { ChatGPTConnection } from "./ChatGPTConnection";
import { CloudProviderGroups } from "./CloudProviderGroups";
import { WindowTextPanel } from "./WindowTextPanel";
import { InitiativePanel, type InitiativeDraft } from "./InitiativePanel";
import { ScreenContextPanel } from "./ScreenContextPanel";
import { MobilePanel } from "./MobilePanel";
import { OpenVoiceSettings } from "./voice/OpenVoice";
import { usesOpenVoice, selectSpeechEngine } from "./voice/speechEngine";
import { ChatMessages, type HistoryFocus } from "./ChatMessages";
import { HistorySearch, type HistoryHit } from "./HistorySearch";
import { MessageItem, StreamingAnswer } from "./MessageItem";
import { createAnswerStore } from "./answerStore";
import { poll } from "./polling";
import {
  Conversation,
  phaseLabels,
  type ConversationState,
} from "./voice/conversation";
import { Microphone } from "./voice/microphone";
import { createLocalVad } from "./voice/vad";
import type { VoiceDiagnostics } from "./voice/endpoint";
import { EndpointSettings } from "./voice/EndpointSettings";
import { VoiceStatus } from "./voice/VoiceStatus";
import { wav } from "./voice/speech";
import { ConversationControl } from "./voice/ConversationControl";
import { AudioDevices } from "./voice/AudioDevices";
import { SpeechOutput } from "./voice/output";
import { TurnSpeech } from "./voice/turnSpeech";
import { LiveBar } from "./LiveBar";
import { applyTurn, providerStage, turnFinished, type LiveStatus } from "./liveBarState";
import { SpeechUnavailable } from "./voice/ttsErrors";
import {
  avatarPhase,
  avatarReaction,
  AvatarActivity,
  avatarPresets,
  idleAvatar,
  type AvatarSignal,
} from "./avatarBehavior";
import { useAvatarState } from "./useAvatarState";
import { AvatarWindowSize } from "./AvatarWindowSize";
import {
  AvatarClickThrough,
  AvatarClose,
  AvatarMinimal,
} from "./AvatarWindowControls";
import {
  microphoneConstraints,
  microphoneError,
  playAudio,
} from "./voice/devices";

const tabs = [
  { id: "chat", icon: "◈", label: "Общение" },
  { id: "models", icon: "⬡", label: "Модели" },
  { id: "tasks", icon: "◷", label: "Задачи" },
  { id: "calendar", icon: "▦", label: "Календарь" },
  { id: "mail", icon: "✉", label: "Почта" },
  { id: "contacts", icon: "♧", label: "Контакты" },
  { id: "telegram", icon: "➤", label: "Telegram" },
  { id: "notes", icon: "▤", label: "Заметки" },
  { id: "documents", icon: "▧", label: "Документы" },
  { id: "memory", icon: "◎", label: "Память" },
  { id: "commands", icon: "⌘", label: "Команды" },
  { id: "integrations", icon: "⌁", label: "Интеграции" },
  { id: "capabilities", icon: "✳", label: "Возможности" },
  { id: "monitor", icon: "▥", label: "Нагрузка" },
  { id: "settings", icon: "⚙", label: "Настройки" },
];
const withMessage = (items: Message[], message: Message) =>
  items.some((item) => item.id === message.id) ? items : [...items, message];
const attachmentKey = (chat: string) => "wiley-attachments-" + chat;
/** A stable function that always calls the latest render's handler. */
function useHandler<T extends unknown[], R>(handler: (...args: T) => R) {
  const latest = useRef(handler);
  latest.current = handler;
  return useCallback((...args: T) => latest.current(...args), []);
}
function readAttachments(chat: string): string[] {
  try {
    const ids: unknown = JSON.parse(
      localStorage.getItem(attachmentKey(chat)) || "[]",
    );
    return Array.isArray(ids)
      ? ids
          .filter(
            (id): id is string =>
              typeof id === "string" && /^[A-Za-z0-9_-]{1,64}$/.test(id),
          )
          .slice(0, 10)
      : [];
  } catch {
    return [];
  }
}
const ModelAvatar = lazy(() =>
  import("./Avatar").then((module) => ({ default: module.Avatar })),
);
function Avatar({
  path,
  speaking,
  signal,
  settings,
}: {
  path: string;
  speaking?: boolean;
  onPlayback?: (source: string) => void;
  signal: AvatarSignal;
  settings: Settings;
}) {
  if (!path)
    return (
      <div className="avatar-stage">
        <div className="avatar-placeholder">
          <div className={"orb " + (speaking ? "speaking" : "")}>
            <span>W</span>
          </div>
          <span>
            Загрузите свой VRM-аватар
            <br />в настройках персонажа
          </span>
        </div>
      </div>
    );
  return (
    <Suspense
      fallback={
        <div className="avatar-stage avatar-placeholder">
          Загружаю 3D-компонент…
        </div>
      }
    >
      <ModelAvatar path={path} signal={signal} settings={settings} />
    </Suspense>
  );
}

export function App() {
  const view = new URLSearchParams(location.search).get("view") || "chat";
  // The avatar window shows no history, memory or catalogs; it loads only
  // what voice turns need. The settings window can open every tab.
  const fullData = view !== "avatar";
  const [tab, setTab] = useState(view === "settings" ? "settings" : "chat");
  const [settings, setSettings] = useState<Settings>();
  const [appearanceSaving, setAppearanceSaving] = useState(false);
  const appearanceSave = useRef<Promise<void>>(Promise.resolve());
  const appearanceVersion = useRef(0);
  useEffect(() => {
    if (settings) applyAppearance(settings);
  }, [settings?.ui_theme, settings?.ui_motion, settings?.ui_glass]);
  const [setup, setSetup] = useState<SetupProgress | null>(null);
  const [setupOpen, setSetupOpen] = useState(false);
  useEffect(() => {
    if (view !== "chat") return;
    let active = true;
    void request<SetupProgress>("/setup")
      .then((value) => {
        if (active) {
          setSetup(value);
          setSetupOpen(value.active);
        }
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [view]);
  const [settingsSection, setSettingsSection] =
    useState<SettingsSection>("personality");
  const savedSettings = useRef<Settings | undefined>(undefined);
  const voiceSave = useRef<Promise<void>>(Promise.resolve());
  const [voiceSaving, setVoiceSaving] = useState(false);
  const [settingsSaving, setSettingsSaving] = useState(false);
  const [settingsSaveFailed, setSettingsSaveFailed] = useState(false);
  const voiceSaveVersion = useRef(0);
  const settingsEpoch = useRef(0);
  const acceptSettings = useCallback(
    (config: Settings, preserveDraft = true) => {
      settingsEpoch.current++;
      const previous = savedSettings.current;
      savedSettings.current = config;
      setSettings((draft) => {
        if (!draft || !previous || !preserveDraft) return config;
        const merged = { ...config };
        for (const key of Object.keys(draft) as (keyof Settings)[])
          if (draft[key] !== previous[key])
            Object.assign(merged, { [key]: draft[key] });
        return merged;
      });
    },
    [],
  );
  const [connected, setConnected] = useState(false);
  const [modelReadiness, setModelReadiness] = useState("unknown");
  const [groupModel, setGroupModel] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [screenReply, setScreenReply] = useState("");
  const [initiativeDraft, setInitiativeDraft] = useState<InitiativeDraft | null>(null);
  const [initiativeWindow] = useState(() => crypto.randomUUID());
  const initiativeSequence = useRef(0);
  useEffect(() => {
    if (!screenReply) return;
    const timer = setTimeout(() => setScreenReply(""), 40_000);
    return () => clearTimeout(timer);
  }, [screenReply]);
  const [lastHeard, setLastHeard] = useState("");
  const [replyLimit, setReplyLimit] = useState("");
  const [messages, setMessages] = useState<Message[]>([]);
  const [chats, setChats] = useState<Chat[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [activeChatId, setActiveChatId] = useState(
    localStorage.getItem("wiley-active-chat") || "",
  );
  const activeChatRef = useRef(activeChatId);
  const historyWindow = useRef<{ chat: string; anchor: string } | null>(null);
  const [historyWindowVisible, setHistoryWindowVisible] = useState(false);
  const [historySearch, setHistorySearch] = useState<{
    scope: "chat" | "space";
  } | null>(null);
  const [historyFocus, setHistoryFocus] = useState<HistoryFocus | null>(null);
  const historyFocusVersion = useRef(0);
  const messagePath = useCallback(
    (id: string) =>
      scoped(
        "/messages" +
          (historyWindow.current?.chat === id
            ? "?around=" + encodeURIComponent(historyWindow.current.anchor)
            : ""),
        id,
      ),
    [],
  );
  function resetHistory() {
    historyWindow.current = null;
    setHistoryWindowVisible(false);
    setHistoryFocus(null);
  }
  useEffect(() => {
    const find = (event: KeyboardEvent) => {
      if (
        historySearch ||
        busyRef.current ||
        conversationEnabled.current ||
        chatLoadingRef.current ||
        document.querySelector('[role="dialog"]')
      )
        return;
      if (
        (event.ctrlKey || event.metaKey) &&
        !event.altKey &&
        event.key.toLowerCase() === "f"
      ) {
        event.preventDefault();
        setHistorySearch({ scope: tab === "chat" ? "chat" : "space" });
      }
    };
    window.addEventListener("keydown", find);
    return () => window.removeEventListener("keydown", find);
  }, [tab, historySearch]);
  const [chatLoading, setChatLoading] = useState(true);
  const chatLoadingRef = useRef(true);
  const chatLoadEpoch = useRef(0);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(
    localStorage.getItem("wiley-sidebar-collapsed") === "true",
  );
  const [companionOpen, setCompanionOpen] = useState(
    localStorage.getItem("wiley-companion-open") !== "false",
  );
  const conversationEnabled = useRef(false);
  const [draft, setDraft] = useState("");
  const draftRef = useRef(draft);
  draftRef.current = draft;
  const chatDrafts = useRef(new Map<string, string>());
  const [answerStore] = useState(createAnswerStore);
  const [busy, setBusy] = useState(false);
  const [liveTurn, setLiveTurn] = useState<LiveStatus | null>(null);
  const [liveUpdate, setLiveUpdate] = useState(false);
  const [liveMigrating, setLiveMigrating] = useState(false);
  const [livePlayer, setLivePlayer] = useState("");
  const [liveSpeechEngine, setLiveSpeechEngine] = useState("");
  const [liveMicFailure, setLiveMicFailure] = useState<"permission" | "micBusy" | null>(null);
  const [liveEnabled, setLiveEnabled] = useState(() => localStorage.getItem("wiley-live-bar") !== "off");
  useEffect(() => liveEnabled ? window.wiley.onStorageMove?.(setLiveMigrating) : undefined, [liveEnabled]);
  const terminalId = liveTurn && liveTurn.stage !== "done" && turnFinished(liveTurn.stage) ? liveTurn.id : undefined;
  useEffect(() => {
    if (!terminalId) return;
    const timer = setTimeout(() => setLiveTurn(current => current?.id === terminalId ? null : current), 4500);
    return () => clearTimeout(timer);
  }, [terminalId]);
  const [searchNext, setSearchNext] = useState(false);
  const [stage, setStage] = useState("");
  const [readingProgress, setReadingProgress] =
    useState<ReadingProgress | null>(null);
  const [legacySpeaking, setSpeaking] = useState(false);
  const [speechPhase, setSpeechPhase] = useState<
    "preparing" | "playing" | null
  >(null);
  const [conversation, setConversation] = useState<ConversationState>({
    active: false,
    owner: false,
    phase: "idle",
  });
  const [conversationPcm, setConversationPcm] = useState(false);
  const [voiceDiagnostics, setVoiceDiagnostics] = useState<VoiceDiagnostics | null>(null);
  const [voiceEvents, setVoiceEvents] = useState<VoiceEvent[]>([]);
  const [voiceSessionPolicy, setVoiceSessionPolicy] = useState<VoiceSessionPolicy | null>(null);
  function voicePolicyView() {
    return <VoicePolicyStatus saved={savedSettings.current} session={voiceSessionPolicy} active={conversation.active && conversation.owner} speaking={conversation.phase === "speaking"} dirty={JSON.stringify(settings) !== JSON.stringify(savedSettings.current)} saving={settingsSaving || voiceSaving} saveFailed={settingsSaveFailed} />;
  }
  const voiceTraceEpoch = useRef(0);
  const [avatarCue, setAvatarCue] = useState({ ...idleAvatar });
  const avatarCueRef = useRef(avatarCue);
  avatarCueRef.current = avatarCue;
  const avatarActivity = useRef(new AvatarActivity());
  const [avatarEnergy, setAvatarEnergy] = useState(0);
  const avatarReactedAt = useRef(0);
  useEffect(() => {
    if (!avatarEnergy) return;
    const timer = setInterval(
      () => setAvatarEnergy(avatarActivity.current.value(performance.now())),
      2000,
    );
    return () => clearInterval(timer);
  }, [Boolean(avatarEnergy)]);
  useEffect(() => {
    if (!avatarCue.cue || busy) return;
    const timer = setTimeout(() => setAvatarCue({ ...idleAvatar }), 12000);
    return () => clearTimeout(timer);
  }, [avatarCue.cue, busy]);
  function reactToTurn(text: string, reset = false) {
    const now = performance.now();
    if (reset) setAvatarEnergy(avatarActivity.current.mark(now));
    const reaction = avatarReaction(text);
    if (
      !reset &&
      avatarCueRef.current.gesture !== "none" &&
      now - avatarReactedAt.current < 2200
    ) {
      // Let the face react to a quick answer even while the user's greeting or
      // listening pose finishes. Previously a fast complete reply was lost here.
      if (
        reaction.emotion !== "neutral" &&
        reaction.emotion !== avatarCueRef.current.emotion
      ) {
        avatarCueRef.current = {
          ...avatarCueRef.current,
          emotion: reaction.emotion,
        };
        setAvatarCue(avatarCueRef.current);
      }
      return;
    }
    if (
      !reset &&
      reaction.emotion === "neutral" &&
      reaction.gesture === "none" &&
      text.length > 160
    )
      reaction.gesture = "explain";
    if (
      reset ||
      reaction.emotion !== "neutral" ||
      reaction.gesture !== "none"
    ) {
      avatarReactedAt.current = now;
      avatarCueRef.current = {
        ...idleAvatar,
        ...reaction,
        cue: crypto.randomUUID(),
      };
      setAvatarCue(avatarCueRef.current);
    }
  }
  conversationEnabled.current = conversation.active;
  const currentChat = chats.find((item) => item.id === activeChatId);
  const currentProject = projects.find(
    (item) => item.id === currentChat?.project_id,
  );
  const scopeName = currentProject
    ? "Память проекта «" + currentProject.name + "»"
    : "Общая память";
  const [documents, setDocuments] = useState<Doc[]>([]);
  const [selectedDocs, setSelectedDocsState] = useState<string[]>(() =>
    readAttachments(activeChatId),
  );
  const selectedDocsRef = useRef(selectedDocs);
  selectedDocsRef.current = selectedDocs;
  const setSelectedDocs = useCallback(
    (
      update: string[] | ((ids: string[]) => string[]),
      chatId = activeChatRef.current,
    ) => {
      const ids =
        typeof update === "function" ? update(selectedDocsRef.current) : update;
      selectedDocsRef.current = ids;
      setSelectedDocsState(ids);
      if (chatId)
        localStorage.setItem(attachmentKey(chatId), JSON.stringify(ids));
    },
    [],
  );
  const documentRefreshEpoch = useRef(0);
  const [memories, setMemories] = useState<Memory[]>([]);
  const [memoryCandidates, setMemoryCandidates] = useState<MemoryCandidate[]>(
    [],
  );
  const memoryRefreshEpoch = useRef(0);
  const modelRefreshEpoch = useRef(0);
  const dataEpoch = useRef(0);
  const [restoredVersion, setRestoredVersion] = useState(0);
  // Workspace siblings share one key namespace, including the cached panels.
  const pageKey = (page: string) =>
    JSON.stringify([page, restoredVersion, activeChatId, scopeName]);
  // Mail and Telegram keep unsaved drafts and in-flight sends: they remount
  // only for another chat or space, or after a backup restore, not on renames,
  // chat reloads or space-list updates.
  const [backupVersion, setBackupVersion] = useState(0);
  const panelKey = (page: string) =>
    JSON.stringify([
      page,
      backupVersion,
      activeChatId,
      currentChat?.project_id ?? null,
    ]);
  const [catalog, setCatalog] = useState<CatalogItem[]>([]);
  const [modelCategory, setModelCategory] = useState("llm");
  const [installed, setInstalled] = useState<{ id: string; size: number }[]>(
    [],
  );
  const [jobs, setJobs] = useState<Job[]>([]);
  const [aliasList, setAliasList] = useState<Alias[]>([]);
  const [alias, setAlias] = useState({ name: "", kind: "folder", target: "" });
  const [voice, setVoice] = useState<VoiceInfo>({
    available: false,
    voices: [],
    installed_stt: [],
    tts_available: false,
    silero_installed: false,
    silero_v5_6_installed: false,
    qwen3_available: false,
    qwen3_installed: false,
    qwen3_voices: [],
    piper_available: false,
    piper_voices: [],
  });
  const [recording, setRecording] = useState(false);
  const [recordingAudio, setRecordingAudio] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [uploadKind, setUploadKind] = useState<"speech" | "document">("speech");
  const manualCaptureReady = recording && recordingAudio;
  const conversationCaptureReady = conversation.active && conversation.owner && conversationPcm;
  const character = useAvatarState({
    ...avatarCue,
    energy: avatarEnergy,
    voice: Boolean(speechPhase),
    phase: avatarPhase({
      playing: speechPhase === "playing",
      thinking:
        busy ||
        speechPhase === "preparing" ||
        (uploading && uploadKind === "speech") ||
        (conversation.owner &&
          [
            "preparing",
            "transcribing",
            "executing",
            "thinking",
            "thinking_listening",
            "queued",
          ].includes(conversation.phase)),
      listening:
        manualCaptureReady ||
        (conversationCaptureReady &&
          ["calibrating", "listening", "awaiting", "hearing", "pause", "checking"].includes(conversation.phase)),
    }),
  });
  const speaking =
    Boolean(speechPhase) ||
    (typeof window.wiley.onAvatarState === "function"
      ? Boolean(character.voice)
      : legacySpeaking);
  const foregroundBusy = busy || recording || speaking || conversation.active;
  useEffect(() => {
    if (!foregroundBusy) return;
    const publish = (active: boolean) => {
      void request("/initiative/foreground", "POST", {
        window: initiativeWindow, busy: active, sequence: ++initiativeSequence.current,
      }).catch(() => {});
    };
    publish(true);
    const refresh = setInterval(() => publish(true), 30_000);
    return () => { clearInterval(refresh); publish(false); };
  }, [foregroundBusy, initiativeWindow]);
  const [voiceDownloading, setVoiceDownloading] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [searchKey, setSearchKey] = useState("");
  const [searchKeyTouched, setSearchKeyTouched] = useState(false);
  const [customModel, setCustomModel] = useState("");
  const [keyTouched, setKeyTouched] = useState(false);
  const abort = useRef<AbortController | null>(null);
  const busyRef = useRef(false);
  const conversationRef = useRef<{
    session: Conversation;
    lease: string;
  } | null>(null);
  const conversationStarting = useRef<{
    lease: string;
    controller: AbortController;
  } | null>(null);
  const conversationEpoch = useRef(0);
  // One microphone user at a time, claimed before the first await so two
  // quick clicks cannot open the conversation and a recording together.
  const micOwner = useRef<{ kind: "conversation" | "recording" } | null>(null);
  const releaseMic = (owner: { kind: string } | null) => {
    if (owner && micOwner.current === owner) micOwner.current = null;
  };
  const recorder = useRef<MediaRecorder | null>(null);
  const audioStream = useRef<MediaStream | null>(null);
  const manualAbort = useRef<AbortController | null>(null);
  const manualGeneration = useRef(0);
  const manualDiscard = useRef(false);
  const speechAbort = useRef<AbortController | null>(null);
  const localSpeechId = useRef("");
  const activeSpeechIds = useRef(new Set<string>());
  const speechGeneration = useRef(0);
  const [scrollRequest, setScrollRequest] = useState(0);
  const input = useRef<HTMLTextAreaElement>(null);
  const upload = useRef<HTMLInputElement>(null);
  const channel = useRef<BroadcastChannel | null>(null);

  const fail = useCallback((error: unknown) => {
    if (error instanceof DOMException && error.name === "AbortError") return;
    if (error instanceof Error && error.cause instanceof DOMException) {
      const name = error.cause.name;
      if (name === "NotAllowedError") setLiveMicFailure("permission");
      else if (["NotReadableError", "NotFoundError", "OverconstrainedError"].includes(name))
        setLiveMicFailure("micBusy");
    }
    setError(
      error instanceof Error ? error.message : "Не удалось выполнить действие",
    );
  }, []);
  const run = async (action: () => Promise<void>) => {
    setError("");
    setLiveMicFailure(null);
    try {
      await action();
    } catch (error) {
      fail(error);
    }
  };
  async function openSetup(step?: 1 | 2 | 3) {
    if (!settings) return;
    const saved = await request<SetupProgress>("/setup");
    const start = saved.completed ? {
      completed: false, step: 0,
      mode: settings.llm_enabled === false ? "skip" : settings.provider === "ollama" ? "local" : "cloud",
      voice_mode: settings.speak_answers ? "keep" : "text",
    } : {};
    const value = await request<SetupProgress>("/setup", "PUT", {
      ...start, active: true, ...(step ? { step, ...(step === 2 ? { microphone: true } : {}) } : {}),
    });
    setSetup(value);
    setSetupOpen(true);
  }
  // Stable message callbacks keep unchanged chat rows from re-rendering.
  const speakMessage = useHandler((text: string) => run(() => speak(text)));
  const continueAnswer = useHandler(
    () =>
      void send(
        "Продолжи предыдущий ответ с места остановки, без повторения уже написанного.",
      ),
  );
  const refreshModels = useCallback(async () => {
    const epoch = ++modelRefreshEpoch.current;
    const dataVersion = dataEpoch.current;
    const data = await request<{
      connected: boolean;
      installed: { id: string; size: number }[];
      error?: string;
      readiness?: string;
      group_model?: string;
    }>("/models");
    if (
      epoch === modelRefreshEpoch.current &&
      dataVersion === dataEpoch.current
    ) {
      setConnected(data.connected);
      setModelReadiness(data.readiness || "unknown");
      setGroupModel(data.group_model || "");
      setInstalled(data.installed);
    }
    return data;
  }, []);
  const refreshMemories = useCallback(async () => {
    const epoch = ++memoryRefreshEpoch.current;
    const id = activeChatRef.current;
    if (!id || !fullData) return;
    const [facts, candidates, history] = await Promise.all([
      request<Memory[]>(scoped("/memories", id)),
      request<MemoryCandidate[]>(scoped("/memory-candidates", id)),
      request<Message[]>(messagePath(id)),
    ]);
    if (epoch !== memoryRefreshEpoch.current) return;
    setMemories(facts);
    setMemoryCandidates(candidates);
    // Refresh references without overwriting an answer currently streaming.
    // The server checks record revisions, including memories outside the list limit.
    const references = new Map(
      history.map((item) => [item.id, item.memory_context]),
    );
    setMessages((current) =>
      current.map((item) =>
        references.has(item.id)
          ? { ...item, memory_context: references.get(item.id) }
          : item,
      ),
    );
  }, []);
  const memoryChanged = useCallback(async () => {
    await refreshMemories();
    channel.current?.postMessage({ type: "memory-changed" });
  }, [refreshMemories]);
  const refreshDocuments = useCallback(async () => {
    const ticket = ++documentRefreshEpoch.current;
    const epoch = dataEpoch.current;
    const chatId = activeChatRef.current;
    const include = encodeURIComponent(selectedDocsRef.current.join(","));
    const files = await request<Doc[]>(
      scoped("/documents?include=" + include, chatId),
    );
    if (
      ticket !== documentRefreshEpoch.current ||
      epoch !== dataEpoch.current ||
      chatId !== activeChatRef.current
    )
      return;
    setDocuments(files);
    setSelectedDocs((ids) =>
      ids.filter((id) => files.some((file) => file.id === id)),
    );
  }, []);
  const documentsChanged = useCallback(async () => {
    await refreshDocuments();
    channel.current?.postMessage({ type: "documents-changed" });
  }, [refreshDocuments]);
  function toggleDocument(doc: Doc) {
    documentRefreshEpoch.current++;
    setDocuments((items) =>
      items.some((item) => item.id === doc.id) ? items : [...items, doc],
    );
    setSelectedDocs((ids) =>
      ids.includes(doc.id)
        ? ids.filter((id) => id !== doc.id)
        : ids.length < 10
          ? [...ids, doc.id]
          : ids,
    );
  }
  const refresh = useCallback(async () => {
    const configEpoch = settingsEpoch.current;
    documentRefreshEpoch.current++;
    const loading = ++chatLoadEpoch.current;
    chatLoadingRef.current = true;
    setChatLoading(true);
    try {
      const epoch = dataEpoch.current;
      // Only the latest refresh applies its results.
      const stale = () =>
        epoch !== dataEpoch.current || loading !== chatLoadEpoch.current;
      const [chatList, projectList] = await Promise.all([
        request<Chat[]>("/conversations"),
        request<Project[]>("/projects"),
      ]);
      if (stale()) return;
      setChats(chatList);
      setProjects(projectList);
      const id = chatList.some((chat) => chat.id === activeChatRef.current)
        ? activeChatRef.current
        : chatList[0]?.id;
      if (!id) return;
      if (id !== activeChatRef.current) {
        resetHistory();
        setReplyLimit("");
        setDraft(chatDrafts.current.get(id) || "");
        setSelectedDocs(readAttachments(id), id);
        setSearchNext(false);
        setMessages([]);
        setDocuments([]);
        setMemories([]);
        setMemoryCandidates([]);
      }
      for (const key of chatDrafts.current.keys()) {
        if (!chatList.some((chat) => chat.id === key))
          chatDrafts.current.delete(key);
      }
      activeChatRef.current = id;
      setActiveChatId(id);
      localStorage.setItem("wiley-active-chat", id);
      const [
        config,
        history,
        facts,
        files,
        items,
        aliases,
        voices,
        candidates,
      ] = await Promise.all([
        request<Settings>("/settings"),
        fullData ? request<Message[]>(messagePath(id)) : [],
        fullData ? request<Memory[]>(scoped("/memories", id)) : [],
        request<Doc[]>(
          scoped(
            "/documents?include=" +
              encodeURIComponent(selectedDocsRef.current.join(",")),
            id,
          ),
        ),
        fullData ? request<CatalogItem[]>("/catalog") : [],
        fullData ? request<{ custom: Alias[] }>("/aliases") : { custom: [] },
        request<VoiceInfo>("/voice"),
        fullData
          ? request<MemoryCandidate[]>(scoped("/memory-candidates", id))
          : [],
      ]);
      if (stale()) return;
      if (configEpoch === settingsEpoch.current) acceptSettings(config);
      setMessages(history);
      setMemories(facts);
      setMemoryCandidates(candidates);
      setDocuments(files);
      setSelectedDocs((ids) =>
        ids.filter((id) => files.some((file) => file.id === id)),
      );
      setCatalog(items);
      setAliasList(aliases.custom);
      setVoice(voices);
      if (fullData) void refreshModels().catch(fail);
    } finally {
      if (loading === chatLoadEpoch.current) {
        chatLoadingRef.current = false;
        setChatLoading(false);
      }
    }
  }, [refreshModels, acceptSettings]);
  const selectChat = useCallback(
    async (id: string, broadcast = true, around?: string) => {
      if (busyRef.current || conversationEnabled.current)
        throw new Error("Завершите ответ или разговор перед сменой чата.");
      if (around) {
        historyWindow.current = { chat: id, anchor: around };
        setHistoryWindowVisible(true);
        setHistoryFocus(null);
      } else resetHistory();
      chatDrafts.current.set(activeChatRef.current, draftRef.current);
      activeChatRef.current = id;
      setActiveChatId(id);
      if (broadcast) setTab("chat");
      setDraft(chatDrafts.current.get(id) || "");
      setMessages([]);
      setMemories([]);
      setMemoryCandidates([]);
      setSelectedDocs(readAttachments(id));
      stopAudio();
      setDocuments([]);
      setSearchNext(false);
      setError("");
      setNotice("");
      setReplyLimit("");
      dataEpoch.current++;
      memoryRefreshEpoch.current++;
      await refresh();
      if (broadcast)
        channel.current?.postMessage({ type: "chat-selected", id });
    },
    [refresh],
  );
  async function openHistoryResult(hit: HistoryHit, terms: string[]) {
    setHistorySearch(null);
    setTab("chat");
    try {
      await selectChat(hit.conversation_id, false, hit.id);
      if (activeChatRef.current !== hit.conversation_id)
        throw new Error("Найденный чат уже удалён или изменён");
      setHistoryFocus({
        id: hit.id,
        version: ++historyFocusVersion.current,
        terms,
      });
    } catch (error) {
      if (historyWindow.current?.anchor === hit.id) {
        resetHistory();
        await refresh().catch(() => {});
      }
      throw error;
    }
  }
  async function returnToLatest() {
    await selectChat(activeChatRef.current, false);
    setTab("chat");
    setScrollRequest((value) => value + 1);
  }
  const spacesChanged = useCallback(
    async (id?: string) => {
      setNotice("");
      if (id) await selectChat(id);
      else {
        dataEpoch.current++;
        memoryRefreshEpoch.current++;
        setRestoredVersion((value) => value + 1);
        await refresh();
      }
      channel.current?.postMessage({ type: "spaces-changed" });
    },
    [refresh, selectChat],
  );
  const reportSpeech = useCallback(
    (id: string, value: boolean, broadcast = true) => {
      if (value) activeSpeechIds.current.add(id);
      else activeSpeechIds.current.delete(id);
      setSpeaking(activeSpeechIds.current.size > 0);
      if (broadcast)
        channel.current?.postMessage({ type: "speaking", id, value });
    },
    [],
  );
  const stopAudio = useCallback(() => {
    speechAbort.current?.abort();
    setSpeechPhase(null);
    if (localSpeechId.current) reportSpeech(localSpeechId.current, false);
  }, [reportSpeech]);
  const interruptLocal = useCallback(() => {
    if (conversationRef.current) {
      conversationRef.current.session.interrupt();
      abort.current?.abort();
    }
    stopAudio();
  }, [stopAudio]);
  useEffect(() => {
    const keydown = (event: KeyboardEvent) => {
      if (
        event.key !== "Escape" ||
        event.ctrlKey ||
        event.shiftKey ||
        event.altKey ||
        event.metaKey ||
        event.isComposing ||
        event.defaultPrevented ||
        // Escape closes an open dialog first; it must not also stop speech.
        document.querySelector('[role="dialog"], dialog[open]')
      )
        return;
      interruptLocal();
      channel.current?.postMessage({ type: "interrupt-speech" });
    };
    window.addEventListener("keydown", keydown);
    return () => window.removeEventListener("keydown", keydown);
  }, [interruptLocal]);
  const endConversation = useCallback(async () => {
    const owner =
      micOwner.current?.kind === "conversation" ? micOwner.current : null;
    conversationEpoch.current++;
    setConversationPcm(false);
    const starting = conversationStarting.current;
    conversationStarting.current = null;
    if (starting) {
      starting.controller.abort();
      void window.wiley.releaseConversation(starting.lease);
    }
    const current = conversationRef.current;
    conversationRef.current = null;
    stopAudio();
    try {
      if (current) {
        try {
          await current.session.stop();
          await request("/voice/conversation/end", "POST", { conversation_id: activeChatRef.current }, AbortSignal.timeout(6000)).catch(() => {});
        } finally {
          await window.wiley.releaseConversation(current.lease);
        }
      }
    } finally {
      releaseMic(owner);
      if (current || starting) void request("/voice/endpoint/release", "POST").catch(() => {});
    }
  }, [stopAudio]);
  const stop = useCallback(() => {
    setAvatarCue({ ...idleAvatar });
    abort.current?.abort();
    manualAbort.current?.abort();
    manualGeneration.current++;
    manualDiscard.current = true;
    if (recorder.current?.state === "recording") recorder.current.stop();
    audioStream.current?.getTracks().forEach((track) => track.stop());
    setRecording(false);
    setRecordingAudio(false);
    setUploading(false);
    stopAudio();
    void endConversation().catch(fail);
  }, [endConversation, stopAudio]);
  useEffect(() => {
    let active = true;
    let startupRetry: ReturnType<typeof setTimeout> | undefined;
    void refresh().catch((error) => {
      if (!active) return;
      if (!(error instanceof TypeError)) {
        fail(error);
        return;
      }
      // The initial refresh only reads local state. Retry a transport failure once.
      startupRetry = setTimeout(() => {
        void refresh().catch((failure) => {
          if (active) fail(failure);
        });
      }, 250);
    });
    channel.current = new BroadcastChannel("wiley-ui");
    channel.current.onmessage = (event) => {
      if (event.data.type === "settings") {
        const epoch = dataEpoch.current;
        const configEpoch = ++settingsEpoch.current;
        void request<Settings>("/settings")
          .then((config) => {
            if (epoch === dataEpoch.current) {
              if (configEpoch === settingsEpoch.current) acceptSettings(config);
              if (fullData) void refreshModels().catch(fail);
            }
          })
          .catch(fail);
      }
      if (event.data.type === "speaking")
        reportSpeech(
          String(event.data.id || "legacy"),
          Boolean(event.data.value),
          false,
        );
      if (event.data.type === "interrupt-speech") interruptLocal();
      if (
        event.data.type === "speech-state-request" &&
        speechAbort.current &&
        !speechAbort.current.signal.aborted
      )
        channel.current?.postMessage({
          type: "speaking",
          id: localSpeechId.current,
          value: true,
        });
      if (event.data.type === "draft") {
        setDraft(String(event.data.text));
        setTab("chat");
      }
      if (event.data.type === "stop") stop();
      if (event.data.type === "chat-selected")
        void selectChat(String(event.data.id), false).catch(fail);
      if (event.data.type === "spaces-changed") {
        dataEpoch.current++;
        memoryRefreshEpoch.current++;
        setRestoredVersion((value) => value + 1);
        void refresh().catch(fail);
      }
      if (event.data.type === "chat-updated") {
        const epoch = dataEpoch.current;
        // A reply streaming here appends its own messages; replacing the list
        // now would duplicate them. This window refreshes after its reply.
        if (fullData && !busyRef.current)
          void request<Message[]>(messagePath(activeChatRef.current))
            .then((history) => {
              if (epoch === dataEpoch.current && !busyRef.current)
                setMessages(history);
            })
            .catch(fail);
        void refreshMemories().catch(fail);
        void request<Chat[]>("/conversations").then(setChats).catch(fail);
      }
      if (event.data.type === "memory-changed")
        void refreshMemories().catch(fail);
      if (event.data.type === "documents-changed")
        void refreshDocuments().catch(fail);
    };
    channel.current.postMessage({ type: "speech-state-request" });
    const offStop = window.wiley.onStop(stop);
    const offConversation = window.wiley.onConversation(setConversation);
    void window.wiley.conversationState().then(setConversation).catch(fail);
    const offReminder = window.wiley.onReminder((title) => {
      setNotice("Напоминание: " + title);
      window.dispatchEvent(new Event("wiley-data-updated"));
    });
    const offOffline = window.wiley.onOffline(() => {
      stop();
      setError("Ядро остановилось. Перезапустите WileyAI.");
    });
    const offRestored = window.wiley.onDataRestored(() => {
      resetHistory();
      setHistorySearch(null);
      setReplyLimit("");
      settingsEpoch.current++;
      savedSettings.current = undefined;
      for (const key of Object.keys(localStorage))
        if (key.startsWith("wiley-attachments-")) localStorage.removeItem(key);
      dataEpoch.current++;
      stop();
      setSelectedDocs([]);
      setDraft("");
      chatDrafts.current.clear();
      setApiKey("");
      setKeyTouched(false);
      setSearchKey("");
      setSearchKeyTouched(false);
      setSearchNext(false);
      setAlias({ name: "", kind: "folder", target: "" });
      setRestoredVersion((value) => value + 1);
      setBackupVersion((value) => value + 1);
      setError("");
      memoryRefreshEpoch.current++;
      void refresh().catch(fail);
      window.dispatchEvent(new Event("wiley-data-updated"));
    });
    return () => {
      active = false;
      clearTimeout(startupRetry);
      offStop();
      offConversation();
      offReminder();
      offOffline();
      offRestored();
      channel.current?.close();
      manualAbort.current?.abort();
      manualGeneration.current++;
      manualDiscard.current = true;
      if (recorder.current?.state === "recording") recorder.current.stop();
      audioStream.current?.getTracks().forEach((track) => track.stop());
      const current = conversationRef.current;
      conversationRef.current = null;
      if (current)
        void current.session
          .stop()
          .finally(() => window.wiley.releaseConversation(current.lease));
      conversationEpoch.current++;
      const starting = conversationStarting.current;
      conversationStarting.current = null;
      if (starting) {
        starting.controller.abort();
        void window.wiley.releaseConversation(starting.lease);
      }
    };
  }, [refresh, refreshMemories, refreshDocuments, selectChat, stop]);
  const jobsActive = jobs.some((job) =>
    ["queued", "running"].includes(job.status),
  );
  useEffect(() => {
    if (!jobsActive) return;
    return poll(
      async (signal) => {
        try {
          const data = await request<Job[]>("/jobs", "GET", undefined, signal);
          if (signal.aborted) return;
          setJobs(data);
          if (!data.some((job) => ["queued", "running"].includes(job.status)))
            void refreshModels().catch(fail);
        } catch (error) {
          if (!signal.aborted) fail(error);
        }
      },
      1200,
      { immediate: false },
    );
  }, [jobsActive, refreshModels, fail]);
  useEffect(() => {
    if (!notice) return;
    const timer = setTimeout(() => setNotice(""), 5000);
    return () => clearTimeout(timer);
  }, [notice]);

  function saveVoice(patch: Partial<SpeechSettings>) {
    setSettings((current) => {
      if (!current) return current;
      // A service switch restores its full profile on the server. Keep the old
      // form disabled until that response arrives, rather than mixing services.
      if (patch.tts_service && patch.tts_service !== current.tts_service)
        return current;
      return { ...current, ...patch };
    });
    const version = ++voiceSaveVersion.current;
    setVoiceSaving(true);
    const pending = voiceSave.current
      .catch(() => {})
      .then(async () => {
        const config = await request<Settings>(
          "/settings/speech",
          "PUT",
          patch,
        );
        acceptSettings(config);
        channel.current?.postMessage({ type: "settings" });
        if (version === voiceSaveVersion.current) setNotice("Голос сохранён");
      });
    voiceSave.current = pending;
    void pending.catch(fail).finally(() => {
      if (version === voiceSaveVersion.current) setVoiceSaving(false);
    });
    return pending;
  }
  function saveAppearance(patch: Partial<Appearance>) {
    setSettings((current) => (current ? { ...current, ...patch } : current));
    const version = ++appearanceVersion.current;
    setAppearanceSaving(true);
    const pending = appearanceSave.current
      .catch(() => {})
      .then(async () => {
        const config = await request<Settings>(
          "/settings/appearance",
          "PATCH",
          patch,
        );
        acceptSettings(config);
        channel.current?.postMessage({ type: "settings" });
      });
    appearanceSave.current = pending;
    void pending
      .catch((error) => {
        fail(error);
        if (version === appearanceVersion.current && savedSettings.current) {
          const saved = savedSettings.current;
          setSettings((current) =>
            current
              ? {
                  ...current,
                  ui_theme: saved.ui_theme,
                  ui_motion: saved.ui_motion,
                  ui_glass: saved.ui_glass,
                }
              : current,
          );
        }
      })
      .finally(() => {
        if (version === appearanceVersion.current) setAppearanceSaving(false);
      });
  }
  async function save(next = settings) {
    await voiceSave.current;
    await appearanceSave.current;
    if (!next) return;
    if (conversation.active)
      throw new Error("Завершите разговор перед сменой моделей и настроек.");
    setSettingsSaving(true);
    setSettingsSaveFailed(false);
    let saved: Settings;
    try {
      saved = await request<Settings>("/settings", "PUT", {
        ...next,
        ...(keyTouched ? { api_key: apiKey } : {}),
        ...(searchKeyTouched ? { search_api_key: searchKey } : {}),
      });
    } catch (error) { setSettingsSaveFailed(true); throw error; }
    finally { setSettingsSaving(false); }
    acceptSettings(saved, false);
    setApiKey("");
    setKeyTouched(false);
    setSearchKey("");
    setSearchKeyTouched(false);
    channel.current?.postMessage({ type: "settings" });
    setNotice("Настройки сохранены");
    await refreshModels();
  }
  function startSpeech(
    config: Settings,
    signal?: AbortSignal,
    onSpeaking?: (text: string) => void | Promise<void>,
    onSpeechTiming?: (stage: SpeechTimingStage, firstPcmMs?: number) => void,
    explicitSample = false,
    turnId?: string,
  ) {
    if (config.tts_engine === "cloud" && !explicitSample) {
      config = { ...config, tts_engine: "sapi", tts_voice: "" };
      setNotice("Ответ озвучивается системным голосом, чтобы не отправлять историю и память в облачную озвучку.");
    }
    channel.current?.postMessage({ type: "interrupt-speech" });
    stopAudio();
    const generation = ++speechGeneration.current;
    const speechId = crypto.randomUUID();
    let synthesisMarked = false;
    let playbackMarked = false;
    const output = new SpeechOutput<Blob>(
      async (text, signal) => {
        const began = performance.now();
        const first = !synthesisMarked && !signal.aborted;
        let firstPcmMs: number | undefined;
        if (first) {
          synthesisMarked = true;
          onSpeechTiming?.("tts_requested");
        }
        const audio = await audioRequest(
          text,
          config.tts_voice,
          signal,
          config.tts_engine,
          config.tts_device,
          (device) => {
            if (
              config.tts_engine === "qwen3" &&
              generation === speechGeneration.current &&
              !signal.aborted
            )
              setNotice(
                device === "cpu"
                  ? "Qwen3-TTS: озвучка подготовлена на CPU"
                  : "Qwen3-TTS: озвучка подготовлена на видеокарте",
              );
          },
          speechId,
          config.tts_engine === "cloud" ? cloudOptions(config) : undefined,
          {
            openvoice_enabled: !!usesOpenVoice(config),
            openvoice_voice: config.openvoice_voice,
          },
          undefined,
          first && turnId && onSpeechTiming ? { turnId, firstPcm: ms => { firstPcmMs = ms; } } : undefined,
        );
        if (first && !signal.aborted && generation === speechGeneration.current) onSpeechTiming?.("tts_received", firstPcmMs);
        if (config.voice_diagnostics && !signal.aborted) setVoiceDiagnostics((value) => value && ({ ...value, ttsMs: performance.now() - began }));
        return audio;
      },
      async (blob, signal, text) => {
        await onSpeaking?.(text);
        try {
          await playAudio(
            blob,
            config.audio_output_device_id || "",
            signal,
            () => {
              if (generation === speechGeneration.current && !signal.aborted) {
                if (!playbackMarked) {
                  playbackMarked = true;
                  onSpeechTiming?.("tts_playing");
                }
                setLiveSpeechEngine(config.tts_engine);
                setSpeechPhase("playing");
              }
            },
            () => {
              if (!playbackMarked && !signal.aborted && generation === speechGeneration.current)
                onSpeechTiming?.("play_requested");
            },
          );
        } finally {
          if (generation === speechGeneration.current && !signal.aborted)
            setSpeechPhase("preparing");
        }
      },
      signal,
      {
        batchCharacters:
          config.tts_engine === "qwen3" || usesOpenVoice(config)
            ? 240
            : config.tts_engine === "cloud"
              ? 300
              : 0,
        ...(config.tts_engine === "cloud"
          ? {
              firstCharacters: 180,
              firstMinimum: 24,
              firstWaitMs: 200,
            }
          : {}),
      },
    );
    localSpeechId.current = speechId;
    speechAbort.current = output.controller;
    setSpeechPhase("preparing");
    reportSpeech(speechId, true);
    void output.done.catch(fail).finally(() => {
      reportSpeech(speechId, false);
      if (generation === speechGeneration.current) {
        setSpeechPhase(null);
        speechAbort.current = null;
        localSpeechId.current = "";
      }
      void request("/voice/session/" + speechId, "DELETE").catch(() => {});
    });
    return output;
  }
  async function speak(
    text: string,
    config = settings,
    signal?: AbortSignal,
    sample = false,
  ) {
    await voiceSave.current;
    if (conversation.active && !signal)
      throw new Error("Сначала завершите текущий разговор.");
    signal?.throwIfAborted();
    if (!config) return;
    const output = startSpeech(config, signal, undefined, undefined, sample);
    if (sample) output.whole(text);
    else output.finish(text);
    await output.done;
  }
  async function send(
    text = draft,
    options: {
      signal?: AbortSignal;
      conversation?: boolean;
      speechConfig?: Settings;
      recognitionId?: string;
      requestId?: string;
      onSpeechTiming?: (stage: SpeechTimingStage, firstPcmMs?: number) => void;
      onCoreTiming?: (timing: CoreTiming) => void;
      onConfirmed?: () => void;
      onSpeaking?: (text: string) => void | Promise<void>;
      onExecuting?: () => void;
      onDispatched?: () => void;
      onSpeechFailure?: (error: SpeechUnavailable) => void;
      fullDocument?: boolean;
      webSearch?: boolean;
    } = {},
  ) {
    try {
      await voiceSave.current;
    } catch (error) {
      if (options.conversation) throw error;
      fail(error);
      return "";
    }
    if (options.signal?.aborted)
      throw new DOMException("Ответ отменён", "AbortError");
    if (!text.trim() || busyRef.current || chatLoadingRef.current) return "";
    if (conversation.active && !options.conversation) {
      setNotice("Завершите разговор для ручной отправки сообщения.");
      return "";
    }
    setError("");
    setDraft("");
    answerStore.clear();
    setReplyLimit("");
    stopAudio();
    setBusy(true);
    reactToTurn(text, true);
    setStage("Отвечает…");
    setReadingProgress(null);
    const useSearch =
      !options.conversation &&
      !options.fullDocument &&
      (options.webSearch ?? searchNext);
    if (!options.conversation) setSearchNext(false);
    busyRef.current = true;
    const controller = new AbortController();
    abort.current = controller;
    const liveId = options.requestId || crypto.randomUUID();
    let liveFailure = false;
    let streamInterrupted = false;
    const publish = (stage: LiveStatus["stage"], source = "", begin = false, retryAfter?: number) => {
      const terminal = turnFinished(stage);
      setLiveTurn(current => applyTurn(current, { id: liveId, stage, source,
        startedAt: performance.now(), cancellable: !terminal && stage !== "stopping", retryAfter }, begin));
    };
    publish("routing", "", true);
    const cancel = () => controller.abort();
    let dispatched = false;
    controller.signal.addEventListener("abort", () => publish(dispatched ? "stopping" : "cancelled"), { once: true });
    options.signal?.addEventListener("abort", cancel, { once: true });
    let completed = "";
    const chatId = activeChatRef.current;
    let streamError = "";
    let userAccepted = false;
    const config = options.speechConfig || savedSettings.current || settings;
    let output: SpeechOutput<Blob> | undefined;
    let repeated = false;
    let liveReaction = "";
    let modelMood = false;
    const startOutput = (force = false) => {
      if (
        !repeated &&
        !output &&
        config &&
        (force || options.conversation || config.speak_answers)
      )
        output = startSpeech(config, controller.signal, options.onSpeaking, options.onSpeechTiming, false, options.requestId);
      return output;
    };
    const speech = new TurnSpeech<Blob>(config?.action_speech || "brief", startOutput, controller.signal);
    const finishPlayback = async () => {
      try { await speech.done; }
      catch (error) {
        if (!(error instanceof SpeechUnavailable) || controller.signal.aborted) throw error;
        fail(error);
        setNotice("Озвучка недоступна. Текстовый ответ сохранён; разговор активен. Повтор команды не отправлялся.");
        options.onSpeechFailure?.(error);
      }
    };
    try {
      if (historyWindow.current) {
        const latest = await request<Message[]>(scoped("/messages", chatId));
        controller.signal.throwIfAborted();
        resetHistory();
        setMessages(latest);
      }
      controller.signal.throwIfAborted();
      options.onDispatched?.();
      dispatched = true;
      await stream(
        text,
        selectedDocsRef.current,
        controller.signal,
        (event) => {
          if (chatId !== activeChatRef.current) return;
          if (controller.signal.aborted) return;
          if (event.type === "initiative_preview") {
            setNotice(event.text || "");
            if (event.initiative_draft) {
              setInitiativeDraft(event.initiative_draft);
              setSettingsSection("search");
              setTab("settings");
            }
            speech.cancel();
            return;
          }
          if (event.type === "screen_preview") {
            setScreenReply(event.text || "");
            speech.cancel();
            return;
          }
          speech.event(event);
          if (event.type === "speech_result" && ["confirmed", "already_running", "process_started"].includes(event.action?.status || ""))
            options.onConfirmed?.();
          if (event.type === "live_stage" && event.stage && event.source) publish(event.stage, event.source);
          if (event.type === "voice_timing" && config?.voice_diagnostics && options.conversation) {
            options.onCoreTiming?.(event);
            setVoiceDiagnostics((value) => value && ({ ...value, interpretationMs: event.interpretation_ms, llmMs: event.llm_ms,
              firstOutputMs: event.model_first_ms !== undefined && event.model_begin_ms !== undefined
                ? event.model_first_ms - event.model_begin_ms : undefined }));
          }
          if (event.type === "speech_mode" && event.mode === "action") {
            publish("executing");
            options.onExecuting?.();
          }
          if (event.type === "voice_diagnostic" && config?.voice_diagnostics && event.text)
            setNotice((value) => `${value} ${event.text}`.trim());
          if (event.type === "user" && event.message) {
            userAccepted = true;
            setScrollRequest((value) => value + 1);
            setMessages((items) => withMessage(items, event.message!));
          }
          if (event.type === "delta" && event.text) {
            answerStore.append(event.text);
            liveReaction = (liveReaction + event.text).slice(-1200);
            if (!modelMood && /[.!?…]\s*$/.test(liveReaction)) {
              reactToTurn(liveReaction);
              liveReaction = "";
            }
          }
          if (event.type === "avatar" && event.emotion && event.gesture) {
            modelMood = true;
            avatarReactedAt.current = performance.now();
            avatarCueRef.current = {
              ...idleAvatar,
              emotion: event.emotion,
              gesture: event.gesture,
              cue: crypto.randomUUID(),
            };
            setAvatarCue(avatarCueRef.current);
          }
          if (event.type === "stage") setStage(event.text || "Отвечает…");
          if (
            event.type === "progress" &&
            event.phase &&
            event.current !== undefined &&
            event.total !== undefined
          ) {
            setStage("Читаю документ…");
            setReadingProgress({
              phase: event.phase,
              current: event.current,
              total: event.total,
              text: event.text || "Чтение документа",
            });
          }
          if (event.type === "limit")
            setReplyLimit(event.text || "Ответ достиг лимита длины.");
          if (event.type === "repetition") {
            repeated = true;
            speech.cancel();
            setError(event.text || "Ответ остановлен из-за повторов модели.");
          }
          if (event.type === "error") {
            liveFailure = true;
            publish(providerStage(event.code, !!event.partial_saved), "", false, event.retry_after ?? undefined);
            streamError = event.text || "Ошибка модели";
            setError(streamError);
          }
          if (event.type === "done" && event.message) {
            publish("done");
            completed = event.message.content;
            if (!modelMood) reactToTurn(completed);
            setMessages((items) => withMessage(items, event.message!));
            answerStore.clear();
          }
        },
        options.conversation ? "conversation" : "text",
        useSearch,
        chatId,
        !!options.fullDocument,
        options.recognitionId,
        options.requestId,
        confirmed => publish(confirmed ? "cancelled" : "stopUnknown"),
      );
      if (streamError) {
        speech.finish("");
        await finishPlayback();
        output = undefined;
        throw new Error(streamError);
      }
      if (controller.signal.aborted)
        throw new DOMException("Ответ отменён", "AbortError");
      if (completed && !repeated) speech.finish(completed);
      else speech.cancel();
      if (options.conversation) {
        setBusy(false);
        busyRef.current = false;
        await finishPlayback();
      }
      return completed;
    } catch (error) {
      streamInterrupted = !controller.signal.aborted && error instanceof TypeError;
      if (controller.signal.aborted && !dispatched) publish("cancelled");
      else if (!controller.signal.aborted && !liveFailure) publish(error instanceof TypeError ? "disconnected" : "failed");
      if (chatId === activeChatRef.current) {
        avatarCueRef.current = { ...idleAvatar };
        setAvatarCue(avatarCueRef.current);
      }
      speech.cancel();
      if (options.conversation) throw error;
      if (!(error instanceof DOMException && error.name === "AbortError")) {
        if (
          !userAccepted &&
          chatId === activeChatRef.current &&
          !draftRef.current
        )
          setDraft(text);
        if (!userAccepted) void refreshDocuments().catch(() => {});
        fail(error);
      }
      return "";
    } finally {
      publish("done");
      options.signal?.removeEventListener("abort", cancel);
      if ((controller.signal.aborted || streamInterrupted) && chatId === activeChatRef.current) {
        const epoch = dataEpoch.current;
        try {
          const history = await request<Message[]>(scoped("/messages", chatId));
          if (epoch === dataEpoch.current && chatId === activeChatRef.current)
            setMessages(history);
        } catch {
          /* The core may be shutting down. */
        }
      }
      setBusy(false);
      setReadingProgress(null);
      busyRef.current = false;
      answerStore.clear();
      abort.current = null;
      void refreshMemories().catch(fail);
      void request<Chat[]>("/conversations").then(setChats).catch(fail);
      channel.current?.postMessage({ type: "chat-updated" });
      window.dispatchEvent(new Event("wiley-data-updated"));
    }
  }
  async function toggleConversation() {
    if (conversation.active) {
      await voiceSave.current;
      await window.wiley.stopConversation();
      return;
    }
    if (
      micOwner.current ||
      conversationStarting.current ||
      conversationRef.current ||
      chatLoadingRef.current ||
      busyRef.current ||
      recording ||
      uploading ||
      speaking
    )
      throw new Error("Дождитесь текущего действия перед началом разговора.");
    const owner = { kind: "conversation" as const };
    micOwner.current = owner;
    let started: Conversation | null = null;
    try {
      await voiceSave.current;
      started = await startConversation(owner);
    } finally {
      if (!started?.active) releaseMic(owner);
    }
  }
  async function startConversation(owner: { kind: "conversation" }) {
    const epoch = ++conversationEpoch.current;
    const lease = await window.wiley.acquireConversation();
    const controller = new AbortController();
    if (epoch !== conversationEpoch.current) {
      await window.wiley.releaseConversation(lease);
      return null;
    }
    conversationStarting.current = { lease, controller };
    let session: Conversation | null = null;
    try {
      const config = await request<Settings>(
        "/settings",
        "GET",
        undefined,
        controller.signal,
      );
      if (epoch !== conversationEpoch.current) return null;
      voiceTraceEpoch.current = epoch;
      setVoiceEvents([]); setVoiceDiagnostics(null);
      setVoiceSessionPolicy(sessionPolicy(config));
      const mainActivation = activationPolicy(config);
      const recognitionTickets = new WeakMap<Blob, string>();
      let smartAvailable = config.conversation_smart_turn;
      const transcribe = async (audio: Blob, signal: AbortSignal) => {
        const data = new FormData();
        data.append("file", audio, "utterance.wav");
        data.append("trace", "true");
        const turn = session?.turnOf(audio);
        if (config.voice_diagnostics && turn) data.append("turn_id", turn.requestId);
        const result = await request<{ text: string; rejected_reason?: string; rejected_characters?: number; recognition_id?: string; diagnostics?: { engine: string; stt_ms: number } }>(
          "/voice/transcribe",
          "POST",
          data,
          signal,
        );
        if (config.voice_diagnostics && result.diagnostics && result.text && !signal.aborted)
          setNotice(`Распознано: «${result.text}» · ${result.diagnostics.engine} · ${result.diagnostics.stt_ms} мс. Для проверки команды без запуска откройте «Мои произношения».`);
        if (!signal.aborted && result.text) setLastHeard(result.text);
        if (!signal.aborted && result.recognition_id) recognitionTickets.set(audio, result.recognition_id);
        if (result.rejected_reason) return { text: "", rejectionReason: result.rejected_reason, rejectedCharacters: result.rejected_characters };
        return result.text;
      };
      session = new Conversation({
        capture: new Microphone(
          config.audio_input_device_id,
          config.stt_environment === "music",
        ),
        listenWhileThinking: config.conversation_listen_while_thinking,
        queueMode: config.conversation_queue_mode,
        requireActivation: mainActivation.required,
        activation: (text) => inspectActivation(text, config.conversation_wake_word, mainActivation.required, config.stt_environment === "music"),
        sttEngine: config.stt_model,
        recordEvents: config.voice_diagnostics,
        onEvent: (event) => { if (voiceTraceEpoch.current === epoch) setVoiceEvents((events) => [...events.slice(-79), event]); },
        createVad: config.conversation_vad === "rms" ? undefined : createLocalVad,
        endpointMode: config.conversation_endpoint_mode,
        onDiagnostics: config.voice_diagnostics ? (value) => setVoiceDiagnostics((previous) => ({ ...previous, ...value })) : undefined,
        onWarning: setNotice,
        smartTurn: config.conversation_smart_turn ? async (audio, signal) => {
          if (!smartAvailable) return null;
          const data = new FormData(); data.append("file", new Blob([wav(audio, 16000)], { type: "audio/wav" }), "endpoint.wav");
          try {
            const result = await request<{ available: boolean; complete?: boolean; milliseconds?: number }>("/voice/endpoint/check", "POST", data, signal);
            if (config.voice_diagnostics && !signal.aborted) setVoiceDiagnostics((value) => value && ({ ...value, smartTurnMs: result.milliseconds }));
            if (!result.available) { smartAvailable = false; setNotice("Smart Turn недоступен. Конец реплики определяется локальным VAD."); return null; }
            return result.complete ?? null;
          } catch {
            if (!signal.aborted || (signal.reason instanceof DOMException && signal.reason.name === "TimeoutError")) { smartAvailable = false; setNotice("Smart Turn недоступен или не ответил вовремя. Используется локальный VAD."); }
            return null;
          }
        } : undefined,
        onBarge: config.conversation_barge_in
          ? async (audio, signal, playback) => {
              const began = performance.now();
              const ref = { ...session?.turnOf(audio), role: "barge" };
              session?.event("stt_started", { ...ref, durationMs: Math.max(0, audio.size - 44) / 32 });
              let text: string;
              try {
                const result = await transcribe(audio, signal); signal.throwIfAborted();
                if (typeof result !== "string") { session?.event("stt_rejected", { ...ref, reason: result.rejectionReason, characters: result.rejectedCharacters }); return null; }
                text = result;
              }
              catch (error) { session?.event(signal.aborted ? "request_cancelled" : "stt_failed", { ...ref, reason: signal.aborted ? "user_cancelled" : "stt_error" }); throw error; }
              session?.event("stt_completed", { ...ref, characters: text.length, milliseconds: performance.now() - began });
              if (!text.trim()) { session?.event("stt_empty", { ...ref, reason: "empty" }); return null; }
              const decision = inspectActivation(text, config.conversation_wake_word, activationPolicy(config, "barge").required, config.stt_environment === "music");
              if (
                !decision.accepted ||
                playbackEcho(text, playback)
              ) {
                session?.event("activation_rejected", { ...ref, reason: decision.accepted ? "playback_echo" : decision.reason, required: true });
                return null;
              }
              session?.event("activation_accepted", { ...ref, reason: "addressed", required: true });
              setNotice(
                `Обращение распознано за ${Math.round(performance.now() - began)} мс. Прерываю текущий ответ.`,
              );
              return text;
            }
          : undefined,
        transcribe,
        onPending: (count, full) => {
          if (count)
            setNotice(
              full
                ? "Очередь заполнена: 3 фразы. Дождитесь обработки; следующие фразы пока не сохраняются."
                : `Следующая фраза сохранена. В очереди: ${count}. Обработаю после текущего ответа.`,
            );
          else
            setNotice((value) =>
              /^(?:Следующая фраза сохранена\.|Очередь заполнена:)/.test(value)
                ? ""
                : value,
            );
        },
        speech: {
          threshold: config.conversation_threshold,
          silenceMs: config.conversation_silence_ms,
          noiseCalibrationMs: config.stt_environment === "music" ? 600 : 0,
          // Drum hits and short claps are not phrases worth recognizing.
          minimumSpeechMs: config.stt_environment === "music" ? 300 : 160,
          maximumSpeechMs: config.conversation_max_seconds * 1000,
        },
        prepare: async (signal) => {
          await request("/voice/prepare", "POST", { conversation_id: activeChatRef.current }, signal);
        },
        onPcmActivity: (active) => {
          if (epoch === conversationEpoch.current) setConversationPcm(active);
        },
        onPhase: (phase) => {
          if (phase === "idle") {
            if (config.conversation_smart_turn) void request("/voice/endpoint/release", "POST").catch(() => {});
          }
          else void window.wiley.updateConversation(lease, phase);
        },
        onError: (error) => {
          if (conversationRef.current?.session === session)
            conversationRef.current = null;
          releaseMic(owner);
          void window.wiley.releaseConversation(lease).catch(() => {});
          fail(error);
        },
        onRecover: (error) => {
          if (conversationRef.current?.session !== session) return;
          fail(error);
          setNotice("Ошибка реплики обработана. Разговор активен; можно произнести новую команду. Повтор автоматически не отправлялся.");
        },
        onTurn: async (audio, signal, phase, verifiedText, utteranceId) => {
          const result = verifiedText ?? (await transcribe(audio, signal));
          if (typeof result !== "string") { session?.event("stt_rejected", { reason: result.rejectionReason, characters: result.rejectedCharacters }); return; }
          const heard = result;
          if (signal.aborted)
            throw new DOMException("Разговор остановлен", "AbortError");
          const text = activated(
            heard,
            config.conversation_wake_word,
            mainActivation.required,
          );
          if (!text) return;
          if (
            ["стоп", "замолчи", "хватит", "остановись"].includes(
              text.toLowerCase().replace(/[.!?]+$/, ""),
            )
          )
            return;
          if (
            ["заверши разговор", "выключи режим разговора"].includes(
              text.toLowerCase().replace(/[.!?]+$/, ""),
            )
          ) {
            await endConversation();
            setNotice("Разговор завершён.");
            return;
          }
          phase("thinking");
          const turnConfig = await request<Settings>(
            "/settings",
            "GET",
            undefined,
            signal,
          );
          const requestId = session?.turnOf(audio)?.requestId ?? crypto.randomUUID();
          const trace = { requestId, utterance: utteranceId };
          const completed = await send(text, {
            signal,
            conversation: true,
            speechConfig: turnConfig,
            recognitionId: recognitionTickets.get(audio),
            requestId,
            onDispatched: () => session?.event("request_dispatched", trace),
            onCoreTiming: core => session?.event("core_timing", { ...trace, core }),
            onConfirmed: () => session?.event("action_confirmed", trace),
            onSpeechTiming: config.voice_diagnostics ? (stage, firstPcmMs) => session?.event(stage, { ...trace, firstPcmMs }) : undefined,
            onSpeechFailure: (error) => session?.event("tts_failed", { requestId, utterance: utteranceId, reason: error.rateLimited ? "tts_rate_limited" : "tts_error", milliseconds: error.retryAfterMs }),
            onExecuting: () => phase("executing"),
            onSpeaking: async (text) => {
              await session?.waitForPhrase(signal);
              signal.throwIfAborted();
              session?.setPlayback(text);
              phase("speaking");
            },
          });
          if (signal.aborted)
            throw new DOMException("Разговор остановлен", "AbortError");
          if (!completed) {
            session?.event("request_failed", { ...trace, reason: "server_unavailable" });
            throw new Error("Ответ не получен. Разговор активен; можно произнести новую фразу.");
          }
          session?.event("turn_completed", trace);
        },
      });
      conversationStarting.current = null;
      conversationRef.current = { session, lease };
      await session.start();
      return session;
    } catch (error) {
      const cancelled =
        controller.signal.aborted || epoch !== conversationEpoch.current;
      if (!cancelled) {
        await endConversation();
        throw error;
      }
      return null;
    } finally {
      if (conversationStarting.current?.lease === lease)
        conversationStarting.current = null;
      if (!session?.active) await window.wiley.releaseConversation(lease);
    }
  }
  function interruptConversation() {
    interruptLocal();
    channel.current?.postMessage({ type: "interrupt-speech" });
  }
  async function toggleRecording() {
    if (recording) {
      recorder.current?.stop();
      return;
    }
    if (chatLoadingRef.current) return;
    if (
      conversation.active ||
      conversationRef.current ||
      conversationStarting.current ||
      micOwner.current?.kind === "conversation"
    )
      throw new Error("Сначала завершите режим разговора.");
    // A second click while the microphone is still opening is ignored.
    if (micOwner.current) return;
    const owner = { kind: "recording" as const };
    micOwner.current = owner;
    const generation = ++manualGeneration.current;
    let lease: string | undefined;
    const release = () => {
      releaseMic(owner);
      if (lease) void window.wiley.releaseConversation(lease).catch(() => {});
      lease = undefined;
    };
    let started = false;
    try {
      lease = await window.wiley.acquireConversation();
      if (generation === manualGeneration.current) {
        started = await startRecording(generation, release);
      }
    } finally {
      if (!started) release();
    }
  }
  async function startRecording(generation: number, release: () => void) {
    stopAudio();
    setRecordingAudio(false);
    manualDiscard.current = false;
    const controller = new AbortController();
    manualAbort.current = controller;
    const config = await request<Settings>(
      "/settings",
      "GET",
      undefined,
      controller.signal,
    );
    controller.signal.throwIfAborted();
    if (generation !== manualGeneration.current) return false;
    // Recognition uses the saved model, not an unsaved choice in settings.
    if (
      !(config.stt_model === "gigaam-v3"
        ? voice.gigaam_available
        : voice.available)
    )
      throw new Error(
        `Установите компонент ${config.stt_model === "gigaam-v3" ? "GigaAM ONNX" : "Whisper"} в разделе «Модели → Компоненты» и перезапустите WileyAI.`,
      );
    if (!voice.installed_stt.includes(config.stt_model))
      throw new Error(
        "Скачайте выбранную модель распознавания в разделе «Модели».",
      );
    const media = await navigator.mediaDevices
      .getUserMedia(
        microphoneConstraints(
          config.audio_input_device_id,
          config.stt_environment === "music",
        ),
      )
      .catch((error) => {
        throw microphoneError(error);
      });
    if (generation !== manualGeneration.current) {
      media.getTracks().forEach((track) => track.stop());
      return false;
    }
    let audio: MediaRecorder;
    try {
      audio = new MediaRecorder(media, { mimeType: "audio/webm" });
    } catch (error) {
      media.getTracks().forEach((track) => track.stop());
      throw error;
    }
    audioStream.current = media;
    recorder.current = audio;
    const releaseInput = () => {
      media.getTracks().forEach((track) => track.stop());
      if (audioStream.current === media) audioStream.current = null;
      if (recorder.current === audio) recorder.current = null;
      release();
    };
    const chunks: BlobPart[] = [];
    let hasAudio = false;
    audio.ondataavailable = (event) => {
      if (event.data.size === 0 || generation !== manualGeneration.current) return;
      chunks.push(event.data);
      if (!hasAudio && audio.state === "recording") {
        hasAudio = true;
        setRecordingAudio(true);
      }
    };
    audio.onstop = () => {
      const current = recorder.current === audio;
      releaseInput();
      if (!current) return;
      setRecording(false);
      setRecordingAudio(false);
      if (manualDiscard.current || generation !== manualGeneration.current)
        return;
      setUploading(true);
      setUploadKind("speech");
      const data = new FormData();
      data.append(
        "file",
        new Blob(chunks, { type: "audio/webm" }),
        "speech.webm",
      );
      request<{ text: string; rejected_reason?: string }>(
        "/voice/transcribe",
        "POST",
        data,
        controller.signal,
      )
        .then((result) => {
          if (
            controller.signal.aborted ||
            generation !== manualGeneration.current
          )
            return;
          setDraft(
            activated(
              result.text,
              settings?.conversation_wake_word || "Уайли",
              false,
            ) || "",
          );
          if (result.text) setLastHeard(result.text);
          input.current?.focus();
          if (!result.text)
            setNotice(result.rejected_reason ? "Речь не принята: " + (reasonLabels[result.rejected_reason] || "подозрительный результат распознавания") + ". Повторите фразу." : "Речь не распознана. Попробуйте ещё раз.");
        })
        .catch(fail)
        .finally(() => setUploading(false));
    };
    try {
      audio.start(250);
    } catch (error) {
      releaseInput();
      throw error;
    }
    setRecording(true);
    return true;
  }
  async function download(item: CatalogItem) {
    if (item.kind === "stt" || item.kind === "tts") {
      setVoiceDownloading(item.id);
      try {
        await request("/voice/download", "POST", { model: item.id });
        setVoice(await request("/voice"));
        setNotice(
          item.kind === "stt"
            ? "Модель распознавания установлена"
            : "Модель озвучки установлена",
        );
      } finally {
        setVoiceDownloading("");
      }
    } else if (item.kind === "llm") {
      await request("/models/pull", "POST", { model: item.id });
      setJobs(await request("/jobs"));
    }
  }
  async function importModel() {
    const file = await window.wiley.pickFile("model");
    if (!file) return;
    const name = customModel.trim();
    if (!name)
      throw new Error(
        "Сначала укажите имя импортируемой модели, например wiley-local",
      );
    await request("/models/pull", "POST", { model: name, path: file });
    setJobs(await request("/jobs"));
  }
  async function chooseAvatar() {
    const file = await window.wiley.pickFile("avatar");
    if (file) await save({ ...settings!, avatar_path: file });
  }

  const activity: {
    id: string;
    kind: ProcessKind;
    label: string;
    detail?: string;
  }[] = [];
  if (busy && (tab !== "chat" || view === "avatar"))
    activity.push({
      id: "brain",
      kind: readingProgress
        ? "document"
        : /ищу|поиск/i.test(stage)
          ? "search"
          : "brain",
      label: stage || "Готовлю ответ…",
    });
  if (speaking)
    activity.push({
      id: "voice",
      kind:
        speechPhase === "playing" ||
        (!speechPhase && character.phase === "speaking")
          ? "voice"
          : "brain",
      label:
        speechPhase === "playing"
          ? "Озвучиваю ответ"
          : speechPhase === "preparing"
            ? "Готовлю озвучку…"
            : character.phase === "speaking"
              ? "Озвучка в другом окне"
              : "Готовлю озвучку в другом окне…",
      detail:
        speechPhase === "preparing"
          ? "Ожидаю готовую фразу и звук"
          : "Escape — остановить",
    });
  if (
    manualCaptureReady ||
    (conversationCaptureReady &&
      ["listening", "awaiting", "hearing", "pause", "checking"].includes(conversation.phase))
  )
    activity.push({
      id: "listen",
      kind: "listen",
      label: conversation.active ? phaseLabels[conversation.phase] : "Слушаю вас",
      detail: "Микрофон включён",
    });
  if (uploading)
    activity.push({
      id: "upload",
      kind: uploadKind === "speech" ? "voice" : "upload",
      label: uploadKind === "speech" ? "Распознаю речь…" : "Добавляю документ…",
    });
  if (voiceDownloading)
    activity.push({
      id: "voice-download",
      kind: "download",
      label: "Загружаю голосовую модель…",
    });
  if (jobsActive)
    activity.push({
      id: "model-download",
      kind: "download",
      label: "Загрузка модели",
      detail: "Ход загрузки — в разделе «Модели»",
    });

  if (!settings)
    return (
      <div className="loading">
        <div className="logo-mark">W</div>
        <p>Запускаю локальное ядро…</p>
        <ProcessStatus kind="brain" label="Подключаю компоненты…" compact />
        {error && <p role="alert">{error}</p>}
      </div>
    );
  if (setupOpen && setup)
    return (
      <SetupWizard
        initial={setup}
        initialSettings={settings}
        onSaved={(config) => {
          acceptSettings(config);
          channel.current?.postMessage({ type: "settings" });
        }}
        onClose={() => {
          setSetupOpen(false);
          void refresh().catch(fail);
        }}
      />
    );
  if (view === "avatar")
    return (
      <div className="pet-window">
        <div className="pet-drag">
          <span>◈ {settings.name}</span>
          <AvatarWindowSize />
          <button
            className="pet-monitor"
            title="Переместить на другой экран"
            aria-label="Переместить аватара на другой экран"
            onClick={() => window.wiley.nextAvatarDisplay?.()}
          >
            ▣
          </button>
          <AvatarMinimal />
          <AvatarClose />
        </div>
        <Avatar
          path={settings.avatar_path}
          speaking={speaking}
          signal={character}
          settings={settings}
        />
        {activity.slice(0, 2).map((item) => (
          <ProcessStatus key={item.id} {...item} compact />
        ))}
        {error && (
          <div className="error" role="alert">
            {error}
          </div>
        )}
        <div className="pet-actions">
          <button onClick={() => window.wiley.showWindow("chat")}>
            Открыть чат
          </button>
          <button
            disabled={conversation.active}
            onClick={() => run(toggleRecording)}
          >
            {recording ? "■ Стоп" : "● Голос"}
          </button>
          <AvatarClickThrough />
          <button
            className="pet-settings"
            title="Настройки"
            aria-label="Открыть настройки"
            onClick={() => window.wiley.showWindow("settings")}
          >
            <span aria-hidden="true">⚙</span>
          </button>
        </div>
        <ConversationControl
          compact
          state={conversation}
          speaking={speaking}
          onToggle={() => run(toggleConversation)}
          onInterrupt={interruptConversation}
          disabled={busy || recording || uploading || speaking}
        />
        <p className="pet-note">
          {conversation.active ? (
            conversation.owner ? (
              phaseLabels[conversation.phase]
            ) : (
              "Разговор в другом окне"
            )
          ) : recording ? (
            "Слушаю. Нажмите «Стоп», когда закончите."
          ) : uploading ? (
            "Распознаю речь…"
          ) : draft ? (
            <button
              onClick={() =>
                run(async () => {
                  await window.wiley.showWindow("chat");
                  channel.current?.postMessage({ type: "draft", text: draft });
                })
              }
            >
              {draft}
            </button>
          ) : (
            "Перемещение — за верхнюю панель · размер — за нижний угол"
          )}
        </p>
      </div>
    );

  const lastMessageId = messages.at(-1)?.id;
  const headerActivity = activity.find(
    (item) =>
      item.id !== "listen" && (!conversation.active || item.id !== "voice"),
  );
  return (
    <div
      className={"app-shell " + (sidebarCollapsed ? "sidebar-collapsed" : "")}
    >
      {settings.ui_theme === "nebula" && (
        <NebulaBackground motion={settings.ui_motion} />
      )}
      <aside className="sidebar">
        <div className="brand">
          <div className="logo-mark">W</div>
          <div className="brand-text">
            Wiley<span>AI</span>
            <small>PERSONAL ASSISTANT</small>
          </div>
        </div>
        <nav>
          {tabs.map((item) => (
            <button
              key={item.id}
              className={tab === item.id ? "nav-item active" : "nav-item"}
              aria-label={item.icon + " " + item.label}
              title={item.label}
              onClick={() => {
                setTab(item.id);
                setError("");
              }}
            >
              <span>{item.icon}</span>
              <b className="nav-label">{item.label}</b>
              {item.id === "memory" && <small>{memories.length}</small>}
            </button>
          ))}
        </nav>
        <ChatSpaces
          chats={chats}
          projects={projects}
          active={activeChatId}
          disabled={
            busy || conversation.active || uploading || recording || chatLoading
          }
          onSelect={selectChat}
          onChanged={spacesChanged}
          onError={fail}
          onSearch={() => setHistorySearch({ scope: "space" })}
        />
        <div className="sidebar-bottom">
          <button
            className="subtle"
            aria-label="Показать аватара"
            title="Показать аватара"
            onClick={() => window.wiley.showWindow("avatar")}
          >
            ◈ <span>Показать аватара</span>
          </button>
          <button className="subtle" onClick={() => window.wiley.quit()}>
            Выйти из WileyAI
          </button>
        </div>
      </aside>
      <main className="workspace">
        <header className="topbar">
          <button
            className="panel-toggle"
            aria-label={
              sidebarCollapsed
                ? "Развернуть левую панель"
                : "Свернуть левую панель"
            }
            title={
              sidebarCollapsed
                ? "Развернуть левую панель"
                : "Свернуть левую панель"
            }
            onClick={() => {
              setSidebarCollapsed(!sidebarCollapsed);
              localStorage.setItem(
                "wiley-sidebar-collapsed",
                String(!sidebarCollapsed),
              );
            }}
          >
            ☰
          </button>
          <div className="breadcrumb">
            {tab === "chat" ? currentProject?.name || "Общие чаты" : "WileyAI"}{" "}
            <span>/</span> {tabs.find((item) => item.id === tab)?.label}
          </div>
          <WeatherBar
            settings={savedSettings.current}
            onOpen={() => {
              setSettingsSection("search");
              setTab("settings");
            }}
          />
          <div
            className="activity-dock"
            data-active={Boolean(headerActivity)}
            aria-label="Текущие процессы"
            title={activity.map((item) => item.label).join(" · ")}
          >
            {headerActivity && (
              <>
                <ProcessStatus {...headerActivity} compact />
                {activity.length > 1 && (
                  <small className="activity-count">
                    +{activity.length - 1}
                  </small>
                )}
              </>
            )}
          </div>
          {tab === "chat" && (
            <button
              className="panel-toggle"
              aria-label={
                companionOpen
                  ? "Свернуть панель аватара"
                  : "Развернуть панель аватара"
              }
              title={
                companionOpen
                  ? "Свернуть панель аватара"
                  : "Развернуть панель аватара"
              }
              onClick={() => {
                setCompanionOpen(!companionOpen);
                localStorage.setItem(
                  "wiley-companion-open",
                  String(!companionOpen),
                );
              }}
            >
              ◈
            </button>
          )}
          <div className="global-controls" aria-label="Общие инструменты">
            <button
              className="outline global-search"
              aria-label="Открыть поиск"
              title="Поиск по истории и в интернете · Ctrl+F"
              disabled={
                busy ||
                conversation.active ||
                chatLoading ||
                recording ||
                uploading
              }
              onClick={() =>
                setHistorySearch({ scope: tab === "chat" ? "chat" : "space" })
              }
            >
              <svg
                width="18"
                height="18"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.8"
                aria-hidden="true"
              >
                <circle cx="10.5" cy="10.5" r="6.5" />
                <path d="m16 16 5 5" />
              </svg>
              <span>Поиск</span>
            </button>
            <ConversationControl
              toolbar
              state={conversation}
              speaking={speaking}
              onToggle={() => run(toggleConversation)}
              onInterrupt={interruptConversation}
              disabled={
                busy || recording || uploading || speaking || chatLoading
              }
            />
          </div>
          <ThemeSwitch value={settings} onChange={saveAppearance} />
          {tab !== "monitor" && (
            <ResourceBadge onOpen={() => setTab("monitor")} />
          )}
          <div className={"connection " + (connected ? "online" : "")}>
            <i />
            {settings.llm_enabled === false ? "Модель выключена"
              : groupModel ? "Группы · " + groupModel
              : modelReadiness === "model_missing" ? "Модель отсутствует в каталоге"
              : modelReadiness === "authorization" ? "Нужно подключить аккаунт или ключ"
              : connected ? "Выбрана · " + settings.model : "Модель не подключена"}
          </div>
        </header>
        {view !== "avatar" && liveEnabled && <LiveBar onCancel={() => abort.current?.abort()} states={[
          liveTurn,
          liveMicFailure ? { stage: liveMicFailure, source: "Windows" } : null,
          speechPhase === "playing" ? { stage: "speaking", source: ({
            silero: "Silero", silero_v5_6: "Silero", piper: "Piper", sapi: "SAPI",
            qwen3: "Qwen3-TTS", cloud: "Облачная озвучка",
          } as Record<string, string>)[liveSpeechEngine] || "" } : null,
          conversation.phase === "transcribing" || uploading && uploadKind === "speech"
            ? { stage: "recognizing", source: "" } : null,
          manualCaptureReady || conversationCaptureReady && ["hearing", "pause", "checking", "thinking_listening"].includes(conversation.phase)
            ? { stage: "listening", source: "" } : null,
          recording && !manualCaptureReady || conversation.active &&
            (["preparing", "calibrating"].includes(conversation.phase) ||
              conversation.owner && !conversationPcm && ["awaiting", "listening"].includes(conversation.phase))
            ? { stage: "preparing", source: "" } : null,
          conversationCaptureReady && ["awaiting", "listening"].includes(conversation.phase)
            ? { stage: "wake", source: "" } : !conversation.active ? { stage: "off", source: "" } : null,
          voiceDownloading ? { stage: "downloading", source: "Голосовая модель" } : null,
          ...jobs.filter(job => job.status === "running").map((job): LiveStatus => ({
            stage: "downloading", source: job.model, id: job.id, progress: { current: job.completed, total: job.total },
          })),
          liveUpdate ? { stage: "updating", source: "" } : null,
          liveMigrating ? { stage: "migrating", source: "" } : null,
          livePlayer ? { stage: "music", source: livePlayer } : null,
        ]} />}
        <UpdateNotice onChecking={setLiveUpdate} showUpdates={() => { setSettingsSection("data"); setTab("settings"); }} />
        {error && (
          <div className="error global-message" role="alert">
            <span>{error}</span>
            {error.startsWith("Нет доступа к микрофону.") && (
              <button type="button" onClick={() => void run(() => window.wiley.openMicrophoneSettings())}>Настройки микрофона Windows</button>
            )}
            {/^(Установите компонент (GigaAM ONNX|Whisper)|Скачайте выбранную модель распознавания)/.test(error) && (
              <button type="button" onClick={() => void run(() => openSetup(2))}>Настроить распознавание</button>
            )}
            {/^(Сначала установите (Silero|голос Piper)|Системные голоса недоступны)/.test(error) && (
              <button type="button" onClick={() => void run(() => openSetup(3))}>Настроить озвучку</button>
            )}
            <button aria-label="Закрыть ошибку" onClick={() => setError("")}>
              ×
            </button>
          </div>
        )}
        {screenReply && <aside className="notice global-message" aria-label="Временный ответ об экране">
          <pre style={{ whiteSpace: "pre-wrap", margin: 0 }}>{screenReply}</pre>
          <button type="button" className="subtle" onClick={() => {
            setScreenReply("");
            void request("/screen/context", "DELETE").catch(fail);
          }}>Очистить контекст</button>
        </aside>}
        {notice && (
          <div className="notice global-message" role="status">
            {notice}
          </div>
        )}
        {settings?.voice_diagnostics && (conversation.owner || voiceEvents.length > 0) && <VoiceStatus value={voiceDiagnostics} events={voiceEvents} policy={voicePolicyView()} />}

        {tab === "chat" && (
          <div className="chat-layout">
            <section className="chat-panel">
              <div className="chat-toolbar">
                <div>
                  <h1>{currentChat?.title || "Новый чат"}</h1>
                  <small>{scopeName}</small>
                </div>
                {lastHeard && <button type="button" onClick={() => { setSettingsSection("microphone"); setTab("settings"); }}>Исправить распознавание</button>}
              </div>
              {historyWindowVisible && (
                <div className="history-window-banner">
                  <span>
                    Показан фрагмент переписки вокруг найденного сообщения
                  </span>
                  <button
                    className="subtle"
                    disabled={busy || chatLoading || conversation.active}
                    onClick={() => void run(returnToLatest)}
                  >
                    Вернуться к последним сообщениям
                  </button>
                </div>
              )}
              <ChatMessages
                chat={activeChatId}
                requestKey={scrollRequest}
                target={historyFocus}
                status={busy ? stage || "Готовлю ответ…" : ""}
                onLatest={
                  historyWindowVisible
                    ? () => void run(returnToLatest)
                    : undefined
                }
              >
                {chatLoading && (
                  <ProcessStatus
                    kind="document"
                    label="Загружаю чат…"
                    compact
                  />
                )}
                {!chatLoading && !messages.length && (
                  <div className="welcome">
                    <h2>Привет, я {settings.name}.</h2>
                    <p>
                      Можно просто поговорить. А знакомые команды
                      <br />я выполню даже без подключения нейросети.
                    </p>
                    <div className="suggestions">
                      {[
                        "Открой загрузки",
                        "Запомни: я предпочитаю короткие ответы",
                        "Напомни завтра в 10 купить хлеб",
                        "Расскажи, чем ты можешь помочь",
                      ].map((text) => (
                        <button key={text} onClick={() => setDraft(text)}>
                          {text}
                          <span>↗</span>
                        </button>
                      ))}
                    </div>
                  </div>
                )}
                {messages.map((message) => {
                  const canContinue =
                    message.role === "assistant" &&
                    message.id === lastMessageId &&
                    !message.content.endsWith(
                      "[Генерация остановлена из-за повторов.]",
                    ) &&
                    !busy &&
                    !historyWindowVisible;
                  return (
                    <MessageItem
                      key={message.id}
                      message={message}
                      name={settings.name}
                      focus={
                        historyFocus?.id === message.id ? historyFocus : null
                      }
                      speakDisabled={busy}
                      continuable={canContinue}
                      continueDisabled={
                        canContinue && (conversation.active || chatLoading)
                      }
                      limit={canContinue ? replyLimit : ""}
                      onSpeak={speakMessage}
                      onContinue={continueAnswer}
                      onError={fail}
                      onNotice={setNotice}
                    />
                  );
                })}
                {busy && (
                  <StreamingAnswer
                    store={answerStore}
                    name={settings.name}
                    stage={stage}
                    readingProgress={readingProgress}
                    onStop={stop}
                  />
                )}
                <MemorySuggestions
                  key={restoredVersion}
                  compact
                  memories={memories}
                  conversationId={activeChatId}
                  candidates={memoryCandidates}
                  onChanged={memoryChanged}
                  onError={fail}
                  onOpen={() => setTab("memory")}
                />
              </ChatMessages>
              {selectedDocs.length > 0 && (
                <div className="document-strip">
                  {documents
                    .filter((doc) => selectedDocs.includes(doc.id))
                    .map((doc) => (
                      <div
                        className={
                          "doc-chip " +
                          (selectedDocs.includes(doc.id) ? "selected" : "")
                        }
                        key={doc.id}
                      >
                        <button
                          title="Открыть библиотеку документов"
                          aria-label={"▤ " + doc.name}
                          onClick={() => setTab("documents")}
                        >
                          ▤ {doc.name}
                          <small>
                            {" "}
                            · {doc.characters.toLocaleString("ru-RU")} символов
                            текста
                          </small>
                        </button>
                        <button
                          aria-label={"Убрать из вопроса " + doc.name}
                          disabled={busy || conversation.active || chatLoading}
                          onClick={() => toggleDocument(doc)}
                        >
                          ×
                        </button>
                      </div>
                    ))}
                  <button
                    type="button"
                    className="outline full-document-button"
                    disabled={
                      busy ||
                      recording ||
                      uploading ||
                      conversation.active ||
                      chatLoading
                    }
                    title="Последовательно прочитать все части выбранных файлов. Для большой книги это может занять длительное время; облачная модель расходует свой тариф."
                    onClick={() =>
                      void send(
                        draft.trim() ||
                          "Перескажи целиком прикреплённые документы, сохрани порядок событий и объясни, чем заканчивается текст.",
                        { fullDocument: true },
                      )
                    }
                  >
                    Пересказать целиком
                  </button>
                </div>
              )}
              <div className="composer-area">
                <form
                  className="composer"
                  onSubmit={(event) => {
                    event.preventDefault();
                    void send();
                  }}
                >
                  <textarea
                    ref={input}
                    aria-label="Сообщение"
                    disabled={conversation.active || chatLoading}
                    placeholder={
                      chatLoading
                        ? "Загружаю чат…"
                        : conversation.active
                          ? "Идёт голосовой разговор…"
                          : recording
                            ? "Идёт запись с микрофона…"
                            : searchNext
                              ? "Что найти в интернете?"
                              : "Напишите сообщение или команду…"
                    }
                    value={draft}
                    rows={2}
                    onChange={(event) => setDraft(event.target.value)}
                    onKeyDown={(event) => {
                      if (event.key === "Enter" && !event.shiftKey) {
                        event.preventDefault();
                        void send();
                      }
                    }}
                  />
                  <div className="composer-tools">
                    <div>
                      <button
                        type="button"
                        className="icon-button"
                        aria-label="Прикрепить документ"
                        disabled={
                          uploading || conversation.active || chatLoading
                        }
                        onClick={() => upload.current?.click()}
                      >
                        ＋
                      </button>
                      <button
                        type="button"
                        className={
                          "icon-button " + (recording ? "recording" : "")
                        }
                        aria-label={
                          recording ? "Остановить запись" : "Записать голос"
                        }
                        disabled={
                          busy ||
                          uploading ||
                          (!recording && (conversation.active || chatLoading))
                        }
                        onClick={() => run(toggleRecording)}
                      >
                        {recording ? "■" : "♩"}
                      </button>
                      <span>
                        {recording
                          ? "Микрофон включён"
                          : uploading
                            ? "Обрабатываю файл…"
                            : "Shift + Enter — новая строка"}
                      </span>
                    </div>
                    <button
                      type="button"
                      className={
                        "search-toggle " + (searchNext ? "selected" : "")
                      }
                      aria-label="Поиск в интернете для следующего сообщения"
                      aria-pressed={searchNext}
                      disabled={busy || conversation.active || recording}
                      onClick={() => {
                        if (!settings.search_enabled) {
                          setSettingsSection("search");
                          setTab("settings");
                          setNotice(
                            "Подключите поисковый сервис и разрешите веб-поиск в настройках.",
                          );
                        } else setSearchNext((value) => !value);
                      }}
                    >
                      ⌕ Поиск
                    </button>
                    {busy ? (
                      <button
                        className="send"
                        type="button"
                        onClick={stop}
                        aria-label="Остановить ответ"
                      >
                        ■
                      </button>
                    ) : (
                      <button
                        className="send"
                        type="submit"
                        disabled={
                          !draft.trim() ||
                          recording ||
                          conversation.active ||
                          chatLoading
                        }
                        aria-label="Отправить"
                      >
                        ↑
                      </button>
                    )}
                  </div>
                </form>
                <div className="composer-caption">
                  <span>
                    <i />
                    {settings.provider === "ollama"
                      ? "Локальная модель · "
                      : settings.provider === "chatgpt"
                        ? "Используется план ChatGPT · "
                        : "Внешний провайдер · "}
                    {settings.model}
                  </span>
                  {settings.provider === "chatgpt" && (
                    <button
                      className="text"
                      onClick={() => run(() => window.wiley.chatgptUsage())}
                    >
                      Лимиты ChatGPT
                    </button>
                  )}
                  <span>{scopeName}</span>
                </div>
              </div>
              <input
                ref={upload}
                hidden
                type="file"
                accept=".txt,.md,.json,.csv,.pdf,.docx"
                onChange={(event) => {
                  const file = event.target.files?.[0];
                  if (!file) return;
                  setUploading(true);
                  setUploadKind("document");
                  void run(async () => {
                    const data = new FormData();
                    data.append("file", file);
                    const chatId = activeChatRef.current;
                    const doc = await request<Doc>(
                      scoped("/documents", chatId),
                      "POST",
                      data,
                    );
                    if (chatId !== activeChatRef.current) return;
                    const canAttach = selectedDocsRef.current.length < 10;
                    toggleDocument(doc);
                    channel.current?.postMessage({ type: "documents-changed" });
                    setNotice(
                      canAttach
                        ? "Документ добавлен. Задайте вопрос по содержимому."
                        : "Документ загружен. Для вопроса можно выбрать до 10 файлов в разделе «Документы».",
                    );
                  }).finally(() => setUploading(false));
                  event.target.value = "";
                }}
              />
            </section>
            {companionOpen && (
              <aside className="companion-panel">
                <div className="companion-title">
                  <span>ВАШ АССИСТЕНТ</span>
                  <span className="live-dot" />
                  <button
                    className="panel-toggle"
                    aria-label="Скрыть аватара"
                    onClick={() => {
                      setCompanionOpen(false);
                      localStorage.setItem("wiley-companion-open", "false");
                    }}
                  >
                    ×
                  </button>
                </div>
                <Avatar
                  path={settings.avatar_path}
                  speaking={speaking}
                  signal={character}
                  settings={settings}
                  onPlayback={liveEnabled ? setLivePlayer : undefined}
                />
                <h2>{settings.name}</h2>
                <p>
                  {speaking
                    ? "Говорю с вами"
                    : busy
                      ? "Обдумываю ответ"
                      : settings.grammatical_gender === "feminine"
                        ? "Готова помочь"
                        : settings.grammatical_gender === "masculine"
                          ? "Готов помочь"
                          : "На связи"}
                </p>
                <div className="companion-details">
                  <div>
                    <span>Профиль</span>
                    <strong>
                      {
                        {
                          eco: "Экономичный",
                          balanced: "Сбалансированный",
                          quality: "Качество",
                        }[settings.profile]
                      }
                    </strong>
                  </div>
                  <div>
                    <span>Память</span>
                    <strong>{memories.length} записей</strong>
                  </div>
                  <div>
                    <span>Голос</span>
                    <strong>
                      {settings.speak_answers ? "Ответы вслух" : "По запросу"}
                    </strong>
                  </div>
                </div>
                <button
                  className="outline full"
                  onClick={() => {
                    setSettingsSection("personality");
                    setTab("settings");
                  }}
                >
                  Настроить персонажа
                </button>
                <div className="tip">
                  <span>ПОДСКАЗКА</span>
                  <p>
                    «Запомни: …» — сохранит важное. Вы всегда можете посмотреть
                    и удалить записи.
                  </p>
                </div>
              </aside>
            )}
          </div>
        )}

        {tab === "monitor" && <MonitorPanel />}
        {tab === "models" && (
          <section className="page scroll-page">
            <div className="page-heading">
              <div>
                <span className="eyebrow">СВОБОДА ВЫБОРА</span>
                <h1>Модели и голос</h1>
                <p>Компоненты меняются. Ваша история и память остаются.</p>
              </div>
              <button
                className="outline"
                onClick={() =>
                  run(async () => {
                    const status = await refreshModels();
                    if (!status.connected) throw new Error(status.error);
                    setVoice(await request("/voice"));
                    setNotice("Список обновлён");
                  })
                }
              >
                ↻ Обновить
              </button>
            </div>
            <ComponentPanel
              onReady={() =>
                void run(async () => {
                  await refreshModels();
                })
              }
            />
            <div
              className="model-categories"
              role="tablist"
              aria-label="Категории моделей"
            >
              {[
                { id: "llm", name: "Мозг", hint: "Общение и понимание команд" },
                {
                  id: "embeddings",
                  name: "Семантический поиск",
                  hint: "Память и документы по смыслу",
                },
                {
                  id: "tts",
                  name: "Озвучка",
                  hint: "Модель и голос ассистента",
                },
                {
                  id: "stt",
                  name: "Распознавание голоса",
                  hint: "Преобразование речи в текст",
                },
              ].map((category) => (
                <button
                  key={category.id}
                  role="tab"
                  aria-selected={modelCategory === category.id}
                  className={modelCategory === category.id ? "selected" : ""}
                  onClick={() => setModelCategory(category.id)}
                >
                  <strong>{category.name}</strong>
                  <span>{category.hint}</span>
                </button>
              ))}
            </div>
            <div className="section-label">
              КАТАЛОГ ·{" "}
              {
                {
                  llm: "МОЗГ",
                  tts: "ОЗВУЧКА",
                  stt: "РАСПОЗНАВАНИЕ ГОЛОСА",
                  embeddings: "ПОИСК ПО СМЫСЛУ",
                }[modelCategory]
              }
            </div>
            <div className="model-grid">
              {catalog
                .filter((item) => item.kind === modelCategory)
                .map((item) => {
                  const ready =
                    item.kind === "llm"
                      ? installed.some((model) => model.id === item.id)
                      : item.kind === "stt"
                        ? voice.installed_stt.includes(item.id)
                        : item.engine === "silero"
                          ? voice.silero_installed
                          : item.engine === "silero_v5_6"
                            ? voice.silero_v5_6_installed
                            : item.engine === "qwen3"
                              ? voice.qwen3_installed
                              : item.engine === "piper"
                                ? voice.piper_available &&
                                  voice.piper_voices?.some(
                                    (v) => v.name === item.voice && v.installed,
                                  )
                                : voice.voices.length > 0;
                  const downloading =
                    jobs.some(
                      (job) =>
                        job.model === item.id &&
                        ["queued", "running"].includes(job.status),
                    ) || voiceDownloading === item.id;
                  return (
                    <article className="model-card" key={item.id}>
                      <div className="model-card-top">
                        <span className={"kind " + item.kind}>
                          {
                            {
                              llm: "МОЗГ",
                              tts: "ОЗВУЧКА",
                              stt: "РАСПОЗНАВАНИЕ",
                            }[item.kind]
                          }
                        </span>
                        <span className="muted">{item.engine}</span>
                      </div>
                      <h2>{item.name}</h2>
                      <p>{item.description}</p>
                      <div className="model-properties">
                        <span>{item.size}</span>
                        <span>{item.languages}</span>
                        <span>{item.license}</span>
                      </div>
                      <div className="model-card-footer">
                        <span className={ready ? "ready" : "muted"}>
                          {ready ? "● Установлена" : "Не установлена"}
                        </span>
                        {item.kind === "tts" && ready ? (
                          <button
                            className="outline"
                            onClick={() =>
                              run(async () => {
                                await save({
                                  ...settings,
                                  tts_engine:
                                    item.engine as Settings["tts_engine"],
                                  tts_voice: item.voice || "",
                                  openvoice_enabled: false,
                                });
                                setSettingsSection("speech");
                                setTab("settings");
                              })
                            }
                          >
                            Выбрать голос
                          </button>
                        ) : ready ? (
                          <button
                            className="outline"
                            disabled={busy || conversation.active}
                            onClick={() =>
                              run(async () => {
                                await save({
                                  ...settings,
                                  ...(item.kind === "llm"
                                    ? { model: item.id }
                                    : {
                                        stt_model:
                                          item.id as Settings["stt_model"],
                                      }),
                                });
                              })
                            }
                          >
                            Выбрать
                          </button>
                        ) : (
                          <button
                            className="primary"
                            disabled={
                              downloading ||
                              (item.kind !== "llm" && Boolean(voiceDownloading))
                            }
                            onClick={() => run(() => download(item))}
                          >
                            {downloading ? "Загружается…" : "↓ Скачать"}
                          </button>
                        )}
                      </div>
                    </article>
                  );
                })}
            </div>
            {modelCategory === "embeddings" && activeChatId && (
              <SemanticSearch
                settings={settings}
                conversationId={activeChatId}
                onSave={save}
                onError={fail}
              />
            )}
            {jobs.length > 0 && (
              <div className="card">
                <h2>Загрузки</h2>
                {jobs.map((job) => (
                  <div className="download-row" key={job.id}>
                    <div>
                      <strong>{job.model}</strong>
                      <p>{job.detail}</p>
                      {job.total > 0 && (
                        <progress value={job.completed} max={job.total} />
                      )}
                    </div>
                    {["queued", "running"].includes(job.status) && (
                      <button
                        className="outline"
                        onClick={() =>
                          run(async () => {
                            await request("/jobs/" + job.id, "DELETE");
                            setJobs(await request("/jobs"));
                          })
                        }
                      >
                        Остановить
                      </button>
                    )}
                  </div>
                ))}
              </div>
            )}
            {modelCategory === "llm" && (
              <div className="two-columns">
                <div className="card">
                  <h2>Своя модель GGUF</h2>
                  <p>
                    Импорт в выбранный сервер Ollama. Исходный файл сохраняется;
                    движок создаёт свою копию.
                  </p>
                  <label>
                    Имя модели
                    <input
                      placeholder="wiley-local"
                      value={customModel}
                      onChange={(event) => setCustomModel(event.target.value)}
                    />
                  </label>
                  <button
                    className="outline"
                    disabled={!customModel.trim()}
                    onClick={() => run(importModel)}
                  >
                    Выбрать файл и импортировать
                  </button>
                </div>
                <div className="card">
                  <h2>Установленные модели</h2>
                  {installed.length ? (
                    installed.map((item) => (
                      <div className="installed-row" key={item.id}>
                        <span>
                          {item.id}
                          <small>
                            {item.size
                              ? (item.size / 1e9).toFixed(1) + " ГБ на диске"
                              : "Модель сервера"}
                          </small>
                        </span>
                        <button
                          className="outline"
                          disabled={busy || conversation.active}
                          onClick={() =>
                            run(() => save({ ...settings, model: item.id }))
                          }
                        >
                          {settings.model === item.id ? "Выбрана" : "Выбрать"}
                        </button>
                      </div>
                    ))
                  ) : (
                    <p>Подключите сервер или скачайте модель из каталога.</p>
                  )}
                  <button
                    className="subtle"
                    onClick={() =>
                      run(async () => {
                        await request("/models/unload", "POST");
                        setNotice("Запрос на выгрузку модели отправлен");
                      })
                    }
                  >
                    Выгрузить активную модель из памяти
                  </button>
                </div>
              </div>
            )}
          </section>
        )}

        {(tab === "tasks" || tab === "notes") && (
          <Productivity
            key={pageKey(tab)}
            mode={tab}
            conversationId={activeChatId}
            onError={fail}
          />
        )}
        {tab === "documents" && activeChatId && !chatLoading && (
          <DocumentPanel
            key={pageKey("documents")}
            conversationId={activeChatId}
            projectName={currentProject?.name}
            selected={selectedDocs}
            disabled={
              busy ||
              conversation.active ||
              uploading ||
              recording ||
              chatLoading
            }
            onToggle={toggleDocument}
            onChanged={documentsChanged}
            onChat={() => setTab("chat")}
            onError={fail}
          />
        )}
        {tab === "calendar" && activeChatId && !chatLoading && (
          <CalendarPanel
            key={pageKey("calendar")}
            conversationId={activeChatId}
            scopeName={scopeName}
            onError={fail}
          />
        )}
        {tab === "capabilities" && <Capabilities onError={fail} />}
        {tab === "integrations" && activeChatId && !chatLoading && (
          <HomeAssistantPanel
            key={pageKey("integrations")}
            conversationId={activeChatId}
            scopeName={scopeName}
          />
        )}
        {activeChatId && (
          <TelegramPanel
            key={panelKey("telegram")}
            conversationId={activeChatId}
            visible={tab === "telegram"}
          />
        )}
        {tab === "contacts" && activeChatId && !chatLoading && (
          <ContactsPanel
            key={pageKey("contacts")}
            conversationId={activeChatId}
          />
        )}
        {activeChatId && (
          <MailPanel
            key={panelKey("mail")}
            conversationId={activeChatId}
            scopeName={scopeName}
            visible={tab === "mail"}
          />
        )}

        {tab === "memory" && (
          <MemoryPanel
            key={pageKey("memory")}
            memories={memories}
            conversationId={activeChatId}
            scopeName={scopeName}
            candidates={memoryCandidates}
            onChanged={memoryChanged}
            onError={fail}
            suggestionsEnabled={settings.memory_suggestions}
          />
        )}

        {tab === "commands" && (
          <section className="page scroll-page">
            <div className="page-heading">
              <div>
                <span className="eyebrow">ПОНЯТНЫЕ ДЕЙСТВИЯ</span>
                <h1>Команды и сценарии</h1>
                <p>
                  Привычные названия для папок, файлов, приложений и сайтов.
                </p>
              </div>
            </div>
            <div className="card builtin-commands">
              <span>УЖЕ МОЖНО СКАЗАТЬ</span>
              <p>
                «Открой загрузки» · «Запусти блокнот» · «Открой гитхаб» ·
                «Открой https://example.com»
              </p>
            </div>
            <Applications
              aliases={aliasList}
              disabled={busy || conversation.active || recording || uploading}
              onError={fail}
              onChanged={async () =>
                setAliasList(
                  (await request<{ custom: Alias[] }>("/aliases")).custom,
                )
              }
            />
            <ToolAccess
              onError={fail}
              onSaved={async () => {
                acceptSettings(await request<Settings>("/settings"));
                channel.current?.postMessage({ type: "settings" });
              }}
            />
            <DeviceAudio />
            <ActivePlayer onChanged={async () => { acceptSettings(await request<Settings>("/settings")); channel.current?.postMessage({ type: "settings" }); }} />
            <YandexMusic
              onChanged={async () => {
                acceptSettings(await request<Settings>("/settings"));
                channel.current?.postMessage({ type: "settings" });
              }}
            />
            <ActionLog />
            {activeChatId && (
              <PlanHistory
                key={pageKey("plan-history")}
                conversationId={activeChatId}
                scopeName={scopeName}
              />
            )}
            <RoutinePanel
              key={activeChatId + ":" + restoredVersion}
              conversationId={activeChatId}
              scopeName={scopeName}
              aliasesVersion={JSON.stringify(aliasList)}
              disabled={
                busy ||
                conversation.active ||
                recording ||
                uploading ||
                chatLoading
              }
              onError={fail}
              onRun={async (text) => {
                setTab("chat");
                await send(text);
              }}
            />
            <form
              className="card"
              onSubmit={(event) => {
                event.preventDefault();
                void run(async () => {
                  await request("/aliases", "POST", alias);
                  setAlias({ name: "", kind: "folder", target: "" });
                  setAliasList(
                    (await request<{ custom: Alias[] }>("/aliases")).custom,
                  );
                });
              }}
            >
              <h2>Добавить своё название</h2>
              <div className="two-columns">
                <label>
                  Название
                  <input
                    placeholder="папка проектов"
                    value={alias.name}
                    onChange={(event) =>
                      setAlias((value) => ({
                        ...value,
                        name: event.target.value,
                      }))
                    }
                    required
                  />
                </label>
                <label>
                  Тип
                  <select
                    value={alias.kind}
                    onChange={(event) =>
                      setAlias((value) => ({
                        ...value,
                        kind: event.target.value,
                      }))
                    }
                  >
                    <option value="folder">Папка</option>
                    <option value="file">Файл</option>
                    <option value="app">Приложение</option>
                    <option value="url">Сайт</option>
                  </select>
                </label>
              </div>
              <label>
                Путь или адрес
                <div className="input-with-button">
                  <input
                    placeholder={
                      alias.kind === "url"
                        ? "https://example.com"
                        : "D:\projects"
                    }
                    value={alias.target}
                    onChange={(event) =>
                      setAlias((value) => ({
                        ...value,
                        target: event.target.value,
                      }))
                    }
                    required
                  />
                  {alias.kind !== "url" && (
                    <button
                      className="outline"
                      type="button"
                      onClick={() =>
                        run(async () => {
                          const file = await window.wiley.pickFile(alias.kind);
                          if (file)
                            setAlias((value) => ({ ...value, target: file }));
                        })
                      }
                    >
                      Обзор
                    </button>
                  )}
                </div>
              </label>
              <button
                className="primary"
                disabled={!alias.name.trim() || !alias.target.trim()}
              >
                Сохранить команду
              </button>
            </form>
            <div className="card">
              <h2>Мои команды</h2>
              {aliasList.map((item) => (
                <div className="alias-row" key={item.id}>
                  <div>
                    <strong>«Открой {item.name}»</strong>
                    <small>{item.target}</small>
                  </div>
                  <button
                    className="subtle danger"
                    onClick={() =>
                      run(async () => {
                        await request("/aliases/" + item.id, "DELETE");
                        setAliasList((items) =>
                          items.filter((value) => value.id !== item.id),
                        );
                      })
                    }
                  >
                    Удалить
                  </button>
                </div>
              ))}
              {!aliasList.length && (
                <p>Добавьте названия для того, что открываете чаще всего.</p>
              )}
            </div>
          </section>
        )}

        {tab === "settings" && (
          <section className="page scroll-page settings-page">
            <div className="page-heading settings-heading">
              <div>
                <h1>Настройки ассистента</h1>
                <p>
                  Выберите раздел. Черновики сохраняются при переходе между
                  разделами.
                </p>
              </div>
              <button
                className="primary"
                disabled={
                  busy || conversation.active || voiceSaving || appearanceSaving || settingsSaving
                }
                onClick={() => run(() => save())}
              >
                Сохранить
              </button>
            </div>
            <div className="settings-shell">
              <SettingsNavigation
                active={settingsSection}
                onChange={setSettingsSection}
              />
              <div className="settings-content">
                {settingsSection === "storage" && <div id="settings-panel-storage" role="tabpanel" aria-labelledby="settings-tab-storage" className="settings-panel"><StoragePanel /></div>}
                {settingsSection === "downloads" && <div id="settings-panel-downloads" role="tabpanel" aria-labelledby="settings-tab-downloads" className="settings-panel"><DownloadsPanel /></div>}
                <div id="settings-panel-mobile" role="tabpanel" aria-labelledby="settings-tab-mobile" hidden={settingsSection !== "mobile"} className="settings-panel">
                  {settingsSection === "mobile" && <MobilePanel />}
                </div>
                <div
                  id="settings-panel-appearance"
                  role="tabpanel"
                  aria-labelledby="settings-tab-appearance"
                  hidden={settingsSection !== "appearance"}
                  className="settings-panel"
                >
                  <AppearancePanel
                    value={settings}
                    onChange={saveAppearance}
                    saving={appearanceSaving}
                  />
                </div>
                <div
                  id="settings-panel-personality"
                  role="tabpanel"
                  aria-labelledby="settings-tab-personality"
                  hidden={settingsSection !== "personality"}
                  className="settings-panel"
                >
                  <div className="card">
                    <h2>Личность</h2>
                    <label className="checkbox">
                      <input type="checkbox" checked={settings.semantic_commands}
                        onChange={(event) => setSettings({ ...settings, semantic_commands: event.target.checked })} />
                      Подбор свободных команд (3.4)
                    </label>
                    <p className="help">Выбранная модель подбирает установленное приложение или действие со звуком для свободной просьбы. Перед изменением требуется подтверждение. Точные команды работают как прежде.</p>
                    <label className="checkbox">
                      <input
                        type="checkbox"
                        checked={settings.task_understanding}
                        onChange={(event) =>
                          setSettings({
                            ...settings,
                            task_understanding: event.target.checked,
                          })
                        }
                      />
                      Понимать свободные просьбы о задачах
                    </label>
                    <p className="help">
                      Используется выбранная модель. Перед изменением
                      показываются задача и точный срок. Подтвердите план словом
                      «да» или отмените.
                    </p>
                    <label className="checkbox">
                      <input
                        type="checkbox"
                        checked={settings.plan_understanding}
                        onChange={(event) =>
                          setSettings({
                            ...settings,
                            plan_understanding: event.target.checked,
                          })
                        }
                      />
                      Понимать составные просьбы, заметки и календарь
                    </label>
                    <p className="help">
                      Выбранная модель составляет план до шести локальных
                      действий. WileyAI уточняет запись и время, показывает все
                      изменения и ждёт «выполни план» или «да». Условия и
                      внешние действия задайте отдельно.
                    </p>
                    <label className="checkbox">
                      <input
                        type="checkbox"
                        checked={settings.memory_suggestions}
                        onChange={(event) =>
                          setSettings({
                            ...settings,
                            memory_suggestions: event.target.checked,
                          })
                        }
                      />
                      Предлагать память из разговоров
                    </label>
                    <p className="help">
                      Локальные предложения из новых реплик. Они сохраняются в
                      память только после принятия.
                    </p>
                    <label>
                      Имя
                      <input
                        value={settings.name}
                        onChange={(event) =>
                          setSettings({ ...settings, name: event.target.value })
                        }
                      />
                    </label>
                    <label>
                      Характер и манера общения
                      <textarea
                        rows={5}
                        value={settings.personality}
                        onChange={(event) =>
                          setSettings({
                            ...settings,
                            personality: event.target.value,
                          })
                        }
                      />
                    </label>
                    <PersonalityStyle value={settings.response_style} onChange={(response_style) => setSettings({ ...settings, response_style })} />
                    <label>
                      Род речи персонажа
                      <select
                        aria-label="Род речи персонажа"
                        value={settings.grammatical_gender}
                        onChange={(event) =>
                          setSettings({
                            ...settings,
                            grammatical_gender: event.target
                              .value as Settings["grammatical_gender"],
                          })
                        }
                      >
                        <option value="feminine">
                          Женский · готова, поняла
                        </option>
                        <option value="masculine">
                          Мужской · готов, понял
                        </option>
                        <option value="neutral">Без указания рода</option>
                      </select>
                    </label>
                    <p className="help">
                      Определяет, как Уайли говорит о себе. Эта настройка не
                      зависит от выбранного голоса.
                    </p>
                  </div>
                </div>
                <div
                  id="settings-panel-brain"
                  role="tabpanel"
                  aria-labelledby="settings-tab-brain"
                  hidden={settingsSection !== "brain"}
                  className="settings-panel"
                >
                  <div className="card">
                    <h2>Подключение модели</h2>
                    <SettingsSwitch
                      label="Модель для общения"
                      description="При отключении остаются системные команды. Подключение и выбранная модель сохраняются."
                      checked={settings.llm_enabled !== false}
                      onChange={(value) => setSettings({ ...settings, llm_enabled: value })}
                    />
                    <SettingsSwitch label="Интеллектуальное понимание команд" description="Использует выбранную локальную модель для понимания нестандартных просьб и выбора доступных инструментов" checked={settings.intent_gate} onChange={(value) => setSettings({ ...settings, intent_gate: value })} />
                    {settings.provider === "ollama" && <label>
                      Быстрая модель для простых вопросов
                      <input value={settings.fast_model ?? ""} maxLength={200} placeholder="Пусто — ручной выбор"
                        onChange={(event) => setSettings({ ...settings, fast_model: event.target.value })} />
                      <small>Укажите точный тег установленной модели локального Ollama. Основная модель отвечает на остальные вопросы.</small>
                    </label>}
                    <label>
                      Движок
                      <select
                        aria-label="Движок"
                        value={settings.provider}
                        onChange={(event) => {
                          setApiKey("");
                          setKeyTouched(false);
                          setSettings({
                            ...settings,
                            provider: event.target
                              .value as Settings["provider"],
                            base_url:
                              event.target.value === "ollama"
                                ? "http://127.0.0.1:11434"
                                : event.target.value === "chatgpt"
                                  ? "https://api.openai.com/v1"
                                  : "https://example.com/v1",
                            model:
                              event.target.value === "chatgpt"
                                ? ""
                                : settings.model,
                          });
                        }}
                      >
                        <option value="ollama">Ollama</option>
                        <option value="compatible">Совместимый API</option>
                        <option value="chatgpt">
                          ChatGPT · вход через аккаунт
                        </option>
                      </select>
                    </label>
                    {settings.provider === "chatgpt" ? (
                      <ChatGPTConnection
                        model={settings.model}
                        connectionId={settings.chatgpt_connection}
                        onSelect={(connection, model) =>
                          setSettings({
                            ...settings,
                            chatgpt_connection: connection,
                            model,
                          })
                        }
                        onConnected={async (connection, model) => {
                          await save({
                            ...settings,
                            provider: "chatgpt",
                            base_url: "https://api.openai.com/v1",
                            chatgpt_connection: connection,
                            model,
                          });
                          setNotice(
                            "ChatGPT подключён. WileyAI использует его ответы, в том числе в голосовом разговоре.",
                          );
                        }}
                      />
                    ) : (
                      <>
                        <label>
                          Адрес сервера
                          <input
                            value={settings.base_url}
                            onChange={(event) =>
                              setSettings({
                                ...settings,
                                base_url: event.target.value,
                              })
                            }
                          />
                        </label>
                        <label>
                          Идентификатор модели
                          <input
                            value={settings.model}
                            onChange={(event) =>
                              setSettings({
                                ...settings,
                                model: event.target.value,
                              })
                            }
                          />
                        </label>
                        <label>
                          Ключ API
                          <input
                            type="password"
                            autoComplete="off"
                            placeholder={
                              settings.has_api_key
                                ? "Ключ сохранён в Windows"
                                : "Если требуется провайдером"
                            }
                            value={apiKey}
                            onChange={(event) => {
                              setApiKey(event.target.value);
                              setKeyTouched(true);
                            }}
                          />
                        </label>
                      </>
                    )}
                    <label>
                      Контекст, токенов
                      <input
                        type="number"
                        min={1024}
                        max={32768}
                        step={1024}
                        value={settings.context_tokens}
                        onChange={(event) =>
                          setSettings({
                            ...settings,
                            context_tokens: Number(event.target.value),
                          })
                        }
                      />
                    </label>
                    {settings.provider !== "chatgpt" && (
                      <>
                        <label>
                          Максимальная длина ответа, токенов
                          <input
                            type="number"
                            min={256}
                            max={8192}
                            step={256}
                            value={settings.response_tokens}
                            onChange={(event) =>
                              setSettings({
                                ...settings,
                                response_tokens: Number(event.target.value),
                              })
                            }
                          />
                        </label>
                        <label>
                          Профиль производительности
                          <select
                            value={settings.profile}
                            onChange={(event) =>
                              setSettings({
                                ...settings,
                                profile: event.target
                                  .value as Settings["profile"],
                              })
                            }
                          >
                            <option value="eco">
                              Экономичный · выгрузка через 1 минуту
                            </option>
                            <option value="balanced">
                              Сбалансированный · 5 минут
                            </option>
                            <option value="quality">Качество · 15 минут</option>
                          </select>
                        </label>
                      </>
                    )}
                    <details className="settings-help">
                      <summary>Контекст и подключение</summary>
                      <p className="help">
                        На ответ выделяется до половины выбранного контекста.
                        Если лимит достигнут, появится пояснение и кнопка
                        продолжения. Увеличение контекста требует больше памяти.
                      </p>
                      <p className="help">
                        Сохраните настройки, затем обновите список в разделе
                        «Модели». Облако подключается только по вашему выбору.
                      </p>
                    </details>
                  </div>
                  {settingsSection === "brain" && <CloudProviderGroups
                    provider={savedSettings.current?.provider || settings.provider}
                    busy={busy}
                    onChanged={refreshModels}
                    onError={fail}
                  />}
                  {settingsSection === "brain" && <>
                    <ScreenContextPanel onError={fail} onClear={() => setScreenReply("")} chatId={activeChatId} />
                    <WindowTextPanel onError={fail} />
                  </>}
                </div>
                <div
                  id="settings-panel-speech"
                  role="tabpanel"
                  aria-labelledby="settings-tab-speech"
                  hidden={settingsSection !== "speech"}
                  className="settings-panel"
                >
                  <div className="card">
                    <h2>Речь и озвучка</h2>
                    <p className="help">
                      Движок, голос и автоматическая озвучка сохраняются сразу.{" "}
                      {voiceSaving
                        ? "Сохраняю…"
                        : "Ответы читаются по мере готовности фраз."}
                    </p>
                    <label>
                      Движок озвучки
                      <select
                        aria-label="Движок озвучки"
                        value={
                          usesOpenVoice(settings)
                            ? "openvoice"
                            : settings.tts_engine
                        }
                        onChange={(event) =>
                          saveVoice(
                            selectSpeechEngine(event.target.value, settings),
                          )
                        }
                      >
                        <option value="silero">Silero · русский язык</option>
                        <option value="silero_v5_6">
                          Silero 5.6 · выразительная интонация
                        </option>
                        <option value="piper">
                          Piper · дополнительные голоса
                        </option>
                        <option value="openvoice">
                          OpenVoice · тембр Миты поверх Piper / Silero
                        </option>
                        <option value="qwen3">
                          Qwen3-TTS · экспериментальный
                        </option>
                        <option value="sapi">Системные голоса Windows</option>
                        <option value="cloud">Облачная озвучка · API</option>
                      </select>
                    </label>
                    {settings.tts_engine !== "cloud" && (
                      <label>
                        Голос ассистента
                        <select
                          aria-label="Голос ассистента"
                          value={settings.tts_voice}
                          onChange={(event) =>
                            saveVoice({
                              tts_voice: event.target.value,
                            })
                          }
                        >
                          <option value="">
                            {settings.tts_engine.startsWith("silero")
                              ? "Ксения · по умолчанию"
                              : settings.tts_engine === "piper"
                                ? "Ирина · по умолчанию"
                                : settings.tts_engine === "qwen3"
                                  ? "Serena · по умолчанию"
                                  : "Голос Windows по умолчанию"}
                          </option>
                          {(settings.tts_engine.startsWith("silero")
                            ? [
                                { name: "xenia", language: "Ксения · русский" },
                                { name: "baya", language: "Бая · русский" },
                                { name: "aidar", language: "Айдар · русский" },
                                {
                                  name: "eugene",
                                  language: "Евгений · русский",
                                },
                                {
                                  name: "kseniya",
                                  language: "Ксения, вариант · русский",
                                },
                              ]
                            : settings.tts_engine === "piper"
                              ? (voice.piper_voices || []).map((v) => ({
                                  name: v.name,
                                  language:
                                    v.label +
                                    (v.installed
                                      ? " · установлен"
                                      : " · нужно скачать"),
                                }))
                              : settings.tts_engine === "qwen3"
                                ? voice.qwen3_voices || []
                                : voice.voices
                          ).map((item) => (
                            <option key={item.name} value={item.name}>
                              {item.name} · {item.language}
                            </option>
                          ))}
                        </select>
                      </label>
                    )}
                    {usesOpenVoice(settings) && (
                      <OpenVoiceSettings
                        settings={settings}
                        onChange={saveVoice}
                        disabled={
                          speaking || conversation.active || voiceSaving
                        }
                        onError={fail}
                        onNotice={setNotice}
                      />
                    )}
                    {settings.tts_engine === "cloud" && (
                      <CloudSpeechSettings
                        settings={settings}
                        onChange={saveVoice}
                        flush={() => voiceSave.current}
                        disabled={
                          speaking || conversation.active || voiceSaving
                        }
                        onError={fail}
                        onNotice={setNotice}
                      />
                    )}
                    {settings.tts_engine === "qwen3" && (
                      <>
                        <label>
                          Устройство Qwen3-TTS
                          <select
                            aria-label="Устройство Qwen3-TTS"
                            value={settings.tts_device}
                            onChange={(event) =>
                              saveVoice({
                                tts_device: event.target
                                  .value as Settings["tts_device"],
                              })
                            }
                          >
                            <option value="auto">
                              Автоматически · CUDA при свободной памяти, иначе
                              CPU
                            </option>
                            <option value="cuda">
                              Видеокарта NVIDIA · CUDA
                            </option>
                            <option value="cpu">
                              Процессор · CPU, медленнее
                            </option>
                          </select>
                        </label>
                        <details className="settings-help">
                          <summary>
                            Установка и производительность Qwen3-TTS
                          </summary>
                          <p className="help">
                            {voice.qwen3_available
                              ? "Отдельный движок установлен."
                              : "Установите компонент Qwen3-TTS CPU в разделе «Модели → Компоненты»."}{" "}
                            {voice.qwen3_installed
                              ? "Веса установлены."
                              : "Скачайте веса в «Модели → Озвучка»."}{" "}
                            Для CUDA нужно минимум 3,5 ГБ свободной видеопамяти.
                            Длинные ответы читаются частями. Паузы зависят от
                            скорости подготовки следующей фразы; дополнительная
                            ОЗУ сама по себе не ускоряет синтез. В
                            автоматическом режиме занятая или недоступная
                            видеокарта заменяется CPU. Модель загружается один
                            раз на ответ и читает готовые фразы; при остановке
                            память освобождается. На CPU возможна долгая
                            подготовка. Русская речь у готовых тембров может
                            иметь акцент. Для мягкого женского голоса попробуйте
                            Serena.
                          </p>
                        </details>
                      </>
                    )}
                    <label className="checkbox">
                      <input
                        type="checkbox"
                        checked={settings.speak_answers}
                        onChange={(event) =>
                          saveVoice({
                            speak_answers: event.target.checked,
                          })
                        }
                      />
                      Озвучивать ответы автоматически
                    </label>
                    <label>
                      Озвучивание действий
                      <select aria-label="Озвучивание действий" value={settings.action_speech || "brief"} disabled={speaking || conversation.active || voiceSaving} onChange={(event) => saveVoice({ action_speech: event.target.value as Settings["action_speech"] })}>
                        <option value="brief">Кратко</option>
                        <option value="full">Подробно</option>
                        <option value="off">Без озвучки действий</option>
                      </select>
                    </label>
                    <button
                      className="outline"
                      disabled={speaking || conversation.active || voiceSaving}
                      onClick={() =>
                        run(() =>
                          speak(
                            "Привет! Я Уайли. Давай начнём.",
                            settings,
                            undefined,
                            true,
                          ),
                        )
                      }
                    >
                      ♪ Прослушать голос
                    </button>
                    <p className="help">
                      Escape останавливает озвучку. Ctrl+Alt+Esc работает и в
                      других приложениях. Локальные голоса скачиваются в «Модели
                      → Озвучка», облачные настраиваются выше.
                    </p>
                  </div>
                </div>
                <div
                  id="settings-panel-microphone"
                  role="tabpanel"
                  aria-labelledby="settings-tab-microphone"
                  hidden={settingsSection !== "microphone"}
                  className="settings-panel"
                >
                  <AudioDevices
                    settings={settings}
                    onChange={setSettings}
                    disabled={
                      settingsSection !== "microphone" ||
                      busy ||
                      recording ||
                      uploading ||
                      speaking
                    }
                    conversationActive={conversation.active}
                  />
                  <EndpointSettings settings={settings} onChange={setSettings} />
                  <div className="card"><h2>Действующий режим разговора</h2>{voicePolicyView()}</div>
                  <div className="card">
                    <h2>Распознавание и разговор</h2>
                    <label>
                      Условия записи
                      <select
                        aria-label="Условия записи"
                        value={settings.stt_environment}
                        onChange={(event) =>
                          setSettings({
                            ...settings,
                            stt_environment: event.target
                              .value as Settings["stt_environment"],
                          })
                        }
                      >
                        <option value="normal">Обычная комната</option>
                        <option value="music">Музыка и шум</option>
                      </select>
                    </label>
                    <p className="help">
                      «Музыка и шум» отключает автоусиление фона, фильтрует
                      крайние частоты микрофона разговора и строже отсекает
                      участки без речи. В резервном RMS-режиме первые 0,6 секунды
                      помолчите для измерения фона. В этом окружении фразы
                      принимаются после обращения по имени. Громкий вокал может
                      распознаваться как речь; наушники или более тихая музыка
                      помогут больше.
                    </p>
                    <label>Обработка новых фраз во время выполнения<select aria-label="Обработка новых фраз во время выполнения" value={settings.conversation_queue_mode} onChange={(event) => setSettings({ ...settings, conversation_queue_mode: event.target.value as Settings["conversation_queue_mode"] })}><option value="sequential">Последовательно — рекомендуется</option><option value="latest">Сохранять последнюю фразу</option><option value="queue">Очередь до трёх фраз</option></select></label>
                    <SettingsSwitch label="Слушать, пока модель думает" description={settings.conversation_queue_mode === "sequential" ? "В последовательном режиме новые фразы не записываются до завершения запроса. Остановить ответ можно кнопкой; включённое перебивание озвучки по имени сохраняется." : "При включении сохраняется последняя фраза или очередь до трёх. Повторы текущей просьбы и записи старше 15 секунд не выполняются. Stop очищает очередь."} disabled={settings.conversation_queue_mode === "sequential"} checked={settings.conversation_listen_while_thinking} onChange={(value) => setSettings({ ...settings, conversation_listen_while_thinking: value })} />
                    <SettingsSwitch label="Принимать фразы только после обращения по имени" description={settings.stt_environment === "music" ? "В музыкальном профиле имя обязательно независимо от этого переключателя — для защиты от фонового вокала." : "Выключено: начатый кнопкой разговор принимает обычные фразы без повторения имени. Это не включает фоновое пробуждение."} checked={settings.conversation_wake_required} onChange={(value) => setSettings({ ...settings, conversation_wake_required: value })} />
                    <label>
                      Активационная фраза
                      <input
                        value={settings.conversation_wake_word}
                        maxLength={40}
                        onChange={(event) =>
                          setSettings({
                            ...settings,
                            conversation_wake_word: event.target.value,
                          })
                        }
                      />
                    </label>
                    <SettingsSwitch label="Экспериментально: перебивать озвучку обращением по имени" description="Во время ответа микрофон проверяет обращение по имени и отбрасывает совпадения с собственной озвучкой. Когда ответ закончен, обычным репликам имя нужно только по вашей настройке или в музыкальном профиле." checked={settings.conversation_barge_in} onChange={(value) => setSettings({ ...settings, conversation_barge_in: value })} />
                    <p className="help">
                      Только для перебивания озвучки команды должны начинаться с
                      активационной фразы, например «Уайли, пауза» или «Уайли,
                      стоп». Микрофон работает и во время озвучки; совпадения с
                      произносимым текстом отбрасываются. Сначала проверяется
                      обращение, затем отменяются ответ и очередь.
                      Распознавание добавляет задержку и нагрузку. Ввод через
                      колонки зависит от эхоподавления устройства; режим можно
                      выключить. Это не фоновое прослушивание при закрытом
                      разговоре.
                    </p>
                    <label>
                      Максимальная длина реплики, секунд
                      <input
                        type="number"
                        min={25}
                        max={120}
                        value={settings.conversation_max_seconds}
                        onChange={(event) =>
                          setSettings({
                            ...settings,
                            conversation_max_seconds: Number(
                              event.target.value,
                            ),
                          })
                        }
                      />
                    </label>
                    <p className="help">
                      От 25 до 120 секунд одной записи. Более длинная
                      непрерывная речь делится на части. При выключенном требовании имени обычный разговор принимает фразы без обращения, кроме музыкального профиля.
                    </p>
                    <label>
                      Модель распознавания
                      <select
                        aria-label="Модель распознавания"
                        value={settings.stt_model}
                        onChange={(event) =>
                          setSettings({
                            ...settings,
                            stt_model: event.target
                              .value as Settings["stt_model"],
                          })
                        }
                      >
                        {["tiny", "base", "small", "gigaam-v3"].map((value) => (
                          <option key={value} value={value}>
                            {value === "gigaam-v3"
                              ? "GigaAM v3 · E2E RNN-T"
                              : `Whisper ${value}`}
                            {voice.installed_stt.includes(value)
                              ? " · установлена"
                              : " · нужно скачать"}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label>
                      Точность распознавания
                      <select
                        aria-label="Точность распознавания"
                        value={settings.stt_quality}
                        disabled={settings.stt_model === "gigaam-v3"}
                        onChange={(event) =>
                          setSettings({
                            ...settings,
                            stt_quality: event.target
                              .value as Settings["stt_quality"],
                          })
                        }
                      >
                        <option value="accurate">
                          Точнее · немного медленнее
                        </option>
                        <option value="balanced">
                          Баланс точности и скорости
                        </option>
                        <option value="fast">
                          Быстрее · возможны неточности
                        </option>
                      </select>
                    </label>
                    <p className="help">
                      {settings.stt_model === "gigaam-v3"
                        ? "GigaAM распознаёт русскую речь локально на процессоре и расставляет знаки препинания. Режимы точности Whisper к нему не применяются. Сначала установите компонент GigaAM ONNX и скачайте веса в разделе «Модели». "
                        : "«Точнее» проверяет больше вариантов и может работать дольше. "}
                      После записи распознанный текст появится в поле сообщения:
                      его можно исправить перед отправкой.
                    </p>
                    <label>
                      Пауза до конца реплики, мс
                      <input
                        type="number"
                        min={500}
                        max={2500}
                        step={100}
                        value={settings.conversation_silence_ms}
                        onChange={(event) =>
                          setSettings({
                            ...settings,
                            conversation_silence_ms: Number(event.target.value),
                          })
                        }
                      />
                    </label>
                    <label>
                      Порог громкости резервного RMS-детектора
                      <input
                        type="number"
                        min={0.003}
                        max={0.1}
                        step={0.003}
                        value={settings.conversation_threshold}
                        onChange={(event) =>
                          setSettings({
                            ...settings,
                            conversation_threshold: Number(event.target.value),
                          })
                        }
                      />
                    </label>
                    <p className="help">
                      В режиме разговора отправка и озвучка автоматические. Если
                      фразы обрываются, увеличьте паузу. При срабатывании на
                      фоновый шум увеличьте порог. Перебить ответ пока можно
                      кнопкой или включённым выше экспериментальным обращением по имени.
                    </p>
                  </div>
                  <div className="card"><SettingsSwitch label="Диагностика голосовых команд" description="Показывает действующий режим, результат активации, движок и время обработки. Принятая распознанная фраза может появиться на экране; аудио и полный транскрипт в диагностические логи не сохраняются." checked={settings.voice_diagnostics} onChange={(value) => setSettings({ ...settings, voice_diagnostics: value })} /></div>
                  <Pronunciations onError={fail} heard={lastHeard} />
                  <div className="card voice-resources">
                    <h2>Память моделей речи</h2>
                    <label>
                      Автовыгрузка Whisper, GigaAM, Silero и Piper
                      <select
                        aria-label="Автовыгрузка Whisper, Silero и Piper"
                        value={settings.voice_idle_timeout}
                        onChange={(event) =>
                          setSettings({
                            ...settings,
                            voice_idle_timeout: event.target
                              .value as Settings["voice_idle_timeout"],
                          })
                        }
                      >
                        <option value="profile">
                          По профилю производительности
                        </option>
                        <option value="1m">Через 1 минуту простоя</option>
                        <option value="5m">Через 5 минут простоя</option>
                        <option value="15m">Через 15 минут простоя</option>
                        <option value="never">Оставлять загруженными</option>
                      </select>
                    </label>
                    <p className="help">
                      {settings.voice_idle_timeout === "profile"
                        ? `По выбранному профилю: ${{ eco: "1 минута", balanced: "5 минут", quality: "15 минут" }[settings.profile]} простоя.`
                        : settings.voice_idle_timeout === "never"
                          ? "Whisper, Silero и Piper остаются загруженными в простое."
                          : "Срок считается отдельно для распознавания, Silero и Piper."}{" "}
                      После выгрузки первое обращение займёт больше времени.
                      Нажмите «Сохранить», чтобы применить выбор.
                    </p>
                    <button
                      className="outline"
                      disabled={
                        busy ||
                        recording ||
                        speaking ||
                        conversation.active ||
                        voiceSaving
                      }
                      onClick={() =>
                        run(async () => {
                          const result = await request<{ unloaded: string[] }>(
                            "/voice/unload",
                            "POST",
                          );
                          setNotice(
                            result.unloaded.length
                              ? "Модели речи выгружены: " +
                                  result.unloaded.join(", ")
                              : "Модели речи уже выгружены",
                          );
                        })
                      }
                    >
                      Освободить память речи
                    </button>
                    <details className="settings-help">
                      <summary>Как освобождается память</summary>
                      <p className="help">
                        Модели загрузятся с диска при следующем обращении. Веса,
                        выбранные голоса и история сохраняются. Временные
                        процессы Qwen и OpenVoice управляются сессией озвучки и
                        завершаются отдельно.
                      </p>
                    </details>
                  </div>
                </div>
                <div
                  id="settings-panel-search"
                  role="tabpanel"
                  aria-labelledby="settings-tab-search"
                  hidden={settingsSection !== "search"}
                  className="settings-panel"
                >
                  <SearchSettings
                    settings={settings}
                    onChange={setSettings}
                    secret={searchKey}
                    onSecret={(value) => {
                      setSearchKey(value);
                      setSearchKeyTouched(true);
                    }}
                  />
                  {settingsSection === "search" && <>
                    <NewsDigest />
                    <InitiativePanel idle={!busy && !recording && !speaking && !conversation.active} proposed={initiativeDraft} />
                  </>}
                </div>
                <div
                  id="settings-panel-avatar"
                  role="tabpanel"
                  aria-labelledby="settings-tab-avatar"
                  hidden={settingsSection !== "avatar"}
                  className="settings-panel"
                >
                  <div className="card">
                    <h2>Персонаж на рабочем столе</h2>
                    <p>
                      Фея WileyAI включена в приложение. Можно также выбрать
                      свою VRM 0.x / 1.0 со встроенными текстурами, до 64 МБ.
                    </p>
                    <div className="file-path">
                      {settings.avatar_path === "builtin:fairy"
                        ? "Фея WileyAI — встроенная модель"
                        : settings.avatar_path || "Аватар пока не выбран"}
                    </div>
                    <div className="button-row">
                      <button
                        className="outline"
                        disabled={settings.avatar_path === "builtin:fairy"}
                        onClick={() =>
                          run(() =>
                            save({ ...settings, avatar_path: "builtin:fairy" }),
                          )
                        }
                      >
                        Фея WileyAI
                      </button>
                      <button
                        className="outline"
                        onClick={() => run(chooseAvatar)}
                      >
                        Загрузить VRM
                      </button>
                      <button
                        className="outline"
                        onClick={() => window.wiley.showWindow("avatar")}
                      >
                        Показать
                      </button>
                      <button
                        className="outline"
                        disabled={!settings.avatar_path}
                        onClick={() =>
                          run(() => window.wiley.showWindow("avatar-test"))
                        }
                      >
                        Тест эмоций и поз
                      </button>
                      <button
                        className="outline"
                        disabled={!settings.avatar_path}
                        onClick={() =>
                          run(async () => {
                            await window.wiley.showWindow("avatar");
                            await window.wiley.minimalAvatar(true);
                          })
                        }
                      >
                        Только фея
                      </button>
                    </div>
                    <p className="help">
                      Колесо над аватаром — приблизить или отдалить,
                      перетаскивание — слегка повернуть. Кнопка «Сбросить вид»
                      возвращает полный рост. Масштаб запоминается отдельно для
                      панели и отдельного окна. Окно феи можно растянуть за
                      нижний правый угол или увеличить кнопками в его верхней
                      полосе. Размер запоминается. «Только фея» скрывает окна
                      чата и настроек, панели и лишний текст; остаются модель и
                      подпись действия. Вернуть панели: правый щелчок по фее,
                      Ctrl + Alt + H или пункт «Только фея» в трее.
                    </p>
                    <label className="checkbox">
                      <input
                        type="checkbox"
                        checked={settings.avatar_motion}
                        onChange={(e) =>
                          setSettings({
                            ...settings,
                            avatar_motion: e.target.checked,
                          })
                        }
                      />
                      Дыхание, движения в покое и жесты
                    </label>
                    <label className="checkbox">
                      <input
                        type="checkbox"
                        checked={settings.avatar_gaze}
                        onChange={(e) =>
                          setSettings({
                            ...settings,
                            avatar_gaze: e.target.checked,
                          })
                        }
                      />
                      Следить взглядом за указателем на экране
                    </label>
                    <label className="checkbox">
                      <input
                        type="checkbox"
                        checked={settings.avatar_music !== false}
                        onChange={(e) =>
                          setSettings({
                            ...settings,
                            avatar_music: e.target.checked,
                          })
                        }
                      />
                      Танцевать под звук плееров и браузера
                    </label>
                    <p className="help">
                      AIMP, Яндекс Музыка и браузеры, включая YouTube.
                      Измеряется только уровень звука Windows, без микрофона и
                      записи. В браузере речь и музыка не различаются. При
                      тишине, разговоре с ассистентом и в скрытом окне танец
                      останавливается. Проверить движения без музыки: «Тест
                      эмоций и поз» → «Танец».
                    </p>
                    <label className="checkbox">
                      <input
                        type="checkbox"
                        checked={settings.avatar_expressions}
                        onChange={(e) =>
                          setSettings({
                            ...settings,
                            avatar_expressions: e.target.checked,
                          })
                        }
                      />
                      Выражения по тексту разговора
                    </label>
                    <label>
                      Выразительность:{" "}
                      {Math.round(
                        (settings.avatar_expression_strength ?? 0.65) * 100,
                      )}
                      %
                      <input
                        aria-label="Выразительность аватара"
                        type="range"
                        min="0"
                        max="100"
                        step="5"
                        value={Math.round(
                          (settings.avatar_expression_strength ?? 0.65) * 100,
                        )}
                        onChange={(e) =>
                          setSettings({
                            ...settings,
                            avatar_expression_strength:
                              Number(e.target.value) / 100,
                          })
                        }
                      />
                    </label>
                    <p className="help">
                      Нажмите «Тест эмоций и поз» здесь: отдельная панель
                      откроется рядом с феей и не перекроет её. Можно удерживать
                      радость, грусть, злость, удивление и спокойствие,
                      повторять жесты и проверять движение рта без озвучки.
                    </p>
                    <details>
                      <summary>Примеры реакций на текст</summary>
                      <p className="help">
                        Реакции появляются по текущей реплике и во время ответа,
                        по словам о настроении, благодарности, сомнении и
                        удивлении. Примеры ниже — не обязательные команды.
                        Частые новые сообщения усиливают движения, затем
                        активность плавно стихает. Просмотр старой переписки на
                        неё не влияет.
                      </p>
                      {avatarPresets.map((preset) => (
                        <p className="help" key={preset.gesture}>
                          <strong>{preset.label}:</strong> «{preset.example}»
                        </p>
                      ))}
                    </details>
                    <label>
                      Частота кадров аватара
                      <select
                        aria-label="Частота кадров аватара"
                        value={settings.avatar_fps}
                        onChange={(e) =>
                          setSettings({
                            ...settings,
                            avatar_fps: Number(e.target.value) as 15 | 30 | 60,
                          })
                        }
                      >
                        <option value={15}>15 FPS · экономия</option>
                        <option value={30}>30 FPS · баланс</option>
                        <option value={60}>60 FPS · плавно</option>
                      </select>
                    </label>
                    <p className="help">
                      Эмоции — сдержанная реакция на слова текущей реплики.
                      Камера и анализ лица не используются. Для плавных движений
                      выберите 60 FPS и нажмите «Сохранить». Уменьшение движения
                      в оформлении и Windows влияет только на интерфейс.
                      Движения феи, взгляд и танец управляются переключателями
                      выше. В скрытом окне 3D приостанавливается; после сна
                      разговор запускается вручную. Кнопка FPS рядом с аватаром
                      показывает фактическую частоту, выбранный предел и время
                      рендера.
                    </p>
                    <p className="help">
                      Ctrl + Shift + Space — открыть чат.
                      <br />
                      Ctrl + Alt + Esc — остановить ответ и озвучку, вернуть
                      клики аватару.
                    </p>
                  </div>
                </div>
                <div
                  id="settings-panel-data"
                  role="tabpanel"
                  aria-labelledby="settings-tab-data"
                  hidden={settingsSection !== "data"}
                  className="settings-panel"
                >
                  <BackupPanel
                    disabled={
                      busy ||
                      conversation.active ||
                      recording ||
                      uploading ||
                      speaking
                    }
                    onError={fail}
                    onNotice={setNotice}
                  />
                  <label className="live-bar-toggle">
                    <input type="checkbox" checked={liveEnabled} onChange={event => {
                      const enabled = event.currentTarget.checked;
                      localStorage.setItem("wiley-live-bar", enabled ? "on" : "off");
                      setLiveEnabled(enabled);
                    }} /> Строка состояния LiveBar
                  </label>
                  <UpdatesPanel />
                  <BackgroundSettings
                    settings={settings}
                    onChange={setSettings}
                    onError={fail}
                  />
                  <div className="card setup-launcher">
                    <h2>Первоначальная настройка</h2>
                    <p className="help">
                      Подключение мозга, установка компонентов, голос и проверка
                      устройств — по шагам. Можно вернуться к месту остановки.
                    </p>
                    <button
                      className="outline"
                      disabled={
                        busy ||
                        conversation.active ||
                        recording ||
                        uploading ||
                        speaking
                      }
                      onClick={() => void run(() => openSetup())}
                    >
                      Открыть мастер настройки
                    </button>
                  </div>
                </div>
              </div>
            </div>
          </section>
        )}
      </main>
      {historySearch && activeChatId && (
        <HistorySearch
          chat={activeChatId}
          project={
            projects.find((item) => item.id === currentChat?.project_id)?.name
          }
          initialScope={historySearch.scope}
          onClose={() => setHistorySearch(null)}
          onWebSearch={(query) => {
            setHistorySearch(null);
            if (!settings.search_enabled) {
              setSettingsSection("search");
              setTab("settings");
              setNotice(
                "Подключите поисковый сервис и разрешите веб-поиск в настройках.",
              );
            } else {
              setTab("chat");
              void send(query, { webSearch: true });
            }
          }}
          onSelect={(hit, terms) =>
            void run(() => openHistoryResult(hit, terms))
          }
          disabled={
            busy || conversation.active || chatLoading || recording || uploading
          }
        />
      )}
    </div>
  );
}
