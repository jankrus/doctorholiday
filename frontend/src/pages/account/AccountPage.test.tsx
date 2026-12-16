import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import type { Role, SessionInfo } from '../../api/client';
import { baseHandlers } from '../../test/appointments';
import { findToast, renderRoute } from '../../test/render';
import { activeSession, apiError, patientWithOffer, stubSession } from '../../test/session';

const CURRENT = 'current password 2026';
const NEXT = 'a brand new passphrase 2026';

type Call = { path: string; body: unknown };

function session(role: Role, user: Partial<NonNullable<SessionInfo['user']>> = {}): SessionInfo {
  const base = activeSession(role);
  return { ...base, user: base.user && { ...base.user, ...user } };
}

type Answers = {
  password?: () => Response;
  remove?: () => Response;
  /** Holds the answer to the deletion back until it is released, to look at the dialog meanwhile. */
  gate?: Promise<void>;
};

function setup(
  own: SessionInfo = session('PATIENT', { displayName: 'Erika Mustermann' }),
  answers: Answers = {},
) {
  const calls: Call[] = [];
  stubSession(own, {
    ...baseHandlers,
    'POST /api/v1/auth/password': async (request) => {
      calls.push({ path: 'password', body: await request.clone().json() });
      return answers.password?.() ?? new Response(null, { status: 204 });
    },
    'POST /api/v1/auth/account/delete': async (request, setSession) => {
      calls.push({ path: 'delete', body: await request.clone().json() });
      await answers.gate;
      const answer = answers.remove?.();
      if (answer) return answer;
      setSession(null);
      return new Response(null, { status: 204 });
    },
  });
  const router = renderRoute('/account');
  return { router, calls };
}

const user = () => userEvent.setup();
const field = (label: string) => screen.getByLabelText(label) as HTMLInputElement;

async function fillPasswordForm(current = CURRENT, next = NEXT, confirm = next) {
  await screen.findByRole('heading', { name: 'Passwort ändern' });
  fireEvent.change(field('Aktuelles Passwort'), { target: { value: current } });
  fireEvent.change(field('Neues Passwort'), { target: { value: next } });
  fireEvent.change(field('Neues Passwort wiederholen'), { target: { value: confirm } });
  await user().click(screen.getByRole('button', { name: 'Passwort ändern' }));
}

