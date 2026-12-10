package ru.wildlik.wileyai.mobile;

import android.os.StatFs;
import android.os.SystemClock;
import android.text.format.Formatter;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;
import java.io.File;
import java.util.ArrayList;
import java.util.List;
import java.util.function.BooleanSupplier;
import java.util.function.LongSupplier;
import java.util.function.Supplier;

/** Shows existing model jobs without starting a second downloader. */
final class DownloadCenter {
    private final MainActivity owner;
    private final MobileUi ui;
    private final List<Row> rows = new ArrayList<>();

    DownloadCenter(MainActivity owner, MobileUi ui, LinearLayout container) {
        this.owner = owner;
        this.ui = ui;
        File files = owner.getFilesDir();
        StatFs disk = new StatFs(files.getAbsolutePath());
        TextView location = ui.text("Хранилище приложения · свободно "
                + bytes(disk.getAvailableBytes()) + " из " + bytes(disk.getTotalBytes()), 14, ui.theme.text);
        container.addView(location);
    }

    private String bytes(long count) { return Formatter.formatFileSize(owner, count); }

    void add(LinearLayout container, String name, String folder, long total,
             BooleanSupplier running, BooleanSupplier installed, LongSupplier downloaded,
             Supplier<String> status, Runnable pause, Runnable manage) {
        LinearLayout card = ui.vertical();
        card.setPadding(ui.dp(12), ui.dp(12), ui.dp(12), ui.dp(12));
        card.setBackground(ui.panel(ui.theme.low, 18));
        card.addView(ui.text(name, 17, ui.theme.text));
        TextView label = ui.text("", 14, ui.theme.text);
        card.addView(label);
        ProgressBar bar = new ProgressBar(owner, null, android.R.attr.progressBarStyleHorizontal);
        bar.setMax(100);
        bar.setContentDescription("Прогресс " + name);
        card.addView(bar);
        card.addView(ui.text(new File(owner.getFilesDir(), folder).getAbsolutePath(), 12, ui.theme.text));
        Button pauseButton = ui.button("Приостановить", pause);
        card.addView(pauseButton);
        card.addView(ui.button("Управлять загрузкой", manage));
        container.addView(card);
        rows.add(new Row(total, running, installed, downloaded, status, label, bar, pauseButton));
    }

    void refresh() {
        long time = SystemClock.elapsedRealtime();
        for (Row row : rows) {
            boolean working = row.running.getAsBoolean();
            boolean complete = row.installed.getAsBoolean() && !working;
            long done = complete ? row.total : row.downloaded.getAsLong();
            if (working && row.started == 0) row.started = time;
            if (!working) row.started = 0;
            if (working && done > row.previous && row.at != 0 && time > row.at)
                row.rate = (done - row.previous) * 1000L / (time - row.at);
            if (!working || done < row.previous) row.rate = 0;
            String line = row.status.get() + "\n";
            if (done >= 0) line += bytes(done) + " из " + bytes(row.total);
            if (row.rate > 0 && done > 0 && done < row.total) {
                line += " · " + bytes(row.rate) + "/с";
                line += " · около " + Math.max(1, (row.total - done) / row.rate) + " с";
            }
            if (row.started > 0) line += " · прошло " + (time - row.started) / 1000L + " с";
            row.label.setText(line);
            row.bar.setIndeterminate(working && done < 0);
            if (done >= 0) row.bar.setProgress((int) Math.min(100, done * 100 / row.total));
            row.pause.setEnabled(working);
            row.previous = done;
            row.at = time;
        }
    }

    private static final class Row {
        final long total;
        final BooleanSupplier running, installed;
        final LongSupplier downloaded;
        final Supplier<String> status;
        final TextView label;
        final ProgressBar bar;
        final Button pause;
        long previous, at, rate, started;
        Row(long total, BooleanSupplier running, BooleanSupplier installed, LongSupplier downloaded,
            Supplier<String> status, TextView label, ProgressBar bar, Button pause) {
            this.total = total; this.running = running; this.installed = installed; this.downloaded = downloaded;
            this.status = status; this.label = label; this.bar = bar; this.pause = pause;
        }
    }
}
