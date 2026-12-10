package ru.wildlik.wileyai.mobile;

import android.content.Context;
import android.content.SharedPreferences;
import android.media.MediaMetadata;
import android.media.VolumeProvider;
import android.media.session.MediaController;
import android.media.session.MediaSession;
import android.media.session.MediaSessionManager;
import android.media.session.PlaybackState;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.util.Log;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.function.Consumer;

/** Main-thread, process-local view of the sessions reported by Android. Stores no audio or notifications. */
final class MediaSessions {
    enum Access { REQUIRED, UNAVAILABLE, AVAILABLE }
    enum Kind { APPEARED, DISAPPEARED, STARTED, PAUSED, ENDED, TRACK, METADATA, SOURCE, ACCESS,
        PLAYBACK_STATE, EXTERNAL_STARTED, EXTERNAL_STOPPED, SOURCE_IDENTIFIED, SOURCE_UNKNOWN, PLAYBACK_UNCERTAIN, DATA_STALE }
    record Event(Kind kind, int sessionId) {}
    record PlaybackSnapshot(List<MediaSelection.Session> sessions, MediaPlayback.Summary playback) {}
    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static final Map<MediaSession.Token, Entry> entries = new LinkedHashMap<>();
    private static final Set<Consumer<Event>> observers = new LinkedHashSet<>();
    private static final Set<Consumer<Event>> playbackObservers = new LinkedHashSet<>();
    private static MediaPlaybackMonitor playbackMonitor;
    private static MediaPlayback.Transitions transitions = new MediaPlayback.Transitions();
    private static Access access = Access.REQUIRED;
    private static Context appContext;
    private static MediaSessionManager manager;
    private static MediaSessionManager.OnActiveSessionsChangedListener listener;
    private static int nextId, current, manual, reported;

    static SharedPreferences prefs(Context context) {
        return context.getSharedPreferences("wiley-mobile", Context.MODE_PRIVATE);
    }

    static boolean enabled(Context context) { return prefs(context).getBoolean("universal_media", false); }
    static String preferred(Context context) { return prefs(context).getString("universal_media_preferred", ""); }
    static boolean available() { return access == Access.AVAILABLE; }
    static void observe(Consumer<Event> observer) { observers.add(observer); }
    static void unobserve(Consumer<Event> observer) { observers.remove(observer); }
    static void observePlayback(Context context, Consumer<Event> observer) {
        playbackObservers.add(observer);
        if (playbackMonitor == null) {
            ensure(context);
            playbackMonitor = new MediaPlaybackMonitor(context, MediaSessions::publishPlayback);
            playbackMonitor.start();
            transitions.seed(MediaPlayback.merge(snapshot(), playbackMonitor.signal(), playbackMonitor.stale()));
            logPlaybackState(transitions.shown(), true);
            broadcastPlayback(Kind.PLAYBACK_STATE);
        }
    }
    static void unobservePlayback(Consumer<Event> observer) {
        playbackObservers.remove(observer);
        if (playbackObservers.isEmpty() && playbackMonitor != null) {
            playbackMonitor.close();
            playbackMonitor = null;
            transitions = new MediaPlayback.Transitions();
        }
    }
    static PlaybackSnapshot playbackSnapshot() { return new PlaybackSnapshot(snapshot(), transitions.shown()); }
    static MediaPlayback.Summary playbackNow(Context context) {
        return MediaPlayback.merge(snapshot(), MediaPlaybackMonitor.read(context).signal(), false);
    }
    static List<MediaSelection.Session> snapshot() {
        List<MediaSelection.Session> result = new ArrayList<>();
        if (available()) for (Entry entry : entries.values()) result.add(entry.session);
        return List.copyOf(result);
    }
    static Entry entry(int id) {
        if (available()) for (Entry entry : entries.values()) if (entry.id == id) return entry;
        return null;
    }
    static String manualTarget() { return manual == 0 ? "" : "#" + manual; }

    static List<MediaSelection.Session> choose(Context context, String verb, String explicit) {
        return MediaSelection.choose(snapshot(), verb, explicit, current, preferred(context));
    }

