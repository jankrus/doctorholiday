import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  AUDIT_ACTION_LABEL,
  AUDIT_OUTCOME_LABEL,
  auditFilterFromSearch,
  auditRangeError,
  describeTarget,
  fetchAuditEvents,
  shortId,
} from './audit';

const ACTOR = '00000000-0000-4000-8000-000000000011';

describe('auditFilterFromSearch', () => {
  it('has no filter by default', () => {
    expect(auditFilterFromSearch(new URLSearchParams())).toEqual({
      action: undefined,
      outcome: undefined,
      actor: undefined,
      from: undefined,
      to: undefined,
      offset: 0,
    });
  });

  it('keeps valid values', () => {
    const params = new URLSearchParams({
      action: 'LOGIN',
      outcome: 'FAILURE',
      actor: ACTOR,
      from: '2026-12-10',
      to: '2026-12-11',
      offset: '40',
    });
    expect(auditFilterFromSearch(params)).toEqual({
      action: 'LOGIN',
      outcome: 'FAILURE',
      actor: ACTOR,
      from: '2026-12-10',
      to: '2026-12-11',
      offset: 40,
    });
  });

  it.each([
    ['action', 'FOO'],
    ['outcome', 'x'],
    ['actor', 'abc'],
    ['from', '2026-13-40'],
    ['to', '2026-02-30'],
  ])('drops an invalid %s', (key, value) => {
    expect(auditFilterFromSearch(new URLSearchParams({ [key]: value }))[key as 'action']).toBe(
      undefined,
    );
  });

  it.each(['0002-12-01', '0050-01-01', '1899-12-31'])('drops a day before 1900: %s', (from) => {
    // Years 0-99 would turn into 19xx in Date.UTC; nothing in the log is that old anyway.
    expect(auditFilterFromSearch(new URLSearchParams({ from })).from).toBeUndefined();
  });

  it.each(['-5', '20000', '1.5', 'x'])('falls back to the first page for offset %s', (offset) => {
    expect(auditFilterFromSearch(new URLSearchParams({ offset })).offset).toBe(0);
  });

  it('keeps a range that ends before it starts, so the page can say so', () => {
    const filter = auditFilterFromSearch(
      new URLSearchParams({ from: '2026-12-11', to: '2026-12-10' }),
    );
    expect(filter.from).toBe('2026-12-11');
    expect(filter.to).toBe('2026-12-10');
  });
});

describe('auditRangeError', () => {
  it('reports an end before the start', () => {
    expect(auditRangeError({ from: '2026-12-10', to: '2026-12-09', offset: 0 })).toBe(
      'Das Enddatum liegt vor dem Startdatum.',
    );
  });

  it.each([
    [{ from: '2026-12-10', to: '2026-12-10', offset: 0 }],
    [{ from: '2026-12-10', offset: 0 }],
    [{ to: '2026-12-10', offset: 0 }],
  ])('accepts %o', (filter) => {
    expect(auditRangeError(filter)).toBeUndefined();
  });
});

describe('fetchAuditEvents', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('sends the filter with the practice days as UTC bounds, the end day included', async () => {
    const requests: URL[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => {
        requests.push(new URL(request.url));
        return Response.json({ items: [], total: 0, limit: 20, offset: 20 });
      }),
    );

    await fetchAuditEvents({
      action: 'LOGIN',
      outcome: 'DENIED',
      actor: ACTOR,
      from: '2026-12-10',
      to: '2026-12-11',
      offset: 20,
    });

    const query = requests[0]?.searchParams;
    expect(requests[0]?.pathname).toBe('/api/v1/audit-events');
    expect(query?.get('action')).toBe('LOGIN');
    expect(query?.get('outcome')).toBe('DENIED');
    expect(query?.get('actorId')).toBe(ACTOR);
    // Europe/Berlin is UTC+1 in December; `to` is exclusive, so it is the start of the next day.
    expect(query?.get('from')).toBe('2026-12-09T23:00:00.000Z');
    expect(query?.get('to')).toBe('2026-12-11T23:00:00.000Z');
    expect(query?.get('limit')).toBe('20');
    expect(query?.get('offset')).toBe('20');
  });

  it('sends no bounds without dates', async () => {
    const requests: URL[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => {
        requests.push(new URL(request.url));
        return Response.json({ items: [], total: 0, limit: 20, offset: 0 });
      }),
    );

    await fetchAuditEvents({ offset: 0 });

    expect(requests[0]?.searchParams.has('from')).toBe(false);
    expect(requests[0]?.searchParams.has('to')).toBe(false);
    expect(requests[0]?.searchParams.has('actorId')).toBe(false);
  });

  it('throws on an error answer', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        Response.json({ error: { code: 'FORBIDDEN', message: 'x' } }, { status: 403 }),
      ),
    );
    await expect(fetchAuditEvents({ offset: 0 })).rejects.toThrow();
  });
});

describe('labels', () => {
  it('names every action and outcome', () => {
    // 28 actions and 3 outcomes in the contract; the Record type keeps the lists complete.
    expect(Object.values(AUDIT_ACTION_LABEL)).toHaveLength(28);
    expect(Object.values(AUDIT_ACTION_LABEL).every((label) => label.length > 0)).toBe(true);
    expect(AUDIT_OUTCOME_LABEL).toEqual({
      SUCCESS: 'Erfolgreich',
      FAILURE: 'Fehlgeschlagen',
      DENIED: 'Verweigert',
    });
  });
});

describe('describeTarget', () => {
  it.each([
    ['user:00000000-0000-4000-8000-000000000011', 'Konto 00000011'],
    ['appointment:1a2b3c4d-0000-4000-8000-000000000011', 'Termin 00000011'],
    ['absence:1a2b3c4d-0000-4000-8000-000000000011', 'Abwesenheit 00000011'],
    ['admin_access_grant:1a2b3c4d-0000-4000-8000-000000000011', 'Terminzugriff 00000011'],
    ['settings:1a2b3c4d-0000-4000-8000-000000000011', 'settings 00000011'],
  ])('describes %s', (target, text) => {
    expect(describeTarget(target)).toBe(text);
  });

  it('has nothing to describe without a target', () => {
    expect(describeTarget(undefined)).toBeUndefined();
  });

  it('shortens an ID to its last 8 characters', () => {
    expect(shortId(ACTOR)).toBe('00000011');
  });
});
