import type { ActivityItem } from "../types";

/** Merge rows into a list, dropping ones whose `event_id` is already present. Existing order is kept. */
export function appendUnique(prev: readonly ActivityItem[], incoming: readonly ActivityItem[]): ActivityItem[] {
  const known = new Set(prev.map((i) => i.event_id));
  const added: ActivityItem[] = [];
  for (const item of incoming) {
    if (known.has(item.event_id)) continue;
    known.add(item.event_id);
    added.push(item);
  }
  return [...prev, ...added];
}

/** Put newly polled rows (newest first) ahead of the list, deduped by `event_id`. */
export function prependUnique(prev: readonly ActivityItem[], incoming: readonly ActivityItem[]): ActivityItem[] {
  const fresh = appendUnique([], incoming).sort((a, b) => b.sequence - a.sequence);
  const known = new Set(prev.map((i) => i.event_id));
  return [...fresh.filter((i) => !known.has(i.event_id)), ...prev];
}
