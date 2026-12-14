import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it } from 'vitest';
import type { Role } from '../../api/client';
import type { Appointment, AvailableTime } from '../../appointments/api';
import {
  appointment,
  availabilityHandler,
  baseHandlers,
  BERGER,
  freezeTime,
  page,
  time,
  YILMAZ,
} from '../../test/appointments';
import { findToast, renderRoute } from '../../test/render';
import { activeSession, apiError, stubSession } from '../../test/session';

// Now: Friday 13 November 2026, 10:00 Berlin; the shown week is 9-15 November.
const PATIENT_APPOINTMENT = appointment({
  id: '00000000-0000-4000-8000-0000000000b1',
  startsAt: '2026-11-13T13:00:00.000Z',
  patient: {
    id: '00000000-0000-4000-8000-0000000000c1',
    deleted: false,
    email: 'erika@example.test',
    displayName: 'Erika Mustermann',
  },
});
const GUEST_APPOINTMENT = appointment({
  id: '00000000-0000-4000-8000-0000000000b2',
  startsAt: '2026-11-14T08:00:00.000Z',
  doctor: YILMAZ,
  bookedBy: 'PRACTICE',
  guest: { name: 'Max Gast', phone: '+491701234567' },
});
const STARTED = appointment({
  id: '00000000-0000-4000-8000-0000000000b3',
  startsAt: '2026-11-13T08:45:00.000Z',
  patient: { id: '00000000-0000-4000-8000-0000000000c2', deleted: true },
});
const CANCELLED = appointment({
  id: '00000000-0000-4000-8000-0000000000b4',
  startsAt: '2026-11-12T08:00:00.000Z',
  status: 'CANCELLED',
  cancelledBy: 'PRACTICE',
});

const TIMES: AvailableTime[] = [time(BERGER, '2026-11-13T13:15:00Z')];

type Setup = {
  role?: Role;
  appointments?: Appointment[];
  book?: () => Response;
  cancel?: () => Response;
};

function setup(path: string, options: Setup = {}) {
  const { role = 'STAFF', book, cancel } = options;
  let appointments = options.appointments ?? [
    PATIENT_APPOINTMENT,
    GUEST_APPOINTMENT,
    STARTED,
    CANCELLED,
  ];
  const lists: URLSearchParams[] = [];
  const bookings: unknown[] = [];
  const moves: unknown[] = [];
  const cancelled: string[] = [];
  const cancelHandlers = Object.fromEntries(
    appointments.map((a) => [
      `POST /api/v1/appointments/${a.id}/cancel`,
      () => {
        cancelled.push(a.id);
        if (cancel) return cancel();
        const result = { ...a, status: 'CANCELLED' as const, cancelledBy: 'PRACTICE' as const };
        appointments = appointments.map((b) => (b.id === a.id ? result : b));
        return Response.json(result);
      },
    ]),
  );
  const fetchMock = stubSession(activeSession(role), {
    ...baseHandlers,
    ...cancelHandlers,
    'GET /api/v1/availability': availabilityHandler(TIMES),
    'GET /api/v1/appointments': (request) => {
      const query = new URL(request.url).searchParams;
      lists.push(query);
      const status = query.get('status');
      const doctorId = query.get('doctorId');
      const from = query.get('from');
      const to = query.get('to');
      return page(
        appointments.filter(
          (a) =>
            (!status || a.status === status) &&
            (!doctorId || a.doctor.id === doctorId) &&
            (!from || a.startsAt >= from) &&
            (!to || a.startsAt < to),
        ),
        request,
      );
    },
    'POST /api/v1/appointments': async (request) => {
      const body = await request.json();
      bookings.push(body);
      if (book) return book();
      return Response.json(
        appointment({
          id: '00000000-0000-4000-8000-0000000000b9',
          startsAt: body.startsAt,
          reason: body.reason,
          bookedBy: 'PRACTICE',
          guest: body.guest,
          patient: body.patientEmail
            ? {
                id: '00000000-0000-4000-8000-0000000000c3',
                deleted: false,
                email: body.patientEmail,
              }
            : undefined,
        }),
        { status: 201 },
      );
    },
    [`POST /api/v1/appointments/${PATIENT_APPOINTMENT.id}/reschedule`]: async (request) => {
      const body = await request.json();
      moves.push(body);
      return Response.json({ ...PATIENT_APPOINTMENT, startsAt: body.startsAt });
    },
  });
  const router = renderRoute(path);
  return { router, lists, bookings, moves, cancelled, fetchMock };
}

