import { api } from '../api/client';
import { ApiRequestError } from '../api/errors';
import type { components } from '../api/schema';
import {
  addDays,
  daysBetween,
  formatDay,
  formatDateTime,
  startOfDay,
  dateKey,
} from '../appointments/time';

export type DoctorSchedule = components['schemas']['DoctorSchedule'];
export type WorkingHoursEntry = components['schemas']['WorkingHoursEntry'];
export type Absence = components['schemas']['Absence'];

/** ISO weekday numbers of the contract with the German names. */
export const WEEKDAYS: readonly { day: number; label: string }[] = [
  { day: 1, label: 'Montag' },
  { day: 2, label: 'Dienstag' },
  { day: 3, label: 'Mittwoch' },
  { day: 4, label: 'Donnerstag' },
  { day: 5, label: 'Freitag' },
  { day: 6, label: 'Samstag' },
  { day: 7, label: 'Sonntag' },
];

/** BR-08: at most five time ranges per weekday. */
export const MAX_RANGES_PER_DAY = 5;
/** BR-12: an absence is at most 90 days long. */
export const MAX_ABSENCE_DAYS = 90;
/** BR-12: an absence starts at most 365 days ahead. */
export const MAX_ABSENCE_AHEAD_DAYS = 365;

/** `HH:MM` on full five minutes (BR-08), the `LocalTime` of the contract. */
const LOCAL_TIME = /^([01][0-9]|2[0-3]):[0-5][05]$/;

export type HoursRow = { key: string; weekday: number; start: string; end: string };
export type RowErrors = Record<string, string>;

/** The rows of the editor for a stored schedule, each with a stable key. */
export function rowsFromEntries(entries: readonly WorkingHoursEntry[]): HoursRow[] {
  return [...entries]
    .sort((a, b) => a.weekday - b.weekday || a.startTime.localeCompare(b.startTime))
    .map((entry, index) => ({
      key: `stored-${index}`,
      weekday: entry.weekday,
      start: entry.startTime,
      end: entry.endTime,
    }));
}

export type HoursValidation =
  { entries: WorkingHoursEntry[] } | { errors: RowErrors; general?: string };

/**
 * Checks the rows the way the backend does (the backend stays the authority): full five minutes,
 * the end after the start, no overlap within a weekday (touching ranges are fine), at most five per
 * weekday. Returns the sorted entries for `PUT /doctors/{id}/working-hours`, or an error per row.
 */
export function validateHours(rows: readonly HoursRow[]): HoursValidation {
  const errors: RowErrors = {};
  const byDay = new Map<number, HoursRow[]>();
  for (const row of rows) {
    if (!LOCAL_TIME.test(row.start) || !LOCAL_TIME.test(row.end)) {
      errors[row.key] = 'Bitte geben Sie beide Zeiten auf volle 5 Minuten an.';
      continue;
    }
    if (row.end <= row.start) {
      errors[row.key] = 'Das Ende muss nach dem Beginn liegen.';
      continue;
    }
    byDay.set(row.weekday, [...(byDay.get(row.weekday) ?? []), row]);
  }
  let general: string | undefined;
  for (const [, dayRows] of byDay) {
    const sorted = [...dayRows].sort((a, b) => a.start.localeCompare(b.start));
    if (sorted.length > MAX_RANGES_PER_DAY) {
      general = `Pro Wochentag sind höchstens ${MAX_RANGES_PER_DAY} Zeiträume möglich.`;
    }
    sorted.forEach((row, index) => {
      const previous = sorted[index - 1];
      if (previous && row.start < previous.end) {
        errors[row.key] = 'Dieser Zeitraum überschneidet sich mit einem anderen am selben Tag.';
      }
    });
  }
  if (Object.keys(errors).length > 0 || general) return { errors, general };
  const entries = [...rows]
    .map((row) => ({ weekday: row.weekday, startTime: row.start, endTime: row.end }))
    .sort((a, b) => a.weekday - b.weekday || a.startTime.localeCompare(b.startTime));
  return { entries };
}

export type AbsenceInput = { from: string; to: string };
export type AbsenceValidation =
  { startsAt: string; endsAt: string } | { errors: { from?: string; to?: string } };

/**
 * A whole-day absence from the first day to the last day (both inclusive, practice time zone):
 * it starts at midnight of `from` and ends at midnight after `to` (BR-12).
 */
export function validateAbsence(input: AbsenceInput, today: string): AbsenceValidation {
  const errors: { from?: string; to?: string } = {};
  const key = /^\d{4}-\d{2}-\d{2}$/;
  if (!key.test(input.from)) errors.from = 'Bitte wählen Sie den ersten Tag.';
  if (!key.test(input.to)) errors.to = 'Bitte wählen Sie den letzten Tag.';
  if (errors.from || errors.to) return { errors };
  if (input.to < input.from) errors.to = 'Der letzte Tag darf nicht vor dem ersten Tag liegen.';
  else if (input.to < today) errors.to = 'Der Zeitraum liegt in der Vergangenheit.';
  else if (daysBetween(input.from, input.to) + 1 > MAX_ABSENCE_DAYS) {
    errors.to = `Eine Abwesenheit darf höchstens ${MAX_ABSENCE_DAYS} Tage dauern.`;
  } else if (daysBetween(today, input.from) > MAX_ABSENCE_AHEAD_DAYS) {
    errors.from = `Der erste Tag darf höchstens ${MAX_ABSENCE_AHEAD_DAYS} Tage in der Zukunft liegen.`;
  }
  if (errors.from || errors.to) return { errors };
  return {
    startsAt: startOfDay(input.from).toISOString(),
    endsAt: startOfDay(addDays(input.to, 1)).toISOString(),
  };
}

/** "Montag, 16. November" for a whole-day absence, or the two date-times for any other. */
export function describeAbsence(absence: Pick<Absence, 'startsAt' | 'endsAt'>): string {
  const first = dateKey(new Date(absence.startsAt));
  const wholeDays =
    startOfDay(first).toISOString() === new Date(absence.startsAt).toISOString() &&
    startOfDay(dateKey(new Date(absence.endsAt))).toISOString() ===
      new Date(absence.endsAt).toISOString();
  if (!wholeDays) {
    // With the year always, so the text does not depend on the current date.
    return `${formatDateTime(absence.startsAt, '')} bis ${formatDateTime(absence.endsAt, '')}`;
  }
  const last = addDays(dateKey(new Date(absence.endsAt)), -1);
  return first === last
    ? formatDay(first, '')
    : `${formatDay(first, '')} bis ${formatDay(last, '')}`;
}

/** The schedule of one doctor (A32): weekly working hours and the absences that have not ended. */
export async function fetchSchedule(doctorId: string): Promise<DoctorSchedule> {
  const { data, error } = await api.GET('/api/v1/doctors/{id}/schedule', {
    params: { path: { id: doctorId } },
  });
  if (!data) throw new ApiRequestError(error);
  return data;
}
