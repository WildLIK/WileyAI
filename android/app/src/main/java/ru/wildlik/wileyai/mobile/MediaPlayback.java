package ru.wildlik.wileyai.mobile;

import java.util.ArrayList;
import java.util.List;

/** Fuses two kinds of evidence without using anonymous playback to select a player. */
final class MediaPlayback {
    enum Signal { ACTIVE, QUIET, UNCERTAIN }
    enum State { KNOWN_SOURCE, UNKNOWN_SOURCE, PAUSED, NOT_DETECTED, INSUFFICIENT }
    enum Change { EXTERNAL_STARTED, EXTERNAL_STOPPED, SOURCE_IDENTIFIED, SOURCE_UNKNOWN, UNCERTAIN, DATA_STALE }

    record Summary(State state, List<Integer> sources, boolean stale) {
        boolean playing() { return state == State.KNOWN_SOURCE || state == State.UNKNOWN_SOURCE; }
    }
    static final Summary EMPTY = new Summary(State.INSUFFICIENT, List.of(), false);

    static final class Transitions {
        private Summary shown = EMPTY;
        private Summary certain = EMPTY;
        Summary shown() { return shown; }
        void seed(Summary initial) {
            shown = initial;
            certain = initial.state == State.INSUFFICIENT ? EMPTY : initial;
        }
        List<Change> update(Summary next) {
            if (shown.equals(next)) return List.of();
            Summary previous = shown;
            shown = next;
            if (next.state == State.INSUFFICIENT) return changes(previous, next);
            List<Change> events = changes(certain, next);
            certain = next;
            return events;
        }
    }

    static Signal signal(Boolean musicActive, boolean configurationsAvailable, int configurations,
                         int independentMedia, boolean ownSpeech, boolean call) {
        if (independentMedia > 0) return Signal.ACTIVE;
        if (ownSpeech || call) return Signal.UNCERTAIN;
        if (Boolean.TRUE.equals(musicActive)) {
            // A present but non-media usage could explain a shared audio stream.
            return configurationsAvailable && configurations > 0 ? Signal.UNCERTAIN : Signal.ACTIVE;
        }
        return musicActive != null || configurationsAvailable ? Signal.QUIET : Signal.UNCERTAIN;
    }

    static Summary merge(List<MediaSelection.Session> sessions, Signal signal, boolean stale) {
        List<Integer> playing = new ArrayList<>(), paused = new ArrayList<>();
        boolean loading = false;
        for (var session : sessions) {
            if (session.state() == MediaSelection.State.PLAYING) playing.add(session.id());
            if (session.state() == MediaSelection.State.PAUSED) paused.add(session.id());
            loading |= session.state() == MediaSelection.State.LOADING;
        }
        if (!playing.isEmpty()) return new Summary(State.KNOWN_SOURCE, List.copyOf(playing), false);
        if (stale) return new Summary(State.INSUFFICIENT, List.of(), true);
        if (signal == Signal.ACTIVE) return new Summary(State.UNKNOWN_SOURCE, List.of(), false);
        if (signal == Signal.UNCERTAIN || loading) return new Summary(State.INSUFFICIENT, List.of(), false);
        if (!paused.isEmpty()) return new Summary(State.PAUSED, List.copyOf(paused), false);
        return new Summary(State.NOT_DETECTED, List.of(), false);
    }

    static List<Change> changes(Summary before, Summary after) {
        if (before.equals(after)) return List.of();
        List<Change> result = new ArrayList<>();
        if (before.playing() != after.playing()) {
            if (after.playing()) result.add(Change.EXTERNAL_STARTED);
            else if (after.state != State.INSUFFICIENT) result.add(Change.EXTERNAL_STOPPED);
        }
        if (after.state == State.KNOWN_SOURCE && (before.state != State.KNOWN_SOURCE || !before.sources.equals(after.sources)))
            result.add(Change.SOURCE_IDENTIFIED);
        if (after.state == State.UNKNOWN_SOURCE && before.state != State.UNKNOWN_SOURCE)
            result.add(Change.SOURCE_UNKNOWN);
        if (after.state == State.INSUFFICIENT && before.state != State.INSUFFICIENT)
            result.add(Change.UNCERTAIN);
        if (after.stale && !before.stale) result.add(Change.DATA_STALE);
        return List.copyOf(result);
    }

    private MediaPlayback() {}
}
