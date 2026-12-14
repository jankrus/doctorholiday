import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it } from 'vitest';
import type { Role } from '../../api/client';
import { baseHandlers, BERGER, freezeTime, YILMAZ } from '../../test/appointments';
import { findToast, renderRoute } from '../../test/render';
import { activeSession, apiError, stubSession } from '../../test/session';
import type { Absence, DoctorSchedule } from '../../staff/schedule';

const MONDAY_MORNING = { weekday: 1, startTime: '08:00', endTime: '12:00' };
const ABSENCE: Absence = {
  id: '00000000-0000-4000-8000-0000000000b1',
  doctor: BERGER,
  startsAt: '2026-11-15T23:00:00.000Z',
  endsAt: '2026-11-17T23:00:00.000Z',
};

function schedule(doctor = BERGER, overrides: Partial<DoctorSchedule> = {}): DoctorSchedule {
  return { doctor, workingHours: [MONDAY_MORNING], absences: [ABSENCE], ...overrides };
}

type Setup = {
  role?: Role;
  schedules?: Record<string, DoctorSchedule>;
  save?: (request: Request) => Response | Promise<Response>;
  create?: (request: Request) => Response | Promise<Response>;
};

function setup(path = '/staff', { role = 'STAFF', schedules, save, create }: Setup = {}) {
  const requested: string[] = [];
  const saved: unknown[] = [];
  const created: unknown[] = [];
  const removed: string[] = [];
  const all = schedules ?? {
    [BERGER.id]: schedule(BERGER),
    [YILMAZ.id]: schedule(YILMAZ, { absences: [] }),
  };
  const session = activeSession(role);
  // A doctor's session is the doctor of the list.
  if (role === 'DOCTOR' && session.user) session.user.id = BERGER.id;
  const handlers: Parameters<typeof stubSession>[1] = { ...baseHandlers };
  for (const [id, value] of Object.entries(all)) {
    handlers[`GET /api/v1/doctors/${id}/schedule`] = () => {
      requested.push(id);
      return Response.json(value);
    };
    handlers[`PUT /api/v1/doctors/${id}/working-hours`] = async (request) => {
      saved.push({ id, ...(await request.clone().json()) });
      return save ? save(request) : Response.json(value);
    };
  }
  handlers['POST /api/v1/absences'] = async (request) => {
    created.push(await request.clone().json());
    return create
      ? create(request)
      : Response.json({ ...ABSENCE, id: '00000000-0000-4000-8000-0000000000b2' }, { status: 201 });
  };
  handlers[`DELETE /api/v1/absences/${ABSENCE.id}`] = () => {
    removed.push(ABSENCE.id);
    return new Response(null, { status: 204 });
  };
  stubSession(session, handlers);
  const router = renderRoute(path);
  return { router, requested, saved, created, removed };
}

const user = () => userEvent.setup();
const hours = (label: string) => screen.getByLabelText(label) as HTMLInputElement;

