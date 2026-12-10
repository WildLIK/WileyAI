package ru.wildlik.wileyai.mobile;

import android.content.Context;
import android.os.SystemClock;
import android.text.TextUtils;
import android.view.View;
import android.widget.LinearLayout;
import android.widget.TextView;
import java.util.List;
import java.util.function.Consumer;

/** Visible UI only. Reads the existing wake and R05 playback sources. */
@android.annotation.SuppressLint("ViewConstructor") // Constructed in Java with the active theme and scopes.
final class LiveBarView extends LinearLayout {
    static final String ENABLED = "live_bar_enabled";
    private final LiveBarState.Source request;
    private final LiveBarState.Source system;
    private final TextView summary;
    private final TextView details;
    private final Runnable redraw = () -> render(true);
    private final Runnable refresh = () -> {
        removeCallbacks(redraw);
        post(redraw);
    };
    private final Consumer<MediaSessions.Event> playback = event -> refresh.run();
    private boolean active, expanded;
    private List<LiveBarState.Status> shown = List.of();

    LiveBarView(Context context, WileyTheme theme, LiveBarState.Source request, LiveBarState.Source system) {
        super(context);
        this.request = request;
        this.system = system;
        setOrientation(VERTICAL);
        android.graphics.drawable.GradientDrawable panel = new android.graphics.drawable.GradientDrawable();
        panel.setColor(theme.low);
        panel.setStroke(dp(1), theme.border);
        panel.setCornerRadius(dp(12));
        setBackground(panel);
        summary = new TextView(context);
        summary.setTextColor(theme.accentText);
        summary.setTextSize(12);
        summary.setMinHeight(dp(32));
        summary.setGravity(android.view.Gravity.CENTER_VERTICAL);
        summary.setMaxLines(2);
        summary.setEllipsize(TextUtils.TruncateAt.END);
        summary.setPadding(dp(12), dp(5), dp(12), dp(5));
        summary.setTooltipText("Почему WileyAI ожидает");
        summary.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        addView(summary);
        details = new TextView(context);
        details.setTextColor(theme.text);
        details.setTextSize(13);
        details.setPadding(dp(12), 0, dp(12), dp(8));
        details.setVisibility(GONE);
        addView(details);
        summary.setOnClickListener(view -> {
            expanded = !expanded;
            render(false);
        });
    }

    private int dp(int value) { return Math.round(value * getResources().getDisplayMetrics().density); }

    void start() {
        if (active) return;
        boolean enabled = getContext().getSharedPreferences("wiley-mobile", Context.MODE_PRIVATE).getBoolean(ENABLED, true);
        setVisibility(enabled ? VISIBLE : GONE);
        if (!enabled) return;
        active = true;
        HandsFreeService.LIVE.observe(refresh);
        ReleaseUpdates.LIVE.observe(refresh);
        if (request != null) request.observe(refresh);
        if (system != null) system.observe(refresh);
        MediaSessions.observePlayback(getContext(), playback);
        render(false);
    }

    void stop() {
        if (!active) return;
        active = false;
        expanded = false;
        removeCallbacks(redraw);
        HandsFreeService.LIVE.unobserve(refresh);
        ReleaseUpdates.LIVE.unobserve(refresh);
        if (request != null) request.unobserve(refresh);
        if (system != null) system.unobserve(refresh);
        MediaSessions.unobservePlayback(playback);
        details.setVisibility(GONE);
    }

    @Override protected void onDetachedFromWindow() {
        stop();
        super.onDetachedFromWindow();
    }

    private static LiveBarState.Status music() {
        var snapshot = MediaSessions.playbackSnapshot();
        if (snapshot.playback().stale()) return null;
        if (snapshot.playback().state() == MediaPlayback.State.UNKNOWN_SOURCE)
            return LiveBarState.status(LiveBarState.Stage.UNKNOWN_MUSIC, "");
        if (snapshot.playback().state() != MediaPlayback.State.KNOWN_SOURCE) return null;
        for (var session : snapshot.sessions()) {
            if (!snapshot.playback().sources().contains(session.id())) continue;
            String title = session.app() + (session.title().isBlank() ? "" : " · " + session.title());
            return LiveBarState.status(LiveBarState.Stage.MUSIC, title);
        }
        return null;
    }

    private void render(boolean onlyChanged) {
        if (!active) return;
        var states = LiveBarState.order(request == null ? null : request.snapshot(),
                HandsFreeService.LIVE.snapshot(), system == null ? null : system.snapshot(), ReleaseUpdates.LIVE.snapshot(),
                HandsFreeService.liveActivation(getContext()), music());
        if (onlyChanged && states.equals(shown)) return;
        shown = states;
        if (states.isEmpty()) {
            setVisibility(GONE);
            return;
        }
        setVisibility(VISIBLE);
        String caption = states.get(0).label();
        if (states.size() > 1) caption += "\n" + states.get(1).label();
        summary.setText(caption);
        details.setVisibility(expanded ? VISIBLE : GONE);
        if (!expanded) return;
        StringBuilder explanation = new StringBuilder();
        for (var state : states) {
            if (explanation.length() > 0) explanation.append("\n\n");
            explanation.append(state.label()).append("\n").append(state.stage().why);
            if (state.started() > 0)
                explanation.append(" Прошло ").append(Math.max(0, SystemClock.elapsedRealtime() - state.started()) / 1000).append(" с.");
        }
        details.setText(explanation);
    }
}
