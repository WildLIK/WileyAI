package ru.wildlik.wileyai.mobile;

import android.content.*;
import android.os.Bundle;
import android.os.IBinder;
import android.service.voice.VoiceInteractionService;
import static ru.wildlik.wileyai.mobile.DiagnosticJournal.Event.*;

/** System-selected assistant entry point. Heavy audio/LLM work lives in the explicit foreground service. */
public final class WileyVoiceService extends VoiceInteractionService {
    private static volatile WileyVoiceService current;
    private static volatile WileyVoiceService instance;
    private final VisLifecycle lifecycle = new VisLifecycle();
    static boolean binderProvided() {
        WileyVoiceService service = instance;
        return service != null && service.lifecycle.binderProvided();
    }
    static boolean ready() {
        WileyVoiceService service = current;
        return service != null && service == instance && service.lifecycle.initialized();
    }
    static boolean selected(Context context) { return isActiveService(context, new ComponentName(context, WileyVoiceService.class)); }
    static boolean invoke() { return invoke(false); }
    static boolean invoke(boolean conversation) { return invoke(conversation,0); }
    static boolean invoke(boolean conversation,long wakeId) {
        WileyVoiceService service = current;
        if (service == null || service != instance || !service.lifecycle.initialized()) return false;
        try {
            Bundle args = new Bundle();
            args.putBoolean("conversation", conversation);
            args.putLong("wiley_wake_id", wakeId);
            service.showSession(args, 0);
            return true;
        } catch (IllegalStateException disconnected) {
            DiagnosticLog.lifecycle(VIS_CALL_FAILED, 0);
            service.lifecycle.shutDown();
            service.disconnect();
            return false;
        }
    }
    @Override public void onShowSessionFailed(Bundle args) {
        if (current == this) HandsFreeService.sessionFailed(args == null ? 0 : args.getLong("wiley_wake_id"));
    }
    @Override public void onLaunchVoiceAssistFromKeyguard() { if (current == this) invoke(); }
    @Override public void onCreate() {
        super.onCreate();
        instance = this;
        DiagnosticLog.lifecycle(VIS_CREATE, 0);
    }
    @Override public IBinder onBind(Intent intent) {
        IBinder binder = super.onBind(intent);
        if (binder != null) {
            lifecycle.bound();
            DiagnosticLog.lifecycle(VIS_BIND, 0);
        }
        return binder;
    }
    @Override public boolean onUnbind(Intent intent) {
        lifecycle.unbound();
        DiagnosticLog.lifecycle(VIS_UNBIND, 0);
        disconnect();
        return super.onUnbind(intent);
    }
    @Override public void onReady() {
        if (instance != this || !lifecycle.acceptsReady(selected(this))) {
            DiagnosticLog.lifecycle(VIS_READY_IGNORED, 0);
            return;
        }
        super.onReady();
        if (!lifecycle.initialized()) {
            try {
                setDisabledShowContext(android.service.voice.VoiceInteractionSession.SHOW_WITH_ASSIST
                        | android.service.voice.VoiceInteractionSession.SHOW_WITH_SCREENSHOT);
            } catch (IllegalStateException unavailable) {
                DiagnosticLog.lifecycle(VIS_CALL_FAILED, 1);
                return;
            }
            lifecycle.ready();
            current = this;
            DiagnosticLog.lifecycle(VIS_READY, 0);
            HandsFreeService.bindingReady(this);
        } else HandsFreeService.recover(this, false);
    }

    private void disconnect() {
        if (current != this) return;
        current = null;
        HandsFreeService.bindingLost();
    }

    @Override public void onShutdown() {
        lifecycle.shutDown();
        DiagnosticLog.lifecycle(VIS_SHUTDOWN, 0);
        disconnect();
        super.onShutdown();
    }
    @Override public void onDestroy() {
        lifecycle.destroy();
        if (instance == this) instance = null;
        DiagnosticLog.lifecycle(VIS_DESTROY, 0);
        disconnect();
        super.onDestroy();
    }
}
