type ScheduleStatusRule = {
  type?: string;
  status: string;
  schedule?: {
    buy_count: number;
    buys_done: number;
    skipped?: number;
  } | null;
};

export function scheduleStatus(rule: ScheduleStatusRule): string | null {
  if (rule.type !== "schedule" || !rule.schedule) return null;
  const { buy_count: total, buys_done: done, skipped = 0 } = rule.schedule;
  if (rule.status === "active") return `Running (${done} of ${total})`;
  if (rule.status === "executed") {
    return `Finished (${done} of ${total} done, ${skipped} skipped)`;
  }
  return null;
}