describe('StaffPage', () => {
  beforeEach(() => freezeTime());

  it('shows the working hours and absences of the first doctor to staff', async () => {
    const { requested } = setup();

    expect(
      await screen.findByRole('heading', { name: BERGER.displayName, level: 2 }),
    ).toBeVisible();
    expect(hours('Montag, Zeitraum 1, Beginn')).toHaveValue('08:00');
    expect(hours('Montag, Zeitraum 1, Ende')).toHaveValue('12:00');
    const tuesday = screen.getByRole('group', { name: 'Dienstag' });
    expect(within(tuesday).getByText('Keine Arbeitszeit')).toBeVisible();
    expect(
      screen.getByText('Montag, 16. November 2026 bis Dienstag, 17. November 2026'),
    ).toBeVisible();
    expect(requested).toEqual([BERGER.id]);
  });

  it('lets staff choose another doctor', async () => {
    const { router, requested } = setup();
    await user().click(await screen.findByRole('combobox', { name: 'Ärztin oder Arzt' }));
    await user().click(await screen.findByRole('option', { name: YILMAZ.displayName }));

    await waitFor(() => expect(router.state.location.search).toBe(`?doctor=${YILMAZ.id}`));
    expect(
      await screen.findByRole('heading', { name: YILMAZ.displayName, level: 2 }),
    ).toBeVisible();
    expect(requested.at(-1)).toBe(YILMAZ.id);
    expect(screen.getByText('Keine anstehenden Abwesenheiten.')).toBeVisible();
  });

  it('ignores a doctor in the query string that does not exist', async () => {
    setup('/staff?doctor=<script>');
    expect(
      await screen.findByRole('heading', { name: BERGER.displayName, level: 2 }),
    ).toBeVisible();
    expect(screen.getByText(/Diese Auswahl gibt es nicht/)).toBeVisible();
  });

  it('shows a doctor only their own plan and no choice', async () => {
    const { requested } = setup('/staff', { role: 'DOCTOR' });

    expect(
      await screen.findByRole('heading', { name: BERGER.displayName, level: 2 }),
    ).toBeVisible();
    expect(screen.getByText('Ihr Plan')).toBeVisible();
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
    expect(requested).toEqual([BERGER.id]);
  });

  it('saves new working hours as one sorted list', async () => {
    const { saved } = setup();
    await user().click(
      await screen.findByRole('button', { name: 'Dienstag: Zeitraum hinzufügen' }),
    );
    fireEvent.change(hours('Dienstag, Zeitraum 1, Beginn'), { target: { value: '09:30' } });
    await user().click(screen.getByRole('button', { name: 'Arbeitszeiten speichern' }));

    await waitFor(() => expect(saved).toHaveLength(1));
    expect(saved[0]).toEqual({
      id: BERGER.id,
      entries: [
        { weekday: 1, startTime: '08:00', endTime: '12:00' },
        { weekday: 2, startTime: '09:30', endTime: '12:00' },
      ],
    });
    expect(await findToast()).toHaveTextContent('Die Arbeitszeiten wurden gespeichert.');
  });

  it('removes a range and can save an empty plan', async () => {
    const { saved } = setup();
    await user().click(await screen.findByRole('button', { name: 'Montag, Zeitraum 1 entfernen' }));
    await user().click(screen.getByRole('button', { name: 'Arbeitszeiten speichern' }));

    await waitFor(() => expect(saved).toHaveLength(1));
    expect(saved[0]).toEqual({ id: BERGER.id, entries: [] });
  });

  it('adds the next range after the one that is there', async () => {
    setup();
    await user().click(await screen.findByRole('button', { name: 'Montag: Zeitraum hinzufügen' }));

    expect(hours('Montag, Zeitraum 2, Beginn')).toHaveValue('12:00');
    expect(hours('Montag, Zeitraum 2, Ende')).toHaveValue('17:00');
  });

  it('does not send hours with an end before the start and says why', async () => {
    const { saved } = setup();
    await screen.findByRole('heading', { name: BERGER.displayName, level: 2 });
    fireEvent.change(hours('Montag, Zeitraum 1, Ende'), { target: { value: '07:00' } });
    await user().click(screen.getByRole('button', { name: 'Arbeitszeiten speichern' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Das Ende muss nach dem Beginn liegen.',
    );
    expect(hours('Montag, Zeitraum 1, Ende')).toBeInvalid();
    expect(saved).toHaveLength(0);
  });

  it('does not send overlapping ranges', async () => {
    const { saved } = setup();
    await user().click(await screen.findByRole('button', { name: 'Montag: Zeitraum hinzufügen' }));
    fireEvent.change(hours('Montag, Zeitraum 2, Beginn'), { target: { value: '10:00' } });
    await user().click(screen.getByRole('button', { name: 'Arbeitszeiten speichern' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('überschneidet sich');
    expect(saved).toHaveLength(0);
  });

  it('allows at most five ranges per weekday', async () => {
    setup();
    const add = await screen.findByRole('button', { name: 'Montag: Zeitraum hinzufügen' });
    for (let i = 0; i < 4; i++) await user().click(add);

    expect(hours('Montag, Zeitraum 5, Beginn')).toBeVisible();
    expect(add).toBeDisabled();
  });

  it('shows a fixed text when the server reports an overlap', async () => {
    setup('/staff', { save: () => apiError('WORKING_HOURS_OVERLAP', 409) });
    await user().click(await screen.findByRole('button', { name: 'Arbeitszeiten speichern' }));

    expect(await findToast()).toHaveTextContent(
      'Die Zeiten überschneiden sich an einem Wochentag.',
    );
    expect(screen.queryByText('Server text.')).not.toBeInTheDocument();
  });

  it('creates an absence from the first to the last day', async () => {
    const { created } = setup();
    await screen.findByRole('heading', { name: BERGER.displayName, level: 2 });
    fireEvent.change(screen.getByLabelText('Erster Tag'), { target: { value: '2026-12-01' } });
    fireEvent.change(screen.getByLabelText('Letzter Tag'), { target: { value: '2026-12-03' } });
    await user().click(screen.getByRole('button', { name: 'Abwesenheit eintragen' }));

    await waitFor(() => expect(created).toHaveLength(1));
    expect(created[0]).toEqual({
      doctorId: BERGER.id,
      startsAt: '2026-11-30T23:00:00.000Z',
      endsAt: '2026-12-03T23:00:00.000Z',
    });
    expect(await findToast()).toHaveTextContent('Die Abwesenheit wurde eingetragen.');
    await waitFor(() => expect(screen.getByLabelText('Erster Tag')).toHaveValue(''));
  });

  it('does not send an absence whose last day is before the first', async () => {
    const { created } = setup();
    await screen.findByRole('heading', { name: BERGER.displayName, level: 2 });
    fireEvent.change(screen.getByLabelText('Erster Tag'), { target: { value: '2026-12-03' } });
    fireEvent.change(screen.getByLabelText('Letzter Tag'), { target: { value: '2026-12-01' } });
    await user().click(screen.getByRole('button', { name: 'Abwesenheit eintragen' }));

    expect(
      await screen.findByText('Der letzte Tag darf nicht vor dem ersten Tag liegen.'),
    ).toBeVisible();
    expect(created).toHaveLength(0);
  });

  it('explains that booked appointments block an absence', async () => {
    setup('/staff', { create: () => apiError('ABSENCE_HAS_APPOINTMENTS', 409) });
    await screen.findByRole('heading', { name: BERGER.displayName, level: 2 });
    fireEvent.change(screen.getByLabelText('Erster Tag'), { target: { value: '2026-12-01' } });
    fireEvent.change(screen.getByLabelText('Letzter Tag'), { target: { value: '2026-12-01' } });
    await user().click(screen.getByRole('button', { name: 'Abwesenheit eintragen' }));

    expect(await findToast()).toHaveTextContent('In diesem Zeitraum gibt es gebuchte Termine.');
  });

  it('removes an absence', async () => {
    const { removed } = setup();
    await user().click(
      await screen.findByRole('button', {
        name: 'Abwesenheit Montag, 16. November 2026 bis Dienstag, 17. November 2026 entfernen',
      }),
    );

    await waitFor(() => expect(removed).toEqual([ABSENCE.id]));
    expect(await findToast()).toHaveTextContent('Die Abwesenheit wurde entfernt.');
  });

  it('tells staff when there is no doctor yet', async () => {
    stubSession(activeSession('STAFF'), {
      ...baseHandlers,
      'GET /api/v1/doctors': () => Response.json({ items: [], total: 0, limit: 100, offset: 0 }),
    });
    renderRoute('/staff');

    expect(await screen.findByText(/Es gibt noch keine Ärztinnen oder Ärzte/)).toBeVisible();
    expect(
      screen.queryByRole('button', { name: 'Arbeitszeiten speichern' }),
    ).not.toBeInTheDocument();
  });

  it('shows a generic message when the doctors cannot be loaded', async () => {
    stubSession(activeSession('STAFF'), {
      ...baseHandlers,
      'GET /api/v1/doctors': () => apiError('INTERNAL_ERROR', 500),
    });
    renderRoute('/staff');

    expect(
      await screen.findByText('Etwas ist schiefgelaufen. Bitte versuchen Sie es erneut.'),
    ).toBeVisible();
    expect(screen.queryByText('Server text.')).not.toBeInTheDocument();
  });

  it('keeps a patient away and asks for nothing', async () => {
    const { router, requested } = setup('/staff', { role: 'PATIENT' });

    await waitFor(() => expect(router.state.location.pathname).toBe('/appointments'));
    expect(requested).toHaveLength(0);
  });
});
