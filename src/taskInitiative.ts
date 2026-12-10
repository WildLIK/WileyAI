export const TASK_SUGGESTION_COOLDOWN = 24 * 60 * 60 * 1000;

export type TaskInitiative = {
  enabled: boolean; mutedUntil: number;
  quietStart?: number; quietEnd?: number; snoozeHours?: number;
};

export function readTaskInitiative(raw: string | null): TaskInitiative {
  try {
    const value = JSON.parse(raw ?? "null");
    return {
      enabled: value?.enabled === true,
      quietStart: hour(value?.quietStart),
      quietEnd: hour(value?.quietEnd),
      snoozeHours: [4, 24, 72].includes(value?.snoozeHours) ? value.snoozeHours : 24,
      mutedUntil:
        Number.isSafeInteger(value?.mutedUntil) && value.mutedUntil > 0
          ? value.mutedUntil
          : 0,
    };
  } catch {
    return { enabled: false, mutedUntil: 0 };
  }
}

function hour(value: unknown): number | undefined {
  return typeof value === "number" && Number.isInteger(value) && value >= 0 && value <= 23
    ? value : undefined;
}

export function nextSuggestionChange(
  tasks: readonly { kind: string; done: boolean; due: string | null }[],
  preferences: TaskInitiative,
  now: number,
): number | null {
  if (!preferences.enabled) return null;
  let next = Infinity;
  if (preferences.mutedUntil > now) next = preferences.mutedUntil;
  for (const task of tasks) {
    if (task.done || task.kind !== "todo" || !task.due) continue;
    const when = Date.parse(task.due) + 1;
    if (when > now && when < next) next = when;
  }
  if (preferences.quietStart !== preferences.quietEnd) {
    for (const hour of [preferences.quietStart, preferences.quietEnd]) {
      if (hour === undefined) continue;
      const boundary = new Date(now);
      boundary.setHours(hour, 0, 0, 0);
      if (+boundary <= now) boundary.setDate(boundary.getDate() + 1);
      next = Math.min(next, +boundary);
    }
  }
  return Number.isFinite(next) ? next : null;
}

export function getTaskSuggestion<
  T extends { id: string; kind: string; done: boolean; due: string | null },
>(tasks: readonly T[], preferences: TaskInitiative, now: number): T | null {
  if (!preferences.enabled || preferences.mutedUntil > now) return null;
  const {quietStart, quietEnd} = preferences;
  const currentHour = new Date(now).getHours();
  if (quietStart !== undefined && quietEnd !== undefined && quietStart !== quietEnd) {
    const quiet = quietStart < quietEnd ? currentHour >= quietStart && currentHour < quietEnd
      : currentHour >= quietStart || currentHour < quietEnd;
    if (quiet) return null;
  }
  let selected: T | null = null;
  let earliest = now;
  for (const task of tasks) {
    if (task.done || task.kind !== "todo" || !task.due) continue;
    const due = Date.parse(task.due);
    if (
      due < earliest ||
      (due === earliest && selected && task.id < selected.id)
    ) {
      selected = task;
      earliest = due;
    }
  }
  return selected;
}
