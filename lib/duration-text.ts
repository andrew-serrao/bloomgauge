// How long something lasted, in one style everywhere (1.63 consistency audit: 125 minutes read
// "2 h 5 min" on some screens and "2.1 h" on others). Whole minutes, hours with their minutes,
// days past 48 hours.

/** '45 min', '2 h 5 min', '3 d 4 h'; 'under 1 min' below a minute, '—' without a number. */
export function durationText(minutes: number | null | undefined): string {
  if (minutes == null || !Number.isFinite(minutes)) return '—';
  const m = Math.max(0, Math.round(minutes));
  if (m < 1) return 'under 1 min';
  if (m < 60) return `${m} min`;
  if (m < 48 * 60) {
    const h = Math.floor(m / 60),
      rest = m % 60;
    return rest ? `${h} h ${rest} min` : `${h} h`;
  }
  const d = Math.floor(m / 1440),
    h = Math.floor((m % 1440) / 60);
  return h ? `${d} d ${h} h` : `${d} d`;
}
