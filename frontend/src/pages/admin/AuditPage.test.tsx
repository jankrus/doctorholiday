import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it } from 'vitest';
import type { Role } from '../../api/client';
import type { AuditEvent } from '../../admin/audit';
import { renderRoute } from '../../test/render';
import { activeSession, apiError, stubSession } from '../../test/session';
import { freezeTime } from '../../test/appointments';

// The signed-in admin of `activeSession`.
const ME = '00000000-0000-4000-8000-000000000001';
const STAFF = '00000000-0000-4000-8000-000000000011';

const event = (n: number, overrides: Partial<AuditEvent> = {}): AuditEvent => ({
  id: `00000000-0000-4000-8000-0000000000e${n}`,
  actorId: STAFF,
  action: 'LOGIN',
  target: `user:${STAFF}`,
  ip: '10.0.0.7',
  timestamp: `2026-11-1${n}T08:00:00.000Z`,
  outcome: 'SUCCESS',
  ...overrides,
});

const EVENTS = [
  event(3, { action: 'ROLE_CHANGED', actorId: ME }),
  event(2, { action: 'ACCESS_DENIED', outcome: 'DENIED' }),
  event(1),
];

type Setup = {
  role?: Role;
  events?: AuditEvent[];
  total?: number;
  list?: () => Response;
};

function setup(
  path = '/admin/audit',
  { role = 'ADMIN', events = EVENTS, total, list }: Setup = {},
) {
  const queries: URLSearchParams[] = [];
  stubSession(activeSession(role), {
    'GET /api/v1/audit-events': (request) => {
      const query = new URL(request.url).searchParams;
      queries.push(query);
      return list
        ? list()
        : Response.json({
            items: events,
            total: total ?? events.length,
            limit: 20,
            offset: Number(query.get('offset') ?? 0),
          });
    },
  });
  const router = renderRoute(path);
  return { router, queries };
}

const typing = () => userEvent.setup();
const rows = () =>
  within(screen.getByRole('list', { name: 'Protokolleinträge' })).getAllByRole('listitem');

