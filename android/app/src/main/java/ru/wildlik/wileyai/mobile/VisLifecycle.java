package ru.wildlik.wileyai.mobile;

/** Framework callbacks own this state on the main thread. Diagnostic readers can sample it. */
final class VisLifecycle {
    private enum Phase { CREATED, BOUND, READY, SHUTDOWN, DESTROYED }
    private volatile Phase phase = Phase.CREATED;

    void bound() {
        if (phase == Phase.CREATED || phase == Phase.SHUTDOWN) phase = Phase.BOUND;
    }
    void unbound() { if (phase != Phase.DESTROYED) phase = Phase.CREATED; }
    boolean binderProvided() {
        Phase snapshot = phase;
        return snapshot == Phase.BOUND || snapshot == Phase.READY || snapshot == Phase.SHUTDOWN;
    }
    boolean acceptsReady(boolean selected) {
        Phase snapshot = phase;
        return selected && (snapshot == Phase.BOUND || snapshot == Phase.READY);
    }
    boolean ready() {
        if (phase != Phase.BOUND) return false;
        phase = Phase.READY;
        return true;
    }
    boolean initialized() { return phase == Phase.READY; }
    void shutDown() { if (binderProvided()) phase = Phase.SHUTDOWN; }
    void destroy() { phase = Phase.DESTROYED; }
}
