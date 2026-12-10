package ru.wildlik.wileyai.mobile;

import java.util.List;
import java.util.Set;

final class MediaPlaybackProbe {
    private static final List<MediaSelection.Session> EMPTY = List.of();
    private static final MediaSelection.Session PLAYING = session(1, MediaSelection.State.PLAYING);
    private static final MediaSelection.Session PAUSED = session(2, MediaSelection.State.PAUSED);

    private static MediaSelection.Session session(int id, MediaSelection.State state) {
        return new MediaSelection.Session(id, "app", "Player", "", "", state, Set.of(), 0, 0, 1, 1);
    }

    private static void require(boolean condition) {
        if (!condition) throw new AssertionError("Unexpected playback decision");
    }

    public static void main(String[] args) {
        var external = MediaPlayback.signal(true, true, 1, 1, false, false);
        var quiet = MediaPlayback.signal(false, true, 0, 0, false, false);
        var own = MediaPlayback.signal(true, true, 1, 0, true, false);
        require(external == MediaPlayback.Signal.ACTIVE);
        require(quiet == MediaPlayback.Signal.QUIET);
        require(own == MediaPlayback.Signal.UNCERTAIN);
        require(MediaPlayback.signal(true, true, 2, 1, true, false) == MediaPlayback.Signal.ACTIVE);
        require(MediaPlayback.signal(true, true, 1, 0, false, true) == MediaPlayback.Signal.UNCERTAIN);
        require(MediaPlayback.signal(true, true, 1, 0, false, false) == MediaPlayback.Signal.UNCERTAIN);
        require(MediaPlayback.signal(true, true, 0, 0, false, false) == MediaPlayback.Signal.ACTIVE);
        require(MediaPlayback.signal(null, false, 0, 0, false, false) == MediaPlayback.Signal.UNCERTAIN);

        var none = MediaPlayback.merge(EMPTY, quiet, false);
        var unknown = MediaPlayback.merge(List.of(PAUSED), external, false);
        var paused = MediaPlayback.merge(List.of(PAUSED), quiet, false);
        var known = MediaPlayback.merge(List.of(PLAYING, PAUSED), external, false);
        var stale = MediaPlayback.merge(EMPTY, external, true);
        require(none.state() == MediaPlayback.State.NOT_DETECTED);
        require(unknown.state() == MediaPlayback.State.UNKNOWN_SOURCE && unknown.sources().isEmpty());
        require(paused.state() == MediaPlayback.State.PAUSED);
        require(known.state() == MediaPlayback.State.KNOWN_SOURCE && known.sources().equals(List.of(1)));
        require(MediaPlayback.merge(List.of(PLAYING, session(3, MediaSelection.State.PLAYING)), quiet, false)
                .sources().equals(List.of(1, 3)));
        require(MediaPlayback.merge(EMPTY, own, false).state() == MediaPlayback.State.INSUFFICIENT);
        require(stale.state() == MediaPlayback.State.INSUFFICIENT);
        require(MediaPlayback.changes(none, unknown).contains(MediaPlayback.Change.EXTERNAL_STARTED));
        require(MediaPlayback.changes(unknown, known).equals(List.of(MediaPlayback.Change.SOURCE_IDENTIFIED)));
        require(MediaPlayback.changes(known, unknown).equals(List.of(MediaPlayback.Change.SOURCE_UNKNOWN)));
        require(MediaPlayback.changes(unknown, unknown).isEmpty());
        require(MediaPlayback.changes(unknown, paused).contains(MediaPlayback.Change.EXTERNAL_STOPPED));
        require(!MediaPlayback.changes(unknown, stale).contains(MediaPlayback.Change.EXTERNAL_STOPPED));
        require(MediaPlayback.changes(unknown, stale).contains(MediaPlayback.Change.DATA_STALE));
        var transitions = new MediaPlayback.Transitions();
        transitions.update(known);
        transitions.update(stale);
        require(transitions.update(known).isEmpty());
        transitions.update(stale);
        require(transitions.update(none).equals(List.of(MediaPlayback.Change.EXTERNAL_STOPPED)));
        var resubscribed = new MediaPlayback.Transitions();
        resubscribed.seed(known);
        require(resubscribed.shown().equals(known));
        require(resubscribed.update(known).isEmpty());
        require(resubscribed.update(none).equals(List.of(MediaPlayback.Change.EXTERNAL_STOPPED)));
    }
}