    static void prefer(Context context, int id) {
        Entry picked = entry(id);
        if (id != 0 && picked == null) return;
        manual = id;
        prefs(context).edit().putString("universal_media_preferred", picked == null ? "" : picked.session.pkg()).apply();
        current = id;
        reportSource();
    }

    static void selected(int id) {
        if (current == id) return;
        current = id;
        reportSource();
    }

    static Access ensure(Context context) {
        appContext = context.getApplicationContext();
        if (!PlayerControl.permitted(context)) {
            stop(Access.REQUIRED);
        } else if (listener == null) {
            Context app = context.getApplicationContext();
            long start = SystemClock.elapsedRealtime();
            try {
                manager = app.getSystemService(MediaSessionManager.class);
                MediaSessionManager.OnActiveSessionsChangedListener next =
                        new MediaSessionManager.OnActiveSessionsChangedListener() {
                            @Override public void onActiveSessionsChanged(List<MediaController> controllers) {
                                if (listener != this) return;
                                if (!PlayerControl.permitted(app)) { stop(Access.REQUIRED); return; }
                                update(app, controllers == null ? List.of() : controllers);
                            }
                        };
                listener = next;
                manager.addOnActiveSessionsChangedListener(next, PlayerControl.listener(app), MAIN);
                update(app, manager.getActiveSessions(PlayerControl.listener(app)));
                Log.i("WileyMedia", "discovery_ms=" + (SystemClock.elapsedRealtime() - start) + " sessions=" + entries.size());
            } catch (RuntimeException unavailable) {
                stop(PlayerControl.permitted(app) ? Access.UNAVAILABLE : Access.REQUIRED);
            }
        }
        return access;
    }

    static void disconnected() { stop(Access.UNAVAILABLE); }

    private static void stop(Access status) {
        var prior = listener;
        listener = null;
        if (prior != null && manager != null) {
            try { manager.removeOnActiveSessionsChangedListener(prior); } catch (RuntimeException ignored) {}
        }
        manager = null;
        List<Entry> removed = new ArrayList<>(entries.values());
        entries.clear();
        current = 0;
        manual = 0;
        setAccess(status);
        for (Entry entry : removed) {
            entry.close();
            emit(Kind.DISAPPEARED, entry.id);
        }
    }

    private static void setAccess(Access status) {
        if (access != status) {
            access = status;
            emit(Kind.ACCESS, 0);
        }
    }

    private static void update(Context app, List<MediaController> controllers) {
        Set<MediaSession.Token> live = new LinkedHashSet<>();
        List<Entry> added = new ArrayList<>(), removed = new ArrayList<>();
        for (MediaController controller : controllers) {
            MediaSession.Token token = controller.getSessionToken();
            live.add(token);
            if (entries.containsKey(token)) continue;
            try {
                Entry entry = new Entry(app, controller, ++nextId);
                controller.registerCallback(entry, MAIN);
                entries.put(token, entry);
                added.add(entry);
            } catch (RuntimeException unavailable) {
                Log.d("WileyMedia", "session_unavailable");
            }
        }
        for (var token : List.copyOf(entries.keySet())) {
            if (!live.contains(token)) removed.add(entries.remove(token));
        }
        setAccess(Access.AVAILABLE);
        for (Entry entry : removed) gone(entry);
        for (Entry entry : added) {
            emit(Kind.APPEARED, entry.id);
            if (entry.session.state() == MediaSelection.State.PLAYING) emit(Kind.STARTED, entry.id);
        }
    }

    private static void gone(Entry entry) {
        entry.close();
        if (manual == entry.id) manual = 0;
        if (current == entry.id) selected(0);
        emit(Kind.DISAPPEARED, entry.id);
    }

