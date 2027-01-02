// The API gives each stop's start and its rounded duration in minutes.
export function addStop(hours, start, duration) {
  const match = /^(\d{1,2}):(\d{2})/.exec(start || "");
  if (!match) return;
  let minute = Number(match[1]) * 60 + Number(match[2]);
  const end = Math.min(1440, minute + Number(duration));
  while (minute < end) {
    const hour = Math.floor(minute / 60);
    const next = Math.min(end, (hour + 1) * 60);
    hours[hour] = (hours[hour] || 0) + next - minute;
    minute = next;
  }
}

// Estimate per-hour SMV efficiency. The punch feed has a total break, not
// exact break punches. Allocate it to the scheduled lunch ending at 14:00.
// Split time between styles by pieces as in machine_efficiency.compute.
export function hourEfficiency(punch, styles, hour, pieces, machinePieces) {
  if (!punch?.count_from_time || !styles?.length || !(pieces > 0) || !(machinePieces > 0)) return null;
  const [h, m] = punch.count_from_time.split(":").map(Number);
  const start = h * 60 + m;
  const from = Math.max(start, hour * 60);
  const to = Math.min(start + punch.working_seconds / 60, (hour + 1) * 60);
  const lunchEnd = 14 * 60;
  const lunch = Math.max(0, Math.min(to, lunchEnd) - Math.max(from, lunchEnd - (punch.break_seconds || 0) / 60));
  const minutes = to - from - lunch;
  if (!(minutes > 0)) return null;
  let earned = 0, valued = 0;
  for (const row of styles) {
    if (!row.mapped || !(row.smv > 0)) continue;
    const qty = Number(row.by_hour?.[hour] || 0);
    earned += qty * row.smv;
    valued += qty;
  }
  return valued ? Math.round(100 * earned / (minutes * valued / machinePieces)) : null;
}
