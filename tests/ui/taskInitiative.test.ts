import assert from "node:assert/strict";
import test from "node:test";
import {
  getTaskSuggestion,
  nextSuggestionChange,
  readTaskInitiative,
  TASK_SUGGESTION_COOLDOWN,
} from "../../src/taskInitiative.ts";

const now = Date.parse("2026-12-03T08:00:00Z");
const tasks = [
  { id: "due", kind: "todo", done: false, due: "2026-12-03T07:00:00Z" },
  { id: "earliest", kind: "todo", done: false, due: "2026-12-02T07:00:00Z" },
  { id: "old-complete", kind: "todo", done: true, due: "2026-12-01T07:00:00Z" },
  {
    id: "existing-reminder",
    kind: "reminder",
    done: false,
    due: "2026-11-30T07:00:00Z",
  },
  { id: "upcoming", kind: "todo", done: false, due: "2026-12-03T09:00:00Z" },
  { id: "unscheduled", kind: "todo", done: false, due: null },
  { id: "bad-date", kind: "todo", done: false, due: "yesterday" },
];

test("open task panel schedules the next real boundary and cancels when disabled", () => {
  const hour = (h: number) => new Date(2026, 11, 5, h, 0).getTime();
  const enabled = { enabled: true, mutedUntil: 0, quietStart: 22, quietEnd: 8 };
  assert.equal(nextSuggestionChange([], enabled, hour(7)), hour(8));
  assert.equal(nextSuggestionChange([], enabled, hour(8)), hour(22));
  assert.equal(nextSuggestionChange([], {...enabled, mutedUntil: hour(10)}, hour(8)), hour(10));
  const scheduled = [{ kind: "todo", done: false, due: new Date(hour(9)).toISOString() }];
  assert.equal(nextSuggestionChange(scheduled, enabled, hour(8)), hour(9)+1);
  assert.equal(nextSuggestionChange(scheduled, {...enabled, enabled: false}, hour(8)), null);
});

test("quiet hours wrap midnight using local time and preserve the boundary", () => {
  const p = readTaskInitiative('{"enabled":true,"quietStart":22,"quietEnd":8,"snoozeHours":4}');
  const hour = (h: number) => new Date(2026, 11, 5, h, 0).getTime();
  assert.equal(p.snoozeHours, 4);
  for (const h of [0, 7, 22, 23]) assert.equal(getTaskSuggestion(tasks, p, hour(h)), null);
  assert.equal(getTaskSuggestion(tasks, p, hour(8))?.id, "earliest");
});

test("the default and malformed preferences never enroll a user", () => {
  for (const raw of [null, "invalid JSON", '{"enabled":"true"}']) {
    assert.equal(getTaskSuggestion(tasks, readTaskInitiative(raw), now), null);
  }
});

test("only an overdue unfinished regular task becomes an opt-in suggestion", () => {
  const enabled = readTaskInitiative('{"enabled":true}');
  assert.equal(getTaskSuggestion(tasks, enabled, now)?.id, "earliest");
  assert.equal(getTaskSuggestion(tasks.slice(2), enabled, now), null);
  assert.equal(getTaskSuggestion([], enabled, now), null);
});

test("persisted cooldown suppresses duplicate displays across reloads", () => {
  const mutedUntil = now + TASK_SUGGESTION_COOLDOWN;
  const persisted = readTaskInitiative(
    JSON.stringify({ enabled: true, mutedUntil }),
  );
  assert.equal(getTaskSuggestion(tasks, persisted, now), null);
  assert.equal(getTaskSuggestion(tasks, persisted, mutedUntil - 1), null);
  assert.equal(getTaskSuggestion(tasks, persisted, mutedUntil)?.id, "earliest");
});