describe('AuditPage', () => {
  beforeEach(() => freezeTime());

  it('lists the events newest first with labels', async () => {
    setup();
    expect(await screen.findByText('Einträge 1 bis 3 von 3')).toBeVisible();

    const [first, second, third] = rows();
    expect(within(first as HTMLElement).getByText('Rolle geändert')).toBeVisible();
    expect(within(first as HTMLElement).getByText(/Durch: Sie/)).toBeVisible();
    expect(within(first as HTMLElement).getByText('Erfolgreich')).toBeVisible();
    expect(within(second as HTMLElement).getByText('Zugriff verweigert')).toBeVisible();
    expect(within(second as HTMLElement).getByText('Verweigert')).toBeVisible();
    expect(within(third as HTMLElement).getByText('Anmeldung')).toBeVisible();
    expect(within(third as HTMLElement).getByText(/Durch: Konto 00000011/)).toBeVisible();
    expect(within(third as HTMLElement).getByText(/Betrifft: Konto 00000011/)).toBeVisible();
    expect(within(third as HTMLElement).getByText(/IP 10\.0\.0\.7/)).toBeVisible();
  });

  it('renders an anonymous event without actor, target and IP', async () => {
    const anonymous: AuditEvent = {
      id: '00000000-0000-4000-8000-0000000000e9',
      action: 'LOGIN',
      timestamp: '2026-11-12T08:00:00.000Z',
      outcome: 'FAILURE',
    };
    setup('/admin/audit', { events: [anonymous] });
    await screen.findByText('Einträge 1 bis 1 von 1');

    const [row] = rows();
    expect(within(row as HTMLElement).getByText(/Durch: Unbekannt/)).toBeVisible();
    expect(within(row as HTMLElement).getByText('Fehlgeschlagen')).toBeVisible();
    expect(row).not.toHaveTextContent('undefined');
    expect(row).not.toHaveTextContent('IP');
    expect(row).not.toHaveTextContent('Betrifft');
  });

  it('sends the filters of the query string', async () => {
    const { queries } = setup(
      `/admin/audit?action=LOGIN&outcome=FAILURE&actor=${STAFF}&from=2026-11-10&to=2026-11-11&offset=20`,
    );
    await waitFor(() => expect(queries).toHaveLength(1));

    const query = queries[0];
    expect(query?.get('action')).toBe('LOGIN');
    expect(query?.get('outcome')).toBe('FAILURE');
    expect(query?.get('actorId')).toBe(STAFF);
    expect(query?.get('from')).toBe('2026-11-09T23:00:00.000Z');
    expect(query?.get('to')).toBe('2026-11-11T23:00:00.000Z');
    expect(query?.get('offset')).toBe('20');
    expect(query?.get('limit')).toBe('20');
  });

  it('filters by action through the query string and starts on the first page', async () => {
    const { router, queries } = setup('/admin/audit?offset=20', { total: 60 });
    await screen.findByText('Einträge 21 bis 23 von 60');

    await typing().click(screen.getByRole('combobox', { name: 'Aktion' }));
    await typing().click(await screen.findByRole('option', { name: 'Rolle geändert' }));

    await waitFor(() => expect(router.state.location.search).toBe('?action=ROLE_CHANGED'));
    await waitFor(() => expect(queries.at(-1)?.get('action')).toBe('ROLE_CHANGED'));
    expect(queries.at(-1)?.get('offset')).toBe('0');
  });

  it('shows the full IDs as title text', async () => {
    setup();
    await screen.findByText('Einträge 1 bis 3 von 3');

    const [, , third] = rows();
    expect(within(third as HTMLElement).getByText(/Durch: Konto 00000011/)).toHaveAttribute(
      'title',
      STAFF,
    );
    expect(within(third as HTMLElement).getByText(/Betrifft: Konto 00000011/)).toHaveAttribute(
      'title',
      `user:${STAFF}`,
    );
  });

  it('applies a typed date only once it is complete, keeping what was typed meanwhile', async () => {
    const { router, queries } = setup();
    await screen.findByText('Einträge 1 bis 3 von 3');
    const from = screen.getByLabelText('Von');

    // What Chrome reports while "01122026" is typed: nothing until the year has a digit, then the
    // year grows from 0002 to 2026.
    for (const value of ['', '0002-12-01', '0020-12-01', '0202-12-01']) {
      fireEvent.change(from, { target: { value } });
      expect(from).toHaveValue(value);
    }
    expect(router.state.location.search).toBe('');
    fireEvent.change(from, { target: { value: '2026-12-01' } });

    await waitFor(() => expect(router.state.location.search).toBe('?from=2026-12-01'));
    await waitFor(() => expect(queries.at(-1)?.get('from')).toBe('2026-11-30T23:00:00.000Z'));
    expect(queries.filter((query) => query.has('from'))).toHaveLength(1);
    expect(from).toHaveValue('2026-12-01');
  });

  it('removes a date filter once the field is left empty', async () => {
    const { router } = setup('/admin/audit?from=2026-11-10');
    await screen.findByText('Einträge 1 bis 3 von 3');
    const from = screen.getByLabelText('Von');
    expect(from).toHaveValue('2026-11-10');

    // An incomplete date reads as empty too, so emptiness alone does not remove the filter.
    fireEvent.change(from, { target: { value: '' } });
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(router.state.location.search).toBe('?from=2026-11-10');
    fireEvent.blur(from);

    await waitFor(() => expect(router.state.location.search).toBe(''));
  });

  it('does not send a range that ends before it starts', async () => {
    const { queries } = setup('/admin/audit?from=2026-11-11&to=2026-11-10');

    expect(await screen.findByText('Das Enddatum liegt vor dem Startdatum.')).toBeVisible();
    expect(queries).toHaveLength(0);
  });

  it('pages through the log', async () => {
    const { queries } = setup('/admin/audit', { total: 45 });
    await screen.findByText('Einträge 1 bis 3 von 45');
    expect(screen.getByRole('button', { name: 'Zurück' })).toBeDisabled();

    await typing().click(screen.getByRole('button', { name: 'Weiter' }));
    await waitFor(() => expect(queries.at(-1)?.get('offset')).toBe('20'));
  });

  it('stops paging at the offset limit', async () => {
    setup('/admin/audit?offset=9990', { total: 20000 });
    await screen.findByText('Einträge 9991 bis 9993 von 20000');

    expect(screen.getByRole('button', { name: 'Weiter' })).toBeDisabled();
    expect(screen.getByText(/Ältere Einträge finden Sie über den Zeitraum\./)).toBeVisible();
  });

  it('removes the person filter', async () => {
    const { router } = setup(`/admin/audit?actor=${STAFF}`);
    await screen.findByText('Einträge 1 bis 3 von 3');
    expect(screen.getByText('Person 00000011')).toBeVisible();

    await typing().click(screen.getByRole('button', { name: 'Filter Person entfernen' }));
    await waitFor(() => expect(router.state.location.search).toBe(''));
  });

  it('tells when no entry matches', async () => {
    setup('/admin/audit', { events: [] });
    expect(await screen.findByText('Keine Einträge mit dieser Auswahl.')).toBeVisible();
  });

  it('shows a generic message when the log cannot be loaded', async () => {
    setup('/admin/audit', { list: () => apiError('INTERNAL_ERROR', 500) });
    expect(
      await screen.findByText('Etwas ist schiefgelaufen. Bitte versuchen Sie es erneut.'),
    ).toBeVisible();
    expect(screen.queryByText('Server text.')).not.toBeInTheDocument();
  });

  it.each(['PATIENT', 'STAFF', 'DOCTOR'] as const)(
    'redirects %s without asking for the log',
    async (role) => {
      const { router, queries } = setup('/admin/audit', { role });

      await waitFor(() => expect(router.state.location.pathname).not.toBe('/admin/audit'));
      expect(queries).toHaveLength(0);
    },
  );
});
