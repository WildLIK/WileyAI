package ru.wildlik.wileyai.mobile;

import java.util.List;
import java.util.Set;

final class MediaSelectionProbe {
    static MediaSelection.Session player(int id, String pkg, boolean playing, Set<String> commands) {
        return new MediaSelection.Session(id, pkg, pkg, "Песня", "Исполнитель", playing ? MediaSelection.State.PLAYING : MediaSelection.State.PAUSED,
                commands, 4000, 90000, 1000, 1);
    }

    static void expect(int expected, List<MediaSelection.Session> chosen) {
        if (chosen.size() != 1 || chosen.get(0).id() != expected) throw new AssertionError(chosen);
    }

    public static void main(String[] args) {
        var playing = player(1, "A", true, Set.of("play", "pause", "next"));
        var paused = player(2, "A", false, Set.of("play", "pause"));
        var other = player(3, "B", true, Set.of("play", "pause"));
        expect(1, MediaSelection.choose(List.of(playing), "pause", "", 0, ""));
        expect(1, MediaSelection.choose(List.of(playing, paused), "pause", "", 2, "A"));
        expect(2, MediaSelection.choose(List.of(playing, paused), "play", "#2", 0, ""));
        expect(3, MediaSelection.choose(List.of(playing, other), "pause", "", 3, "A"));
        expect(3, MediaSelection.choose(List.of(playing, other), "pause", "", 0, "B"));
        expect(1, MediaSelection.choose(List.of(other, playing), "next", "", 3, "B"));
        expect(1, MediaSelection.choose(List.of(other, playing), "pause", "a", 3, "B"));
        if (MediaSelection.choose(List.of(playing, other), "pause", "", 0, "").size() != 2) throw new AssertionError("ambiguous players");
        var secondPlaying = player(2, "A", true, Set.of("pause"));
        if (MediaSelection.choose(List.of(playing, secondPlaying), "pause", "A", 0, "A").size() != 2) throw new AssertionError("same-package sessions");
        if (!MediaSelection.choose(List.of(other), "pause", "#1", 0, "").isEmpty()) throw new AssertionError("vanished session");
        if (!MediaSelection.choose(List.of(other), "next", "", 0, "").isEmpty()) throw new AssertionError("unsupported transport");
        var stale = player(1, "A", true, Set.of("next"));
        if (MediaSelection.trackChanged(playing, stale)) throw new AssertionError("cached track confirmed next");
        var changed = new MediaSelection.Session(1,"A","A","Новая","Исполнитель",MediaSelection.State.PLAYING,Set.of("next"),0,90000,1001,2);
        if (!MediaSelection.trackChanged(playing, changed) || MediaSelection.trackChanged(playing, other)) throw new AssertionError("confirmation identity");
        if (!MediaSelection.matches(player(5, "МТС Музыка", true, Set.of()), "МТС Музыке")) throw new AssertionError("spoken case");
        if (MediaSelection.matches(player(5, "Chrome", true, Set.of()), "Chro")) throw new AssertionError("partial player name");
    }
}
