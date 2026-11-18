type ResearchDate = {
  created_at?: string | null;
  recommendation?: string;
};

export type ResearchTrendDay = {
  day: string;
  total: number;
  working: number;
};

const DAY_MS = 86_400_000;
const DAY_PATTERN = /^\d{4}-\d{2}-\d{2}$/;

/** The viewer's calendar date, without converting local midnight into UTC. */
export function calendarDay(date: Date = new Date()): string {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
}

function dayTime(day: string): number | null {
  if (!DAY_PATTERN.test(day)) return null;
  const time = Date.parse(`${day}T00:00:00Z`);
  return Number.isFinite(time) && new Date(time).toISOString().slice(0, 10) === day ? time : null;
}

/** Dates stay calendar keys; UTC arithmetic prevents timezone and DST shifts. */
export function buildResearchTrend(
  leads: readonly ResearchDate[],
  days: number,
  today: string = calendarDay(),
): ResearchTrendDay[] {
  const end = dayTime(today);
  if (end === null) return [];

  const byDay = new Map<string, { total: number; working: number }>();
  let first = end;
  for (const lead of leads) {
    const day = (lead.created_at ?? "").slice(0, 10);
    const time = dayTime(day);
    if (time === null || time > end) continue;
    first = Math.min(first, time);
    const counts = byDay.get(day) ?? { total: 0, working: 0 };
    counts.total += 1;
    if (lead.recommendation === "contact_now") counts.working += 1;
    byDay.set(day, counts);
  }
  if (byDay.size === 0) return [];

  const start = days > 0 ? end - (Math.floor(days) - 1) * DAY_MS : first;
  const data: ResearchTrendDay[] = [];
  for (let time = start; time <= end; time += DAY_MS) {
    const day = new Date(time).toISOString().slice(0, 10);
    const counts = byDay.get(day);
    data.push({ day, total: counts?.total ?? 0, working: counts?.working ?? 0 });
  }
  return data;
}
