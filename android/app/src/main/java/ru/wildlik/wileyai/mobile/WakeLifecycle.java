package ru.wildlik.wileyai.mobile;

import java.util.IdentityHashMap;

/** Main-thread state of the passive wake service. The user preference is stored separately. */
final class WakeLifecycle {
    static final class InputHealth {
        private long releasedAt;

        void reset() { releasedAt = 0; }

        boolean stalled(long now, long readyAt, boolean wasBusy) {
            if (readyAt == 0) return false;
            if (!wasBusy) return now - readyAt >= 5000;
            if (releasedAt == 0) releasedAt = now;
            return now - releasedAt >= 5000;
        }
    }

    enum State {
        OFF, NEED_ROLE, WAITING_BIND, NEED_MIC, NEED_MODEL, STARTING, LISTENING,
        MIC_BUSY, SESSION, RECOVERING, START_ERROR, ENGINE_ERROR
    }

    private static final long[] RETRY_DELAYS_MS = {1000, 3000};
    private Runnable statusObserver = () -> {};
    void observeStatus(Runnable observer) { statusObserver = observer; }

    private volatile long generation;
    private long pendingStart;
    private volatile boolean foreground;
    private boolean waitingToRetry;
    private int failures;
    private volatile State state = State.STARTING;
    private final IdentityHashMap<Object, Long> externalAudio = new IdentityHashMap<>();
    private long audioLeaseSequence;

    long holdExternalAudio(Object owner) {
        long lease = ++audioLeaseSequence;
        externalAudio.put(owner, lease);
        return lease;
    }
    boolean holdsExternalAudio(Object owner, long lease) {
        return externalAudio.getOrDefault(owner, 0L) == lease;
    }
    boolean releaseExternalAudio(Object owner) { return externalAudio.remove(owner) != null; }
    boolean externalAudioHeld() { return !externalAudio.isEmpty(); }

    static State blocker(boolean desired, boolean selected, boolean bound, boolean microphone) {
        if (!desired) return State.OFF;
        if (!selected) return State.NEED_ROLE;
        if (!bound) return State.WAITING_BIND;
        if (!microphone) return State.NEED_MIC;
        return null;
    }

    void reset() {
        generation++;
        pendingStart = 0;
        waitingToRetry = false;
        failures = 0;
        state = State.STARTING;
        statusObserver.run();
    }

    long generation() { return generation; }
    boolean current(long value) { return generation == value; }
    boolean pending(long id) { return id != 0 && pendingStart == id; }
    boolean retryReady(long id) {
        if (!current(id) || !waitingToRetry) return false;
        waitingToRetry = false;
        return true;
    }
    void cancelPending() {
        generation++;
        pendingStart = 0;
        waitingToRetry = false;
    }
    boolean inForeground() { return foreground; }
    State state() { return state; }
    void state(State next) { if (state != next) { state = next; statusObserver.run(); } }

    long claimStart() {
        if (foreground || pendingStart != 0 || waitingToRetry || failures > RETRY_DELAYS_MS.length) return 0;
        return pendingStart = ++generation;
    }

    void foreground() { foreground = true; pendingStart = 0; }
    void stopped() { foreground = false; statusObserver.run(); }
    void stable() { failures = 0; waitingToRetry = false; }

    long fail(State reason) {
        cancelPending();
        state(reason);
        if (failures > RETRY_DELAYS_MS.length) return 0;
        int attempt = failures++;
        waitingToRetry = attempt < RETRY_DELAYS_MS.length;
        return waitingToRetry ? RETRY_DELAYS_MS[attempt] : 0;
    }

    State display(boolean recentFrames) {
        if (state == State.LISTENING && (!foreground || !recentFrames)) return State.RECOVERING;
        if (foreground && recentFrames && (state == State.STARTING || state == State.RECOVERING))
            return State.LISTENING;
        return state;
    }
}
