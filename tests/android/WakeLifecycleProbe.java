package ru.wildlik.wileyai.mobile;

public final class WakeLifecycleProbe {
    private static void check(boolean value) {
        if (!value) throw new AssertionError("wake lifecycle invariant");
    }

    public static void main(String[] args) {
        WakeLifecycle lifecycle = new WakeLifecycle();
        lifecycle.reset();
        long launch = lifecycle.claimStart();
        check(launch != 0);
        switch (args[0]) {
            case "shutdown" -> {
                lifecycle.reset();
                check(!lifecycle.pending(launch));
                check(WakeLifecycle.blocker(true, true, false, true) == WakeLifecycle.State.WAITING_BIND);
            }
            case "rebind" -> {
                lifecycle.reset();
                check(lifecycle.claimStart() != launch);
            }
            case "launch-denied" -> {
                check(lifecycle.fail(WakeLifecycle.State.START_ERROR) > 0);
                check(!lifecycle.pending(launch));
                check(lifecycle.state() == WakeLifecycle.State.START_ERROR);
            }
            case "stop" -> {
                lifecycle.fail(WakeLifecycle.State.START_ERROR);
                long retry = lifecycle.generation();
                lifecycle.reset();
                check(!lifecycle.current(retry));
                check(WakeLifecycle.blocker(false, true, true, true) == WakeLifecycle.State.OFF);
            }
            case "role-lost" ->
                check(WakeLifecycle.blocker(true, false, true, true) == WakeLifecycle.State.NEED_ROLE);
            case "permission-lost" ->
                check(WakeLifecycle.blocker(true, true, true, false) == WakeLifecycle.State.NEED_MIC);
            case "stale" -> {
                long previous = lifecycle.generation();
                lifecycle.reset();
                check(!lifecycle.current(previous));
                check(lifecycle.current(lifecycle.generation()));
            }
            case "duplicate" -> {
                check(lifecycle.claimStart() == 0);
                lifecycle.foreground();
                check(!lifecycle.pending(launch));
                check(lifecycle.claimStart() == 0);
            }
            case "retry-budget" -> {
                check(lifecycle.fail(WakeLifecycle.State.ENGINE_ERROR) > 0);
                check(lifecycle.claimStart() == 0);
                check(lifecycle.retryReady(lifecycle.generation()));
                check(lifecycle.claimStart() != 0);
                check(lifecycle.fail(WakeLifecycle.State.ENGINE_ERROR) > 0);
                check(lifecycle.retryReady(lifecycle.generation()));
                check(lifecycle.claimStart() != 0);
                check(lifecycle.fail(WakeLifecycle.State.ENGINE_ERROR) == 0);
                check(lifecycle.claimStart() == 0);
                lifecycle.reset();
                check(lifecycle.claimStart() != 0);
            }
            case "status" -> {
                lifecycle.foreground();
                lifecycle.state(WakeLifecycle.State.STARTING);
                check(lifecycle.display(false) == WakeLifecycle.State.STARTING);
                check(lifecycle.display(true) == WakeLifecycle.State.LISTENING);
                lifecycle.state(WakeLifecycle.State.LISTENING);
                check(lifecycle.display(false) == WakeLifecycle.State.RECOVERING);
                lifecycle.stopped();
                check(lifecycle.display(true) == WakeLifecycle.State.RECOVERING);
                lifecycle.state(WakeLifecycle.State.MIC_BUSY);
                check(lifecycle.display(true) == WakeLifecycle.State.MIC_BUSY);
            }
            case "vis-callbacks" -> {
                VisLifecycle vis = new VisLifecycle();
                check(!vis.acceptsReady(true));
                vis.bound();
                check(!vis.acceptsReady(false));
                check(vis.acceptsReady(true));
                check(vis.ready());
                check(!vis.ready()); // Duplicate ready does not create another owner.
                vis.shutDown();
                check(vis.binderProvided() && !vis.initialized());
                check(!vis.acceptsReady(true));
                vis.unbound();
                check(!vis.binderProvided());
                vis.bound();
                check(vis.acceptsReady(true) && vis.ready());
                vis.destroy();
                vis.bound();
                check(!vis.acceptsReady(true) && !vis.initialized() && !vis.binderProvided());
            }
            case "silent-input" -> {
                try (VoiceTelemetry.Capture capture = VoiceTelemetry.reserveCapture(VoiceTelemetry.WAKE, 100)) {
                    capture.started();
                    check(!VoiceTelemetry.wakeFramesRecent(100));
                    capture.wakeFrames(100);
                    check(VoiceTelemetry.wakeFramesRecent(101));
                    check(!VoiceTelemetry.wakeFramesRecent(3000));
                }
                check(!VoiceTelemetry.wakeFramesRecent(101));
            }
            case "resume-without-pcm" -> {
                var input = new WakeLifecycle.InputHealth();
                check(!input.stalled(20000, 0, true));
                check(!input.stalled(20000, 1000, true));
                check(!input.stalled(24999, 1000, true));
                check(input.stalled(25000, 1000, true));
                input.reset(); // Fresh PCM or another system interruption resets the recovery window.
                check(!input.stalled(26000, 1000, true));
                check(!input.stalled(5999, 1000, false));
                check(input.stalled(6000, 1000, false));
            }
            case "external-owner" -> {
                Object oldOwner = new Object(), newOwner = new Object();
                long oldLease = lifecycle.holdExternalAudio(oldOwner);
                long newLease = lifecycle.holdExternalAudio(newOwner);
                lifecycle.reset();
                lifecycle.releaseExternalAudio(oldOwner);
                check(!lifecycle.holdsExternalAudio(oldOwner, oldLease));
                check(lifecycle.holdsExternalAudio(newOwner, newLease));
                check(lifecycle.externalAudioHeld());
                lifecycle.releaseExternalAudio(newOwner);
                check(!lifecycle.externalAudioHeld());
            }
            default -> throw new AssertionError(args[0]);
        }
    }
}