describe('AccountPage', () => {
  it('shows the e-mail address, the name and the role', async () => {
    setup();

    expect(await screen.findByRole('heading', { name: 'Mein Konto', level: 1 })).toBeVisible();
    // The header menu names the user as well, so look inside the page.
    const page = within(screen.getByRole('main'));
    expect(page.getByText('user@example.test')).toBeVisible();
    expect(page.getByText('Erika Mustermann')).toBeVisible();
    expect(page.getByText('Patientenkonto')).toBeVisible();
  });

  it('says so when the account has no name', async () => {
    setup(session('PATIENT'));
    expect(await screen.findByText('nicht angegeben')).toBeVisible();
  });

  describe('two-factor authentication', () => {
    it('shows "nicht eingerichtet" to a patient without it, with a way to set it up', async () => {
      const { router } = setup();

      expect(await screen.findByText('nicht eingerichtet')).toBeVisible();
      expect(screen.getByText(/freiwillig/)).toBeVisible();
      await user().click(screen.getByRole('link', { name: 'Zwei-Faktor-Anmeldung einrichten' }));
      expect(router.state.location.pathname).toBe('/account/mfa');
    });

    it('shows "aktiv" when it is on, and nothing to set up', async () => {
      setup(session('PATIENT', { mfaEnabled: true }));
      expect(await screen.findByText('aktiv')).toBeVisible();
      expect(screen.queryByRole('link', { name: /einrichten/ })).toBeNull();
    });

    it.each(['STAFF', 'DOCTOR', 'ADMIN'] as const)(
      'tells %s that it is mandatory and offers no way to turn it off',
      async (role) => {
        setup(session(role, { mfaEnabled: true }));

        expect(await screen.findByText(/Pflicht und lässt sich nicht abschalten/)).toBeVisible();
        expect(
          screen.queryByRole('button', { name: /deaktivieren|abschalten|ausschalten/i }),
        ).toBeNull();
        // Mandatory for them: set up at the first login, never from here.
        expect(screen.queryByRole('link', { name: /einrichten/ })).toBeNull();
      },
    );
  });

  describe('password change', () => {
    it('sends the current and the new password and confirms that other sessions ended', async () => {
      const { calls } = setup();
      await fillPasswordForm();

      await waitFor(() =>
        expect(calls).toEqual([
          { path: 'password', body: { currentPassword: CURRENT, newPassword: NEXT } },
        ]),
      );
      expect(await findToast()).toHaveTextContent(
        'Ihr Passwort wurde geändert. Alle anderen Anmeldungen wurden beendet.',
      );
      // The fields are empty again, and nothing is kept in the browser's storage.
      await waitFor(() => expect(field('Aktuelles Passwort')).toHaveValue(''));
      expect(field('Neues Passwort')).toHaveValue('');
      expect(field('Neues Passwort wiederholen')).toHaveValue('');
      expect(localStorage.length).toBe(0);
      expect(sessionStorage.length).toBe(0);
    });

    it('shows a fixed text for a wrong current password and keeps what was typed', async () => {
      setup(session('PATIENT'), { password: () => apiError('REAUTHENTICATION_FAILED', 403) });
      await fillPasswordForm();

      expect(await findToast()).toHaveTextContent('Das eingegebene Passwort ist nicht korrekt.');
      expect(screen.queryByText('Server text.')).not.toBeInTheDocument();
      expect(field('Neues Passwort')).toHaveValue(NEXT);
    });

    it('explains a password that is too common', async () => {
      setup(session('PATIENT'), { password: () => apiError('PASSWORD_TOO_COMMON', 422) });
      await fillPasswordForm();

      expect(await findToast()).toHaveTextContent('zu häufig oder zu leicht zu erraten');
    });

    it('says when there were too many attempts', async () => {
      setup(session('PATIENT'), { password: () => apiError('RATE_LIMITED', 429) });
      await fillPasswordForm();

      expect(await findToast()).toHaveTextContent('Zu viele Versuche');
    });

    it.each([
      ['an empty current password', '', NEXT, NEXT, 'Bitte geben Sie Ihr aktuelles Passwort ein.'],
      [
        'a new password that is too short',
        CURRENT,
        'short',
        'short',
        'Bitte verwenden Sie mindestens 12 Zeichen.',
      ],
      [
        'a new password that is too long',
        CURRENT,
        'x'.repeat(129),
        'x'.repeat(129),
        'Bitte verwenden Sie höchstens 128 Zeichen.',
      ],
      ['a repeat that differs', CURRENT, NEXT, `${NEXT}!`, 'Die Passwörter stimmen nicht überein.'],
    ])('does not send %s', async (_name, current, next, confirm, message) => {
      const { calls } = setup();
      await fillPasswordForm(current, next, confirm);

      expect(await screen.findByText(message)).toBeVisible();
      expect(calls).toHaveLength(0);
    });

    it('shows the length hint of the new password as it is typed', async () => {
      setup();
      await screen.findByRole('heading', { name: 'Passwort ändern' });
      expect(screen.getByText('Mindestens 12 Zeichen')).toBeVisible();

      fireEvent.change(field('Neues Passwort'), { target: { value: 'twelve chars!' } });
      fireEvent.change(field('Neues Passwort wiederholen'), { target: { value: 'twelve chars!' } });

      expect(await screen.findByText('Passwörter stimmen überein')).toBeVisible();
    });
  });

  describe('account deletion', () => {
    it.each(['STAFF', 'DOCTOR', 'ADMIN'] as const)('is not offered to %s', async (role) => {
      setup(session(role));
      await screen.findByRole('heading', { name: 'Passwort ändern' });

      expect(screen.queryByRole('heading', { name: 'Konto löschen' })).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: /Konto löschen/ })).not.toBeInTheDocument();
    });

    async function openDialog() {
      await user().click(await screen.findByRole('button', { name: 'Konto löschen …' }));
      return await screen.findByRole('alertdialog');
    }

    it('explains the consequences and needs the password and a confirmation', async () => {
      const { calls } = setup();
      const dialog = await openDialog();

      expect(within(dialog).getByText(/künftigen Termine werden abgesagt/)).toBeVisible();
      await user().click(within(dialog).getByRole('button', { name: 'Konto endgültig löschen' }));

      expect(await within(dialog).findByRole('alert')).toHaveTextContent(
        'Bitte geben Sie Ihr Passwort ein, um das Konto zu löschen.',
      );
      expect(calls).toHaveLength(0);
    });

    it('deletes the account, leaves for the login page and says so', async () => {
      const { router, calls } = setup();
      const dialog = await openDialog();
      fireEvent.change(within(dialog).getByLabelText('Passwort'), { target: { value: CURRENT } });
      await user().click(within(dialog).getByRole('button', { name: 'Konto endgültig löschen' }));

      await waitFor(() => expect(calls).toEqual([{ path: 'delete', body: { password: CURRENT } }]));
      await waitFor(() => expect(router.state.location.pathname).toBe('/login'));
      expect(router.state.location.search).toBe('');
      expect(await findToast()).toHaveTextContent('Ihr Konto wurde gelöscht.');
      expect(localStorage.length).toBe(0);
      expect(sessionStorage.length).toBe(0);
    });

    it('cannot be closed while the deletion runs, so the success is not lost', async () => {
      let release = () => {};
      const gate = new Promise<void>((resolve) => {
        release = resolve;
      });
      const { router, calls } = setup(undefined, { gate });
      const dialog = await openDialog();
      fireEvent.change(within(dialog).getByLabelText('Passwort'), { target: { value: CURRENT } });
      await user().click(within(dialog).getByRole('button', { name: 'Konto endgültig löschen' }));
      await waitFor(() => expect(calls).toHaveLength(1));

      // The request is on its way: Escape and "Abbrechen" must do nothing.
      await user().keyboard('{Escape}');
      expect(within(dialog).getByRole('button', { name: 'Abbrechen' })).toBeDisabled();
      await user().click(within(dialog).getByRole('button', { name: 'Abbrechen' }));
      expect(screen.getByRole('alertdialog')).toBe(dialog);
      expect(router.state.location.pathname).toBe('/account');

      release();
      await waitFor(() => expect(router.state.location.pathname).toBe('/login'));
      expect(await findToast()).toHaveTextContent('Ihr Konto wurde gelöscht.');
    });

    it('can be closed again once the answer is a refusal', async () => {
      let release = () => {};
      const gate = new Promise<void>((resolve) => {
        release = resolve;
      });
      setup(undefined, { gate, remove: () => apiError('REAUTHENTICATION_FAILED', 403) });
      const dialog = await openDialog();
      fireEvent.change(within(dialog).getByLabelText('Passwort'), { target: { value: 'wrong' } });
      await user().click(within(dialog).getByRole('button', { name: 'Konto endgültig löschen' }));
      release();
      expect(await within(dialog).findByRole('alert')).toBeVisible();

      await user().keyboard('{Escape}');

      await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument());
    });

    it('keeps the dialog open with a fixed text for a wrong password', async () => {
      const { router } = setup(session('PATIENT'), {
        remove: () => apiError('REAUTHENTICATION_FAILED', 403),
      });
      const dialog = await openDialog();
      fireEvent.change(within(dialog).getByLabelText('Passwort'), {
        target: { value: 'wrong one' },
      });
      await user().click(within(dialog).getByRole('button', { name: 'Konto endgültig löschen' }));

      expect(await within(dialog).findByRole('alert')).toHaveTextContent(
        'Das eingegebene Passwort ist nicht korrekt.',
      );
      expect(within(dialog).queryByText('Server text.')).not.toBeInTheDocument();
      expect(router.state.location.pathname).toBe('/account');
    });

    it('does not show an old error when the dialog is opened again', async () => {
      setup(session('PATIENT'), { remove: () => apiError('REAUTHENTICATION_FAILED', 403) });
      const dialog = await openDialog();
      fireEvent.change(within(dialog).getByLabelText('Passwort'), {
        target: { value: 'wrong one' },
      });
      await user().click(within(dialog).getByRole('button', { name: 'Konto endgültig löschen' }));
      await within(dialog).findByRole('alert');
      await user().click(within(dialog).getByRole('button', { name: 'Abbrechen' }));
      await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument());

      const again = await openDialog();
      expect(within(again).queryByRole('alert')).not.toBeInTheDocument();
    });

    it('says when there were too many attempts, inside the dialog', async () => {
      setup(session('PATIENT'), { remove: () => apiError('RATE_LIMITED', 429) });
      const dialog = await openDialog();
      fireEvent.change(within(dialog).getByLabelText('Passwort'), { target: { value: CURRENT } });
      await user().click(within(dialog).getByRole('button', { name: 'Konto endgültig löschen' }));

      expect(await within(dialog).findByRole('alert')).toHaveTextContent('Zu viele Versuche');
    });
  });

  describe('access', () => {
    it('sends a visitor without a session to the login page', async () => {
      stubSession(null, baseHandlers);
      const router = renderRoute('/account');
      await waitFor(() => expect(router.state.location.pathname).toBe('/login'));
    });

    it('sends a patient who has not answered the MFA offer to the MFA page first', async () => {
      stubSession(patientWithOffer(), baseHandlers);
      const router = renderRoute('/account');
      await waitFor(() => expect(router.state.location.pathname).toBe('/mfa'));
    });

    it('is linked from the account menu', async () => {
      stubSession(session('PATIENT', { displayName: 'Erika Mustermann' }), baseHandlers);
      const router = renderRoute('/appointments');
      await user().click(await screen.findByRole('button', { name: 'Erika Mustermann' }));
      await user().click(await screen.findByRole('menuitem', { name: 'Mein Konto' }));

      await waitFor(() => expect(router.state.location.pathname).toBe('/account'));
      expect(await screen.findByRole('heading', { name: 'Mein Konto', level: 1 })).toBeVisible();
    });
  });
});
