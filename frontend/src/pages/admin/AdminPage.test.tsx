import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { Role } from '../../api/client';
import type { User } from '../../admin/users';
import { findToast, renderRoute } from '../../test/render';
import { activeSession, apiError, stubSession } from '../../test/session';
import { freezeTime } from '../../test/appointments';

const user = (id: string, role: Role, name: string | undefined, isActive = true): User => ({
  id: `00000000-0000-4000-8000-${id.padStart(12, '0')}`,
  email: `${id}@example.test`,
  ...(name ? { displayName: name } : {}),
  role,
  isActive,
  mfaEnabled: role !== 'PATIENT',
  createdAt: '2026-10-01T08:00:00.000Z',
});

// The button is switched on with the backend (#61, src/features.ts).
vi.mock('../../features', () => ({ PASSWORD_RESET_ENABLED: true }));

const ME = user('1', 'ADMIN', 'Praxis Administration');
const STAFF = user('11', 'STAFF', 'Sabine Wagner');
const DOCTOR = user('12', 'DOCTOR', 'Dr. Anna Berger');
const OFF = user('13', 'DOCTOR', 'Dr. Mehmet Yilmaz', false);
const PATIENT = user('101', 'PATIENT', 'Erika Mustermann');
const NO_NAME = user('102', 'PATIENT', undefined);
const ALL = [ME, STAFF, DOCTOR, OFF, PATIENT, NO_NAME];

const TOKEN = 'A'.repeat(43);
const RESET_CODE = 'k7m2q-x4p5d';

type Call = { method: string; path: string; body?: unknown };

type Setup = {
  role?: Role;
  users?: User[];
  total?: number;
  list?: () => Response;
  answers?: Record<string, () => Response>;
  /** Holds the answer to the reset code request back until it is released. */
  gate?: Promise<void>;
};

function setup(
  path = '/admin',
  { role = 'ADMIN', users = ALL, total, list, answers, gate }: Setup = {},
) {
  const queries: URLSearchParams[] = [];
  const calls: Call[] = [];
  const handlers: Parameters<typeof stubSession>[1] = {
    'GET /api/v1/users': (request) => {
      queries.push(new URL(request.url).searchParams);
      return list
        ? list()
        : Response.json({ items: users, total: total ?? users.length, limit: 20, offset: 0 });
    },
    'POST /api/v1/users/password-reset-codes': async (request) => {
      calls.push({
        method: 'POST',
        path: 'password-reset-codes',
        body: await request.clone().json(),
      });
      await gate;
      return (
        answers?.resetCode?.() ??
        Response.json({ code: RESET_CODE, expiresAt: '2026-11-13T09:15:00.000Z' }, { status: 201 })
      );
    },
    'POST /api/v1/users/invitations': async (request) => {
      const body = await request.clone().json();
      calls.push({ method: 'POST', path: 'invitations', body });
      return (
        answers?.invite?.() ??
        Response.json(
          {
            id: '00000000-0000-4000-8000-0000000000f1',
            email: body.email,
            role: body.role,
            token: TOKEN,
            expiresAt: '2026-11-16T09:00:00.000Z',
          },
          { status: 201 },
        )
      );
    },
  };
  for (const account of ALL) {
    handlers[`PATCH /api/v1/users/${account.id}/role`] = async (request) => {
      calls.push({
        method: 'PATCH',
        path: `${account.email}/role`,
        body: await request.clone().json(),
      });
      return answers?.[`role:${account.id}`]?.() ?? Response.json({ ...account, role: 'ADMIN' });
    };
    handlers[`POST /api/v1/users/${account.id}/mfa/reset`] = () => {
      calls.push({ method: 'POST', path: `${account.email}/mfa/reset` });
      return answers?.[`mfaReset:${account.id}`]?.() ?? new Response(null, { status: 204 });
    };
    for (const action of ['deactivate', 'reactivate']) {
      handlers[`POST /api/v1/users/${account.id}/${action}`] = () => {
        calls.push({ method: 'POST', path: `${account.email}/${action}` });
        return answers?.[`${action}:${account.id}`]?.() ?? Response.json(account);
      };
    }
  }
  const session = activeSession(role);
  stubSession(session, handlers);
  const router = renderRoute(path);
  return { router, queries, calls };
}

