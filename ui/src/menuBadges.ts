export const MENU_BADGE_PATHS = [
  "/api/activity?kind=error&limit=500",
  "/api/rules",
] as const;

export function isToday(iso: string) {
  const date = new Date(iso);
  return !Number.isNaN(date.getTime()) && date.toDateString() === new Date().toDateString();
}

export function countToday(items: { time: string }[]) {
  return items.filter((item) => isToday(item.time)).length;
}

let staleAssets = 0;
const listeners = new Set<(count: number) => void>();

export function getStaleAssets() {
  return staleAssets;
}

export function publishStaleAssets(count: number) {
  if (count === staleAssets) return;
  staleAssets = count;
  for (const listener of listeners) listener(count);
}

export function subscribeStaleAssets(listener: (count: number) => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