const user = () => userEvent.setup();

async function openTime(name: string | RegExp) {
  await user().click(await screen.findByRole('button', { name }));
  return screen.findByRole('dialog');
}

describe('staff appointment list', () => {
  beforeEach(() => freezeTime());

  it('lists the booked appointments of the week with the patient or the guest', async () => {
    const { lists } = setup('/staff/appointments');

    expect(await screen.findByRole('heading', { level: 1, name: 'Termine' })).toBeVisible();
    expect(await screen.findByText('Erika Mustermann')).toBeVisible();
    expect(screen.getByText('erika@example.test')).toBeVisible();
    expect(screen.getByText('Max Gast (Gast)')).toBeVisible();
    expect(screen.getByText(/\+491701234567/)).toBeVisible();
    expect(screen.getByText('Gelöschtes Patientenkonto')).toBeVisible();
    expect(screen.queryByText(/Abgesagt/)).not.toBeInTheDocument();

    // Monday to Monday in practice time (CET = UTC+1), booked only, every doctor.
    const [query] = lists;
    expect(query?.get('from')).toBe('2026-11-08T23:00:00.000Z');
    expect(query?.get('to')).toBe('2026-11-15T23:00:00.000Z');
    expect(query?.get('status')).toBe('BOOKED');
    expect(query?.has('doctorId')).toBe(false);
  });

  it('offers cancel and reschedule only before the start', async () => {
    setup('/staff/appointments');
    const started = (await screen.findByText('Gelöschtes Patientenkonto')).closest(
      '.appointment-card',
    ) as HTMLElement;
    expect(within(started).queryByRole('button', { name: 'Absagen' })).toBeNull();

    const open = screen.getByText('Erika Mustermann').closest('.appointment-card') as HTMLElement;
    expect(within(open).getByRole('button', { name: 'Absagen' })).toBeVisible();
    expect(within(open).getByRole('link', { name: 'Verschieben' })).toHaveAttribute(
      'href',
      `/staff/appointments/${PATIENT_APPOINTMENT.id}/reschedule`,
    );
  });

  it('filters by doctor and shows cancelled appointments on request', async () => {
    const { router, lists } = setup('/staff/appointments');
    await user().click(await screen.findByRole('combobox', { name: 'Ärztin/Arzt' }));
    await user().click(await screen.findByRole('option', { name: 'Dr. Mehmet Yilmaz' }));
    await waitFor(() => expect(lists.at(-1)?.get('doctorId')).toBe(YILMAZ.id));
    expect(router.state.location.search).toBe(`?doctor=${YILMAZ.id}`);

    await user().click(screen.getByRole('combobox', { name: 'Status' }));
    await user().click(await screen.findByRole('option', { name: 'Auch abgesagte' }));
    await waitFor(() => expect(lists.at(-1)?.has('status')).toBe(false));
  });

  it('moves between weeks', async () => {
    const { lists } = setup('/staff/appointments');
    await user().click(await screen.findByRole('button', { name: 'Nächste Woche' }));
    await waitFor(() => expect(lists.at(-1)?.get('from')).toBe('2026-11-15T23:00:00.000Z'));
    expect(await screen.findByText(/keine Termine/)).toBeVisible();
    expect(screen.getByRole('button', { name: 'Diese Woche' })).toBeVisible();
  });

  it('cancels an appointment after a confirmation', async () => {
    const { cancelled } = setup('/staff/appointments');
    const card = (await screen.findByText('Max Gast (Gast)')).closest(
      '.appointment-card',
    ) as HTMLElement;
    await user().click(within(card).getByRole('button', { name: 'Absagen' }));
    const dialog = await screen.findByRole('alertdialog');
    expect(dialog).toHaveTextContent('für Max Gast (Gast)');

    await user().click(within(dialog).getByRole('button', { name: 'Termin absagen' }));

    expect(await findToast()).toHaveTextContent('wurde abgesagt');
    expect(cancelled).toEqual([GUEST_APPOINTMENT.id]);
    await waitFor(() => expect(screen.queryByText('Max Gast (Gast)')).not.toBeInTheDocument());
  });

  it('explains why an appointment can no longer be cancelled', async () => {
    setup('/staff/appointments', { cancel: () => apiError('APPOINTMENT_NOT_CANCELLABLE', 409) });
    const card = (await screen.findByText('Erika Mustermann')).closest(
      '.appointment-card',
    ) as HTMLElement;
    await user().click(within(card).getByRole('button', { name: 'Absagen' }));
    const dialog = await screen.findByRole('alertdialog');
    await user().click(within(dialog).getByRole('button', { name: 'Termin absagen' }));

    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'nur bis zum Beginn absagen',
    );
    expect(screen.queryByText('Server text.')).not.toBeInTheDocument();
  });

  it('shows the booking button to staff but not to doctors', async () => {
    setup('/staff/appointments', { role: 'DOCTOR' });
    expect(await screen.findByText('Erika Mustermann')).toBeVisible();
    expect(screen.queryByRole('link', { name: 'Termin buchen' })).toBeNull();
  });

  it.each(['PATIENT', 'ADMIN'] as const)(
    'sends %s away before any appointment is loaded',
    async (role) => {
      const { router, fetchMock } = setup('/staff/appointments', { role });
      await waitFor(() => expect(router.state.location.pathname).not.toBe('/staff/appointments'));
      const paths = fetchMock.mock.calls.map(([request]) => new URL(request.url).pathname);
      expect(paths).not.toContain('/api/v1/appointments');
    },
  );
});