const typing = () => userEvent.setup();
const card = (name: string) => screen.getByText(name).closest('li') as HTMLElement;

describe('AdminPage', () => {
  beforeEach(() => freezeTime());

  it('lists the accounts with role and status', async () => {
    setup();

    expect(await screen.findByText('Konten 1 bis 6 von 6')).toBeVisible();
    expect(within(card('Sabine Wagner')).getByText('Praxisteam')).toBeVisible();
    expect(within(card('Dr. Anna Berger')).getByText('Ärztin oder Arzt')).toBeVisible();
    expect(within(card('Erika Mustermann')).getByText('Patientenkonto')).toBeVisible();
    expect(within(card('Dr. Mehmet Yilmaz')).getByText('Deaktiviert')).toBeVisible();
    // An account without a name shows its address.
    expect(within(card(NO_NAME.email)).getByText('Patientenkonto')).toBeVisible();
  });

  it('marks the own account', async () => {
    setup();
    await screen.findByText('Konten 1 bis 6 von 6');

    expect(within(card('Praxis Administration')).getByText('Sie')).toBeVisible();
    expect(within(card('Sabine Wagner')).queryByText('Sie')).not.toBeInTheDocument();
  });

  it('links each account to its log entries', async () => {
    setup();
    await screen.findByText('Konten 1 bis 6 von 6');

    expect(screen.getByRole('link', { name: 'Protokoll: Sabine Wagner' })).toHaveAttribute(
      'href',
      `/admin/audit?actor=${STAFF.id}`,
    );
  });

  it('offers deactivation for active accounts and reactivation for deactivated ones', async () => {
    setup();
    await screen.findByText('Konten 1 bis 6 von 6');

    expect(
      within(card('Sabine Wagner')).getByRole('button', { name: /Deaktivieren/ }),
    ).toBeVisible();
    const off = card('Dr. Mehmet Yilmaz');
    expect(within(off).getByRole('button', { name: /Aktivieren/ })).toBeVisible();
    expect(within(off).queryByRole('button', { name: /Rolle ändern/ })).not.toBeInTheDocument();
  });

  it('filters by role and status through the query string', async () => {
    const { router, queries } = setup();
    await screen.findByText('Konten 1 bis 6 von 6');

    await typing().click(screen.getByRole('combobox', { name: 'Rolle filtern' }));
    await typing().click(await screen.findByRole('option', { name: 'Ärztin oder Arzt' }));
    await waitFor(() => expect(router.state.location.search).toBe('?role=DOCTOR'));
    await waitFor(() => expect(queries.at(-1)?.get('role')).toBe('DOCTOR'));

    await typing().click(screen.getByRole('combobox', { name: 'Status filtern' }));
    await typing().click(await screen.findByRole('option', { name: 'Deaktiviert' }));
    await waitFor(() => expect(queries.at(-1)?.get('isActive')).toBe('false'));
    expect(queries.at(-1)?.get('role')).toBe('DOCTOR');
    expect(queries.at(-1)?.get('offset')).toBe('0');
  });

  it('ignores an unknown filter in the query string', async () => {
    const { queries } = setup('/admin?role=SUPERUSER&status=<x>&offset=-3');
    await screen.findByText('Konten 1 bis 6 von 6');

    expect(queries[0]?.get('role')).toBeNull();
    expect(queries[0]?.get('isActive')).toBeNull();
    expect(queries[0]?.get('offset')).toBe('0');
  });

  it('pages through the accounts', async () => {
    const { queries } = setup('/admin', { total: 45 });
    expect(await screen.findByText('Konten 1 bis 6 von 45')).toBeVisible();
    expect(screen.getByRole('button', { name: 'Zurück' })).toBeDisabled();

    await typing().click(screen.getByRole('button', { name: 'Weiter' }));
    await waitFor(() => expect(queries.at(-1)?.get('offset')).toBe('20'));
    expect(queries.at(-1)?.get('limit')).toBe('20');
  });

  it('tells when no account matches', async () => {
    setup('/admin', { users: [] });
    expect(await screen.findByText('Keine Konten mit dieser Auswahl.')).toBeVisible();
  });

  it('shows a generic message when the accounts cannot be loaded', async () => {
    setup('/admin', { list: () => apiError('INTERNAL_ERROR', 500) });

    expect(
      await screen.findByText('Etwas ist schiefgelaufen. Bitte versuchen Sie es erneut.'),
    ).toBeVisible();
    expect(screen.queryByText('Server text.')).not.toBeInTheDocument();
  });

  it.each(['PATIENT', 'STAFF', 'DOCTOR'] as const)(
    'keeps the role %s away and asks for nothing',
    async (role) => {
      const { router, queries } = setup('/admin', { role });

      await waitFor(() => expect(router.state.location.pathname).not.toBe('/admin'));
      expect(queries).toHaveLength(0);
    },
  );

  describe('invitation', () => {
    const fill = async (name: string, email: string) => {
      await screen.findByText('Konten 1 bis 6 von 6');
      fireEvent.change(screen.getByLabelText('Name'), { target: { value: name } });
      fireEvent.change(screen.getByLabelText('E-Mail-Adresse'), { target: { value: email } });
    };
    const send = () => typing().click(screen.getByRole('button', { name: 'Einladung erstellen' }));

    it('sends the invitation and shows the one-time token', async () => {
      const { calls, router } = setup();
      await fill('  Dr. Neu ', ' neu@example.test ');
      await send();

      expect(await screen.findByTestId('invitation-token')).toHaveTextContent(TOKEN);
      expect(calls).toEqual([
        {
          method: 'POST',
          path: 'invitations',
          body: { email: 'neu@example.test', displayName: 'Dr. Neu', role: 'DOCTOR' },
        },
      ]);
      expect(screen.getByText(/nur jetzt angezeigt und danach nicht noch einmal/)).toBeVisible();
      expect(screen.getByText(/nichts per E-Mail/)).toBeVisible();
      expect(screen.getByRole('button', { name: 'Token kopieren' })).toBeVisible();
      // The token is never put into the address bar.
      expect(router.state.location.search).toBe('');
      expect(router.state.location.pathname).toBe('/admin');
    });

    it('clears the fields after a sent invitation', async () => {
      setup();
      await fill('Dr. Neu', 'neu@example.test');
      await send();
      await screen.findByTestId('invitation-token');

      expect(screen.getByLabelText('Name')).toHaveValue('');
      expect(screen.getByLabelText('E-Mail-Adresse')).toHaveValue('');
    });

    it('lets the admin choose another role', async () => {
      const { calls } = setup();
      await fill('Neu', 'neu@example.test');
      await typing().click(screen.getByRole('combobox', { name: 'Rolle' }));
      await typing().click(await screen.findByRole('option', { name: 'Praxisteam' }));
      await send();

      await waitFor(() => expect(calls).toHaveLength(1));
      expect(calls[0]?.body).toMatchObject({ role: 'STAFF' });
      // A patient account is never offered.
      await typing().click(screen.getByRole('combobox', { name: 'Rolle' }));
      expect(screen.queryByRole('option', { name: 'Patientenkonto' })).not.toBeInTheDocument();
    });

    it('hides the token on request', async () => {
      setup();
      await fill('Neu', 'neu@example.test');
      await send();
      await screen.findByTestId('invitation-token');
      await typing().click(screen.getByRole('button', { name: 'Token ausblenden' }));

      expect(screen.queryByTestId('invitation-token')).not.toBeInTheDocument();
      expect(screen.queryByText(TOKEN)).not.toBeInTheDocument();
    });

    it('does not keep the token once the admin moves on', async () => {
      setup();
      await fill('Neu', 'neu@example.test');
      await send();
      await screen.findByTestId('invitation-token');
      await typing().click(screen.getByRole('combobox', { name: 'Status filtern' }));
      await typing().click(await screen.findByRole('option', { name: 'Aktiv' }));

      await waitFor(() => expect(screen.queryByTestId('invitation-token')).not.toBeInTheDocument());
    });

    it('does not send an incomplete invitation and says what is missing', async () => {
      const { calls } = setup();
      await screen.findByText('Konten 1 bis 6 von 6');
      await send();

      expect(await screen.findByText('Bitte geben Sie den Namen ein.')).toBeVisible();
      expect(screen.getByText('Bitte geben Sie eine E-Mail-Adresse ein.')).toBeVisible();
      expect(calls).toHaveLength(0);
    });

    it('says so when the address is already in use', async () => {
      setup('/admin', { answers: { invite: () => apiError('CONFLICT', 409) } });
      await fill('Neu', 'neu@example.test');
      await send();

      expect(await findToast()).toHaveTextContent(
        'Möglicherweise gibt es für diese E-Mail-Adresse schon ein Konto',
      );
      expect(screen.queryByTestId('invitation-token')).not.toBeInTheDocument();
      expect(screen.queryByText('Server text.')).not.toBeInTheDocument();
    });
  });

  describe('role change', () => {
    const open = (name: string) =>
      typing().click(screen.getByRole('button', { name: `Rolle ändern: ${name}` }));

    it('changes the role after a confirmation', async () => {
      const { calls } = setup();
      await screen.findByText('Konten 1 bis 6 von 6');
      await open('Sabine Wagner');
      const dialog = await screen.findByRole('alertdialog');
      expect(within(dialog).getByText(/Alle Anmeldungen der Person werden beendet/)).toBeVisible();
      await typing().click(within(dialog).getByRole('combobox', { name: 'Neue Rolle' }));
      await typing().click(await screen.findByRole('option', { name: 'Administration' }));
      await typing().click(within(dialog).getByRole('button', { name: 'Rolle ändern' }));

      await waitFor(() =>
        expect(calls).toEqual([
          { method: 'PATCH', path: `${STAFF.email}/role`, body: { role: 'ADMIN' } },
        ]),
      );
      expect(await findToast()).toHaveTextContent('Die Rolle wurde geändert.');
      await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument());
    });

    it('sends nothing when the admin cancels', async () => {
      const { calls } = setup();
      await screen.findByText('Konten 1 bis 6 von 6');
      await open('Sabine Wagner');
      await typing().click(
        within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Abbrechen' }),
      );

      await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument());
      expect(calls).toHaveLength(0);
    });

    it('explains that a patient account keeps its role', async () => {
      setup('/admin', {
        answers: { [`role:${PATIENT.id}`]: () => apiError('ROLE_CHANGE_NOT_ALLOWED', 409) },
      });
      await screen.findByText('Konten 1 bis 6 von 6');
      await open('Erika Mustermann');
      const dialog = await screen.findByRole('alertdialog');
      await typing().click(within(dialog).getByRole('button', { name: 'Rolle ändern' }));

      expect(await within(dialog).findByRole('alert')).toHaveTextContent(
        'Bei einem Patientenkonto lässt sich die Rolle nicht ändern.',
      );
      expect(within(dialog).queryByText('Server text.')).not.toBeInTheDocument();
      // The dialog stays open, so the message is read where the action was taken.
      expect(screen.getByRole('alertdialog')).toBeVisible();
    });

    it('refuses to demote the last admin', async () => {
      setup('/admin', { answers: { [`role:${ME.id}`]: () => apiError('LAST_ADMIN', 409) } });
      await screen.findByText('Konten 1 bis 6 von 6');
      await open('Praxis Administration');
      const dialog = await screen.findByRole('alertdialog');
      expect(within(dialog).getByText(/Das ist Ihr eigenes Konto/)).toBeVisible();
      await typing().click(within(dialog).getByRole('button', { name: 'Rolle ändern' }));

      expect(await within(dialog).findByRole('alert')).toHaveTextContent(
        'Das ist die letzte aktive Administration.',
      );
    });
  });

  describe('deactivate and reactivate', () => {
    it('deactivates after a confirmation', async () => {
      const { calls } = setup();
      await screen.findByText('Konten 1 bis 6 von 6');
      await typing().click(screen.getByRole('button', { name: 'Deaktivieren: Sabine Wagner' }));
      const dialog = await screen.findByRole('alertdialog');
      expect(within(dialog).getByText(/kann sich danach nicht mehr anmelden/)).toBeVisible();
      await typing().click(within(dialog).getByRole('button', { name: 'Konto deaktivieren' }));

      await waitFor(() =>
        expect(calls).toEqual([{ method: 'POST', path: `${STAFF.email}/deactivate` }]),
      );
      expect(await findToast()).toHaveTextContent('Das Konto wurde deaktiviert.');
    });

    it('refuses to deactivate the last admin', async () => {
      setup('/admin', { answers: { [`deactivate:${ME.id}`]: () => apiError('LAST_ADMIN', 409) } });
      await screen.findByText('Konten 1 bis 6 von 6');
      await typing().click(
        screen.getByRole('button', { name: 'Deaktivieren: Praxis Administration' }),
      );
      const dialog = await screen.findByRole('alertdialog');
      await typing().click(within(dialog).getByRole('button', { name: 'Konto deaktivieren' }));

      expect(await within(dialog).findByRole('alert')).toHaveTextContent(
        'Das ist die letzte aktive Administration.',
      );
    });

    it('reactivates a deactivated account', async () => {
      const { calls } = setup();
      await screen.findByText('Konten 1 bis 6 von 6');
      await typing().click(screen.getByRole('button', { name: 'Aktivieren: Dr. Mehmet Yilmaz' }));
      const dialog = await screen.findByRole('alertdialog');
      expect(
        within(dialog).getByText(/mit der bisherigen Rolle, dem Passwort und dem zweiten Faktor/),
      ).toBeVisible();
      await typing().click(within(dialog).getByRole('button', { name: 'Konto aktivieren' }));

      await waitFor(() =>
        expect(calls).toEqual([{ method: 'POST', path: `${OFF.email}/reactivate` }]),
      );
      expect(await findToast()).toHaveTextContent('Das Konto wurde wieder aktiviert.');
    });

    it('shows a fixed text for an unexpected answer', async () => {
      setup('/admin', {
        answers: { [`deactivate:${STAFF.id}`]: () => apiError('INTERNAL_ERROR', 500) },
      });
      await screen.findByText('Konten 1 bis 6 von 6');
      await typing().click(screen.getByRole('button', { name: 'Deaktivieren: Sabine Wagner' }));
      const dialog = await screen.findByRole('alertdialog');
      await typing().click(within(dialog).getByRole('button', { name: 'Konto deaktivieren' }));

      expect(await within(dialog).findByRole('alert')).toHaveTextContent(
        'Etwas ist schiefgelaufen.',
      );
      expect(within(dialog).queryByText('Server text.')).not.toBeInTheDocument();
    });
  });

  describe('MFA reset', () => {
    const resetButton = (name: string) =>
      screen.queryByRole('button', { name: `Zwei-Faktor zurücksetzen: ${name}` });

    it('offers the reset only on other accounts with MFA', async () => {
      setup();
      await screen.findByText('Konten 1 bis 6 von 6');

      expect(resetButton('Sabine Wagner')).toBeVisible();
      expect(resetButton('Dr. Anna Berger')).toBeVisible();
      // The own account: a stolen admin session must not replace the admin's second factor (BR-16).
      expect(resetButton('Praxis Administration')).not.toBeInTheDocument();
      // No second factor, nothing to reset.
      expect(resetButton('Erika Mustermann')).not.toBeInTheDocument();
    });

    it('resets after the confirmation and reloads the list', async () => {
      const { calls, queries } = setup();
      await screen.findByText('Konten 1 bis 6 von 6');
      const loads = queries.length;
      await typing().click(resetButton('Sabine Wagner') as HTMLElement);
      const dialog = await screen.findByRole('alertdialog');
      expect(within(dialog).getByText(/alle Anmeldungen werden beendet/)).toBeVisible();
      await typing().click(within(dialog).getByRole('button', { name: 'Zurücksetzen' }));

      await waitFor(() =>
        expect(calls).toEqual([{ method: 'POST', path: `${STAFF.email}/mfa/reset` }]),
      );
      expect(await findToast()).toHaveTextContent(
        'Der zweite Faktor wurde zurückgesetzt. Die Person ist abgemeldet.',
      );
      await waitFor(() => expect(queries.length).toBeGreaterThan(loads));
      await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument());
    });

    it('explains a reset of an account without MFA', async () => {
      setup('/admin', {
        answers: { [`mfaReset:${STAFF.id}`]: () => apiError('MFA_NOT_ENABLED', 409) },
      });
      await screen.findByText('Konten 1 bis 6 von 6');
      await typing().click(resetButton('Sabine Wagner') as HTMLElement);
      const dialog = await screen.findByRole('alertdialog');
      await typing().click(within(dialog).getByRole('button', { name: 'Zurücksetzen' }));

      expect(await within(dialog).findByRole('alert')).toHaveTextContent(
        'Für dieses Konto ist kein zweiter Faktor eingerichtet. Bitte laden Sie die Seite neu.',
      );
      expect(within(dialog).queryByText('Server text.')).not.toBeInTheDocument();
    });
  });

  describe('password reset code', () => {
    async function open(name: string) {
      await screen.findByText('Konten 1 bis 6 von 6');
      await typing().click(
        screen.getByRole('button', { name: `Passwort-Code ausstellen: ${name}` }),
      );
      return screen.findByRole('alertdialog');
    }

    it('is offered for every other active account, not for the own account or a deactivated one', async () => {
      setup();
      await screen.findByText('Konten 1 bis 6 von 6');

      for (const name of ['Sabine Wagner', 'Dr. Anna Berger', 'Erika Mustermann']) {
        expect(
          screen.getByRole('button', { name: `Passwort-Code ausstellen: ${name}` }),
        ).toBeVisible();
      }
      expect(
        screen.queryByRole('button', { name: 'Passwort-Code ausstellen: Praxis Administration' }),
      ).toBeNull();
      expect(
        screen.queryByRole('button', { name: 'Passwort-Code ausstellen: Dr. Mehmet Yilmaz' }),
      ).toBeNull();
    });

    it('asks first, and sends nothing when the admin cancels', async () => {
      const { calls } = setup();
      const dialog = await open('Sabine Wagner');
      expect(
        within(dialog).getByText(
          /nur aus, wenn Sie Sabine Wagner persönlich oder telefonisch erkannt/,
        ),
      ).toBeVisible();

      await typing().click(within(dialog).getByRole('button', { name: 'Abbrechen' }));

      await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
      expect(calls).toEqual([]);
    });

    it('issues the code for the account and shows it once with its expiry', async () => {
      const { calls } = setup();
      const dialog = await open('Erika Mustermann');
      await typing().click(within(dialog).getByRole('button', { name: 'Code ausstellen' }));

      expect(await within(dialog).findByTestId('reset-code')).toHaveTextContent(RESET_CODE);
      expect(calls).toEqual([
        { method: 'POST', path: 'password-reset-codes', body: { email: PATIENT.email } },
      ]);
      expect(dialog).toHaveTextContent('nur jetzt angezeigt und danach nicht noch einmal');
      expect(dialog).toHaveTextContent(/bis .*10:15/);
      expect(within(dialog).getByRole('button', { name: 'Code kopieren' })).toBeVisible();
      // The question is gone: there is nothing left to submit by mistake.
      expect(within(dialog).queryByRole('button', { name: 'Code ausstellen' })).toBeNull();
    });

    it('cannot be closed while the code is being issued, so the new code is not lost', async () => {
      let release = () => {};
      const gate = new Promise<void>((resolve) => {
        release = resolve;
      });
      const { calls } = setup('/admin', { gate });
      const dialog = await open('Erika Mustermann');
      await typing().click(within(dialog).getByRole('button', { name: 'Code ausstellen' }));
      await waitFor(() => expect(calls).toHaveLength(1));

      // The request is on its way: Escape and "Abbrechen" must do nothing.
      await typing().keyboard('{Escape}');
      expect(within(dialog).getByRole('button', { name: 'Abbrechen' })).toBeDisabled();
      await typing().click(within(dialog).getByRole('button', { name: 'Abbrechen' }));
      expect(screen.getByRole('alertdialog')).toBe(dialog);

      release();
      expect(await within(dialog).findByTestId('reset-code')).toHaveTextContent(RESET_CODE);
    });

    it('removes the code when the dialog is closed, and a second opening asks again', async () => {
      setup();
      const dialog = await open('Erika Mustermann');
      await typing().click(within(dialog).getByRole('button', { name: 'Code ausstellen' }));
      await within(dialog).findByTestId('reset-code');

      await typing().click(within(dialog).getByRole('button', { name: 'Schließen' }));
      await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
      expect(screen.queryByText(RESET_CODE)).toBeNull();

      const again = await open('Erika Mustermann');
      expect(within(again).getByRole('button', { name: 'Code ausstellen' })).toBeVisible();
      expect(within(again).queryByTestId('reset-code')).toBeNull();
    });

    it('removes the code when the dialog is closed with Escape', async () => {
      setup();
      const dialog = await open('Sabine Wagner');
      await typing().click(within(dialog).getByRole('button', { name: 'Code ausstellen' }));
      await within(dialog).findByTestId('reset-code');

      await typing().keyboard('{Escape}');

      await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
      expect(screen.queryByText(RESET_CODE)).toBeNull();
    });

    it('keeps the code out of toasts, the URL and the browser storage', async () => {
      localStorage.clear();
      sessionStorage.clear();
      const { router } = setup();
      const dialog = await open('Erika Mustermann');
      await typing().click(within(dialog).getByRole('button', { name: 'Code ausstellen' }));
      await within(dialog).findByTestId('reset-code');

      expect(screen.queryByRole('region', { name: /Meldungen/ })).toBeNull();
      for (const store of [localStorage, sessionStorage]) expect(store.length).toBe(0);
      expect(router.state.location.search + router.state.location.hash).toBe('');
    });

    it.each([
      ['NOT_FOUND', 404, 'Zu diesem Konto gibt es keinen aktiven Zugang mehr.'],
      ['FORBIDDEN', 403, 'Für das eigene Konto lässt sich kein Code ausstellen.'],
    ])('explains a %s answer inside the dialog, with a fixed text', async (code, status, text) => {
      setup('/admin', { answers: { resetCode: () => apiError(code, status) } });
      const dialog = await open('Sabine Wagner');
      await typing().click(within(dialog).getByRole('button', { name: 'Code ausstellen' }));

      expect(await within(dialog).findByText(new RegExp(text))).toBeVisible();
      expect(within(dialog).queryByText('Server text.')).toBeNull();
      expect(within(dialog).queryByTestId('reset-code')).toBeNull();
    });
  });
});