    private static void emit(Kind kind, int id) {
        Event event = new Event(kind, id);
        for (var observer : List.copyOf(observers)) observer.accept(event);
        if (kind != Kind.SOURCE) reportSource();
        if (playbackMonitor != null && (kind == Kind.APPEARED || kind == Kind.DISAPPEARED || kind == Kind.STARTED
                || kind == Kind.PAUSED || kind == Kind.ENDED || kind == Kind.METADATA || kind == Kind.ACCESS))
            playbackMonitor.schedule();
    }

    private static void publishPlayback() {
        if (playbackMonitor == null) return;
        MediaPlayback.Summary next = MediaPlayback.merge(snapshot(), playbackMonitor.signal(), playbackMonitor.stale());
        if (next.equals(transitions.shown())) return;
        List<MediaPlayback.Change> changes = transitions.update(next);
        logPlaybackState(next, false);
        broadcastPlayback(Kind.PLAYBACK_STATE);
        for (var change : changes) {
            Kind kind = switch (change) {
                case EXTERNAL_STARTED -> Kind.EXTERNAL_STARTED;
                case EXTERNAL_STOPPED -> Kind.EXTERNAL_STOPPED;
                case SOURCE_IDENTIFIED -> Kind.SOURCE_IDENTIFIED;
                case SOURCE_UNKNOWN -> Kind.SOURCE_UNKNOWN;
                case UNCERTAIN -> Kind.PLAYBACK_UNCERTAIN;
                case DATA_STALE -> Kind.DATA_STALE;
            };
            Log.i("WileyPlayback", "event=" + kind.name());
            broadcastPlayback(kind);
        }
    }

    private static void broadcastPlayback(Kind kind) {
        var sources = transitions.shown().sources();
        Event event = new Event(kind, sources.size() == 1 ? sources.get(0) : 0);
        for (var observer : List.copyOf(playbackObservers)) observer.accept(event);
    }

    private static void logPlaybackState(MediaPlayback.Summary summary, boolean initial) {
        Log.i("WileyPlayback", "state=" + summary.state().name() + " at=" + SystemClock.elapsedRealtime()
                + " initial=" + initial);
    }

    private static void reportSource() {
        if (appContext == null) return;
        List<MediaSelection.Session> choice = choose(appContext, "status", "");
        int resolved = choice.size() == 1 ? choice.get(0).id() : 0;
        if (reported == resolved) return;
        reported = resolved;
        emit(Kind.SOURCE, resolved);
    }

    static final class Entry extends MediaController.Callback {
        final int id;
        final MediaController controller;
        final String pkg, label;
        MediaSelection.Session session;
        private MediaMetadata metadata;
        private PlaybackState playback;
        private MediaController.PlaybackInfo audio;
        private long metadataRevision;

        Entry(Context app, MediaController controller, int id) {
            this.controller = controller;
            this.id = id;
            pkg = controller.getPackageName();
            label = PlayerTargets.visibleLabel(app, pkg);
            playback = controller.getPlaybackState();
            metadata = controller.getMetadata();
            audio = controller.getPlaybackInfo();
            session = read(playback, metadata, audio, metadataRevision);
        }

        MediaSelection.Session sample(PlaybackState state) {
            return read(state, controller.getMetadata(), controller.getPlaybackInfo(), SystemClock.elapsedRealtimeNanos());
        }

        private MediaSelection.Session read(PlaybackState state, MediaMetadata meta,
                                            MediaController.PlaybackInfo info, long revision) {
            long duration = meta == null ? 0 : meta.getLong(MediaMetadata.METADATA_KEY_DURATION);
            long position = state == null || state.getPosition() < 0 ? -1 : PlayerControl.position(state);
            long actions = state == null ? 0 : state.getActions();
            Set<String> commands = new LinkedHashSet<>();
            if ((actions & (PlaybackState.ACTION_PLAY | PlaybackState.ACTION_PLAY_PAUSE)) != 0) commands.add("play");
            if ((actions & (PlaybackState.ACTION_PAUSE | PlaybackState.ACTION_PLAY_PAUSE)) != 0) commands.add("pause");
            if ((actions & PlaybackState.ACTION_SKIP_TO_NEXT) != 0) commands.add("next");
            if ((actions & PlaybackState.ACTION_SKIP_TO_PREVIOUS) != 0) commands.add("previous");
            if ((actions & PlaybackState.ACTION_SEEK_TO) != 0 && position >= 0 && duration > 0) commands.add("seek");
            if (adjustable(info)) { commands.add("volume:down"); commands.add("volume:up"); }
            return new MediaSelection.Session(id, pkg, label,
                    field(meta, MediaMetadata.METADATA_KEY_TITLE), field(meta, MediaMetadata.METADATA_KEY_ARTIST),
                    state(state), Set.copyOf(commands), position, duration, SystemClock.elapsedRealtime(), revision,
                    field(meta, MediaMetadata.METADATA_KEY_MEDIA_ID), state == null ? -1 : state.getActiveQueueItemId());
        }