describe('staff booking', () => {
  beforeEach(() => freezeTime());

  it('books for an existing patient by e-mail', async () => {
    const { bookings } = setup('/staff/appointments/book');
    const dialog = await openTime('14:15 Uhr, Dr. Anna Berger');

    await user().type(
      within(dialog).getByLabelText('E-Mail-Adresse des Patientenkontos'),
      ' erika@example.test ',
    );
    await user().click(within(dialog).getByRole('radio', { name: 'Impfung' }));
    await user().click(within(dialog).getByRole('button', { name: 'Termin buchen' }));

    expect(await screen.findByRole('heading', { name: 'Termin gebucht' })).toBeVisible();
    expect(bookings).toEqual([
      {
        doctorId: BERGER.id,
        startsAt: '2026-11-13T13:15:00.000Z',
        reason: 'VACCINATION',
        patientEmail: 'erika@example.test',
      },
    ]);
    expect(screen.getByRole('link', { name: 'Zur Terminliste' })).toHaveAttribute(
      'href',
      '/staff/appointments?week=2026-11-09',
    );
  });

  it('books for a guest with name and phone', async () => {
    const { bookings } = setup('/staff/appointments/book');
    const dialog = await openTime('14:15 Uhr, Dr. Anna Berger');

    await user().click(within(dialog).getByRole('radio', { name: 'Gast ohne Konto' }));
    await user().type(within(dialog).getByLabelText('Name'), 'Max Gast');
    await user().type(within(dialog).getByLabelText('Telefonnummer'), '+49 170 123-4567');
    await user().click(within(dialog).getByRole('radio', { name: 'Rezept' }));
    await user().click(within(dialog).getByRole('button', { name: 'Termin buchen' }));

    expect(await screen.findByRole('heading', { name: 'Termin gebucht' })).toBeVisible();
    expect(screen.getByRole('status')).toHaveTextContent('für Max Gast (Gast)');
    expect(bookings).toEqual([
      {
        doctorId: BERGER.id,
        startsAt: '2026-11-13T13:15:00.000Z',
        reason: 'PRESCRIPTION',
        guest: { name: 'Max Gast', phone: '+491701234567' },
      },
    ]);
  });

  it('checks the fields before sending anything', async () => {
    const { bookings } = setup('/staff/appointments/book');
    const dialog = await openTime('14:15 Uhr, Dr. Anna Berger');
    await user().click(within(dialog).getByRole('radio', { name: 'Gast ohne Konto' }));
    await user().type(within(dialog).getByLabelText('Name'), 'Max Gast');
    await user().type(within(dialog).getByLabelText('Telefonnummer'), '0170 1234567');
    await user().click(within(dialog).getByRole('button', { name: 'Termin buchen' }));

    expect(await within(dialog).findByText(/internationalen Format/)).toBeVisible();
    expect(within(dialog).getByText('Bitte wählen Sie den Grund des Termins.')).toBeVisible();
    expect(within(dialog).getByLabelText('Telefonnummer')).toHaveFocus();
    expect(bookings).toEqual([]);
  });

  it('explains an unknown patient e-mail', async () => {
    setup('/staff/appointments/book', { book: () => apiError('NOT_FOUND', 404) });
    const dialog = await openTime('14:15 Uhr, Dr. Anna Berger');
    await user().type(
      within(dialog).getByLabelText('E-Mail-Adresse des Patientenkontos'),
      'nobody@example.test',
    );
    await user().click(within(dialog).getByRole('radio', { name: 'Rezept' }));
    await user().click(within(dialog).getByRole('button', { name: 'Termin buchen' }));

    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'kein aktives Patientenkonto',
    );
  });

  it.each(['TIME_ALREADY_BOOKED', 'TIME_NOT_AVAILABLE'])(
    'explains a taken time (%s) instead of a server error',
    async (code) => {
      setup('/staff/appointments/book', { book: () => apiError(code, 409) });
      const dialog = await openTime('14:15 Uhr, Dr. Anna Berger');
      await user().type(
        within(dialog).getByLabelText('E-Mail-Adresse des Patientenkontos'),
        'erika@example.test',
      );
      await user().click(within(dialog).getByRole('radio', { name: 'Rezept' }));
      await user().click(within(dialog).getByRole('button', { name: 'Termin buchen' }));

      expect(await within(dialog).findByRole('alert')).toHaveTextContent(
        /gerade vergeben|nicht mehr frei/,
      );
      expect(within(dialog).getByRole('button', { name: 'Andere Uhrzeit wählen' })).toBeVisible();
      expect(screen.queryByText('Server text.')).not.toBeInTheDocument();
    },
  );

  it('is for staff only', async () => {
    const { router } = setup('/staff/appointments/book', { role: 'DOCTOR' });
    await waitFor(() => expect(router.state.location.pathname).toBe('/staff'));
  });
});

describe('staff rescheduling', () => {
  beforeEach(() => freezeTime());

  it('moves an appointment and returns to the list of its new week', async () => {
    const { router, moves } = setup(`/staff/appointments/${PATIENT_APPOINTMENT.id}/reschedule`);
    expect(await screen.findByText(/Termin von Erika Mustermann/)).toBeVisible();
    const dialog = await openTime('14:15 Uhr');
    expect(within(dialog).getByText('Erika Mustermann')).toBeVisible();

    await user().click(within(dialog).getByRole('button', { name: 'Termin verschieben' }));
    expect(await screen.findByRole('heading', { name: 'Termin verschoben' })).toBeVisible();
    expect(moves).toEqual([{ startsAt: '2026-11-13T13:15:00.000Z', doctorId: BERGER.id }]);

    await user().keyboard('{Escape}');
    await waitFor(() => expect(router.state.location.pathname).toBe('/staff/appointments'));
    expect(router.state.location.search).toBe('?week=2026-11-09');
  });

  it('says so when the appointment cannot be moved', async () => {
    setup(`/staff/appointments/${STARTED.id}/reschedule`);
    expect(
      await screen.findByText(/nicht gefunden, ist abgesagt oder hat bereits begonnen/),
    ).toBeVisible();
  });
});
