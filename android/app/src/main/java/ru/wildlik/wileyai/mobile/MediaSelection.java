package ru.wildlik.wileyai.mobile;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Set;

/** Selection and confirmation rules shared by the media UI and the command executor. */
final class MediaSelection {
    enum State { PLAYING, PAUSED, STOPPED, LOADING, ERROR, UNKNOWN }

    record Session(int id, String pkg, String app, String title, String artist, State state,
                   Set<String> commands, long position, long duration, long observedAt,
                   long metadataRevision, String mediaId, long queueItem) {
        Session(int id, String pkg, String app, String title, String artist, State state,
                Set<String> commands, long position, long duration, long observedAt, long metadataRevision) {
            this(id, pkg, app, title, artist, state, commands, position, duration, observedAt, metadataRevision, "", -1);
        }

        boolean supports(String verb) {
            String command = verb.startsWith("position:") || verb.startsWith("seek:") ? "seek" : verb;
            return command.equals("status") || command.equals("player") || commands.contains(command)
                    || command.equals("play") && state == State.PLAYING
                    || command.equals("pause") && state == State.PAUSED;
        }
    }

    static List<Session> choose(List<Session> sessions, String verb, String explicit, int last, String preferred) {
        List<Session> suitable = new ArrayList<>(), playing = new ArrayList<>();
        for (Session session : sessions) {
            if ((!explicit.isEmpty() && !matches(session, explicit)) || !session.supports(verb)) continue;
            suitable.add(session);
            if (session.state == State.PLAYING) playing.add(session);
        }
        if (playing.size() == 1) return playing;
        for (Session session : suitable) if (session.id == last) return List.of(session);
        List<Session> preferredSessions = new ArrayList<>();
        if (!preferred.isEmpty()) {
            for (Session session : suitable) if (preferred.equals(session.pkg)) preferredSessions.add(session);
            if (preferredSessions.size() == 1) return preferredSessions;
        }
        return playing.isEmpty() ? suitable : playing;
    }

    static boolean matches(Session session, String target) {
        String name = name(target);
        if (name.isEmpty()) return false;
        if (name.equals("#" + session.id) || name.equals(name(session.pkg)) || name.equals(name(session.app))) return true;
        return switch (session.pkg) {
            case "ru.mts.music.android" -> name.matches("(?:мтс музыка|кион|кион музыка)");
            case "ru.yandex.music" -> name.equals("яндекс музыка") || name.equals("яндекс.музыка");
            case "com.android.chrome" -> name.matches("(?:chrome|хром|гугл хром)");
            case "com.google.android.youtube" -> name.matches("(?:youtube|ютуб|ютюб)");
            case "app.revanced.android.youtube" -> name.matches("(?:youtube revanced|ютуб ревансед|ревансед)");
            default -> false;
        };
    }

    private static String name(String value) {
        return value.toLowerCase(Locale.ROOT).replace('ё', 'е').replaceAll("[«»\"“”]", "")
                .trim().replaceAll("\\s+", " ").replaceFirst("музык[еу]$", "музыка")
                .replaceFirst("(хром|ютуб|ютюб)е$", "$1");
    }

    static boolean trackChanged(Session before, Session after) {
        if (before.id != after.id || after.observedAt < before.observedAt) return false;
        if (before.queueItem >= 0 && after.queueItem >= 0 && before.queueItem != after.queueItem) return true;
        if (after.metadataRevision <= before.metadataRevision) return false;
        if (!before.mediaId.isEmpty() && !after.mediaId.isEmpty()) return !before.mediaId.equals(after.mediaId);
        return !before.title.isEmpty() && !after.title.isEmpty() && !before.title.equals(after.title);
    }

    private MediaSelection() {}
}