        private boolean live() { return entries.get(controller.getSessionToken()) == this; }

        @Override public void onPlaybackStateChanged(PlaybackState state) {
            if (!live()) return;
            playback = state;
            refresh(false);
        }
        @Override public void onMetadataChanged(MediaMetadata value) {
            if (!live()) return;
            boolean changed = !metadataKey(metadata).equals(metadataKey(value));
            metadata = value;
            if (changed) metadataRevision++;
            refresh(changed);
        }
        @Override public void onAudioInfoChanged(MediaController.PlaybackInfo info) {
            if (!live()) return;
            audio = info;
            refresh(false);
        }
        @Override public void onSessionDestroyed() {
            if (!live()) return;
            entries.remove(controller.getSessionToken());
            gone(this);
        }
        void close() {
            try { controller.unregisterCallback(this); } catch (RuntimeException ignored) {}
        }

        private void refresh(boolean metadataChanged) {
            MediaSelection.Session before = session;
            session = read(playback, metadata, audio, metadataRevision);
            if (before.state() != session.state()) {
                switch (session.state()) {
                    case PLAYING -> emit(Kind.STARTED, id);
                    case PAUSED -> emit(Kind.PAUSED, id);
                    case STOPPED -> emit(Kind.ENDED, id);
                    default -> emit(Kind.METADATA, id);
                }
            }
            if (MediaSelection.trackChanged(before, session)) emit(Kind.TRACK, id);
            if (metadataChanged || !before.commands().equals(session.commands())) emit(Kind.METADATA, id);
        }
    }

    static boolean adjustable(MediaController.PlaybackInfo info) {
        return info != null && info.getPlaybackType() == MediaController.PlaybackInfo.PLAYBACK_TYPE_REMOTE
                && info.getVolumeControl() != VolumeProvider.VOLUME_CONTROL_FIXED && info.getMaxVolume() > 0;
    }

    private static MediaSelection.State state(PlaybackState state) {
        if (state == null) return MediaSelection.State.UNKNOWN;
        return switch (state.getState()) {
            case PlaybackState.STATE_PLAYING -> MediaSelection.State.PLAYING;
            case PlaybackState.STATE_PAUSED -> MediaSelection.State.PAUSED;
            case PlaybackState.STATE_STOPPED -> MediaSelection.State.STOPPED;
            case PlaybackState.STATE_BUFFERING, PlaybackState.STATE_CONNECTING -> MediaSelection.State.LOADING;
            case PlaybackState.STATE_ERROR -> MediaSelection.State.ERROR;
            default -> MediaSelection.State.UNKNOWN;
        };
    }

    private static List<Object> metadataKey(MediaMetadata metadata) {
        return List.of(field(metadata, MediaMetadata.METADATA_KEY_MEDIA_ID),
                field(metadata, MediaMetadata.METADATA_KEY_TITLE), field(metadata, MediaMetadata.METADATA_KEY_ARTIST),
                metadata == null ? 0 : metadata.getLong(MediaMetadata.METADATA_KEY_DURATION));
    }

    private static String field(MediaMetadata metadata, String key) {
        return PlayerControl.safe(metadata == null ? null : metadata.getString(key));
    }
    private MediaSessions() {}
}
