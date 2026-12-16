import { describe, expect, it } from 'vitest';
import {
  describeAbsence,
  MAX_ABSENCE_DAYS,
  rowsFromEntries,
  validateAbsence,
  validateHours,
  type HoursRow,
} from './schedule';

const row = (
  weekday: number,
  start: string,
  end: string,
  key = `${weekday}-${start}`,
): HoursRow => ({
  key,
  weekday,
  start,
  end,
});

describe('rowsFromEntries', () => {
  it('sorts by weekday and start', () => {
    const rows = rowsFromEntries([
      { weekday: 3, startTime: '14:00', endTime: '17:00' },
      { weekday: 1, startTime: '13:00', endTime: '16:00' },
      { weekday: 1, startTime: '08:00', endTime: '12:00' },
    ]);
    expect(rows.map((r) => [r.weekday, r.start])).toEqual([
      [1, '08:00'],
      [1, '13:00'],
      [3, '14:00'],
    ]);
    expect(new Set(rows.map((r) => r.key)).size).toBe(3);
  });
});

describe('validateHours', () => {
  it('returns the sorted entries of valid rows', () => {
    const result = validateHours([row(2, '13:00', '17:00'), row(1, '08:00', '12:00')]);
    expect(result).toEqual({
      entries: [
        { weekday: 1, startTime: '08:00', endTime: '12:00' },
        { weekday: 2, startTime: '13:00', endTime: '17:00' },
      ],
    });
  });

  it('accepts no rows at all (a doctor without working hours)', () => {
    expect(validateHours([])).toEqual({ entries: [] });
  });

  it('accepts touching ranges', () => {
    expect('entries' in validateHours([row(1, '08:00', '12:00'), row(1, '12:00', '16:00')])).toBe(
      true,
    );
  });

  it.each([
    [
      'an end before the start',
      row(1, '12:00', '08:00', 'a'),
      'Das Ende muss nach dem Beginn liegen.',
    ],
    [
      'an equal start and end',
      row(1, '08:00', '08:00', 'a'),
      'Das Ende muss nach dem Beginn liegen.',
    ],
    [
      'minutes that are not on 5',
      row(1, '08:03', '12:00', 'a'),
      'Bitte geben Sie beide Zeiten auf volle 5 Minuten an.',
    ],
    [
      'an empty time',
      row(1, '', '12:00', 'a'),
      'Bitte geben Sie beide Zeiten auf volle 5 Minuten an.',
    ],
    [
      '24:00',
      row(1, '08:00', '24:00', 'a'),
      'Bitte geben Sie beide Zeiten auf volle 5 Minuten an.',
    ],
  ])('rejects %s', (_name, bad, message) => {
    expect(validateHours([bad])).toEqual({ errors: { a: message }, general: undefined });
  });

  it('marks the later of two overlapping ranges of one weekday', () => {
    const result = validateHours([
      row(1, '08:00', '12:00', 'first'),
      row(1, '11:00', '15:00', 'second'),
    ]);
    expect('errors' in result && result.errors).toEqual({
      second: 'Dieser Zeitraum überschneidet sich mit einem anderen am selben Tag.',
    });
  });

  it('does not compare ranges of different weekdays', () => {
    expect('entries' in validateHours([row(1, '08:00', '12:00'), row(2, '08:00', '12:00')])).toBe(
      true,
    );
  });

  it('allows five ranges per weekday and rejects six', () => {
    const day = (count: number) =>
      Array.from({ length: count }, (_, i) =>
        row(
          1,
          `${String(8 + i * 2).padStart(2, '0')}:00`,
          `${String(9 + i * 2).padStart(2, '0')}:00`,
        ),
      );
    expect('entries' in validateHours(day(5))).toBe(true);
    const six = validateHours(day(6));
    expect('general' in six && six.general).toContain('höchstens 5');
  });
});

describe('validateAbsence', () => {
  const today = '2026-11-13';

  it('turns the first and last day into Berlin midnights (the last day is inclusive)', () => {
    expect(validateAbsence({ from: '2026-11-16', to: '2026-11-18' }, today)).toEqual({
      startsAt: '2026-11-15T23:00:00.000Z',
      endsAt: '2026-11-18T23:00:00.000Z',
    });
  });

  it('accepts a single day', () => {
    expect(validateAbsence({ from: '2026-11-16', to: '2026-11-16' }, today)).toEqual({
      startsAt: '2026-11-15T23:00:00.000Z',
      endsAt: '2026-11-16T23:00:00.000Z',
    });
  });

  it('follows the clock change in spring (CET to CEST on 29 March 2026)', () => {
    expect(validateAbsence({ from: '2026-03-28', to: '2026-03-29' }, '2026-03-01')).toEqual({
      startsAt: '2026-03-27T23:00:00.000Z',
      endsAt: '2026-03-29T22:00:00.000Z',
    });
  });

  it('accepts a period that started in the past but has not ended', () => {
    expect('startsAt' in validateAbsence({ from: '2026-11-10', to: '2026-11-14' }, today)).toBe(
      true,
    );
  });

  it.each([
    [{ from: '', to: '2026-11-16' }, { from: 'Bitte wählen Sie den ersten Tag.' }],
    [{ from: '2026-11-16', to: '' }, { to: 'Bitte wählen Sie den letzten Tag.' }],
    [
      { from: '2026-11-18', to: '2026-11-16' },
      { to: 'Der letzte Tag darf nicht vor dem ersten Tag liegen.' },
    ],
    [{ from: '2026-11-01', to: '2026-11-05' }, { to: 'Der Zeitraum liegt in der Vergangenheit.' }],
    [
      { from: '2026-11-16', to: '2027-03-01' },
      { to: `Eine Abwesenheit darf höchstens ${MAX_ABSENCE_DAYS} Tage dauern.` },
    ],
    [
      { from: '2027-12-01', to: '2027-12-02' },
      { from: 'Der erste Tag darf höchstens 365 Tage in der Zukunft liegen.' },
    ],
  ])('rejects %j', (input, errors) => {
    expect(validateAbsence(input, today)).toEqual({ errors });
  });

  it('allows exactly 90 days', () => {
    expect('startsAt' in validateAbsence({ from: '2026-11-16', to: '2027-02-13' }, today)).toBe(
      true,
    );
    expect('errors' in validateAbsence({ from: '2026-11-16', to: '2027-02-14' }, today)).toBe(true);
  });
});

describe('describeAbsence', () => {
  it('names a single whole day', () => {
    expect(
      describeAbsence({ startsAt: '2026-11-15T23:00:00.000Z', endsAt: '2026-11-16T23:00:00.000Z' }),
    ).toBe('Montag, 16. November 2026');
  });

  it('names the first and the last day of a period', () => {
    expect(
      describeAbsence({ startsAt: '2026-11-15T23:00:00.000Z', endsAt: '2026-11-18T23:00:00.000Z' }),
    ).toBe('Montag, 16. November 2026 bis Mittwoch, 18. November 2026');
  });

  it('shows the times of an absence that is not made of whole days', () => {
    expect(
      describeAbsence({ startsAt: '2026-11-16T11:00:00.000Z', endsAt: '2026-11-16T15:30:00.000Z' }),
    ).toBe('Montag, 16. November 2026, 12:00 Uhr bis Montag, 16. November 2026, 16:30 Uhr');
  });
});
