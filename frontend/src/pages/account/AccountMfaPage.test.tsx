import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import type { Role, SessionInfo } from '../../api/client';
import { baseHandlers } from '../../test/appointments';
import { findToast, renderRoute } from '../../test/render';
import { activeSession, apiError, stubSession } from '../../test/session';

const PASSWORD = 'correct horse battery staple';
const RECOVERY_CODES = Array.from({ length: 10 }, (_, i) => `code${i}-abcde`);

function patient(mfaEnabled: boolean, extra: object = {}): SessionInfo {
  const base = activeSession('PATIENT');
  return { ...base, user: base.user && { ...base.user, mfaEnabled, ...extra } };
}

type Sent = { path: string; body: unknown };

function setup(own: SessionInfo, confirm: () => Response = ok) {
  const sent: Sent[] = [];
  stubSession(own, {
    ...baseHandlers,
    '/api/v1/auth/mfa/enroll': async (request) => {
      const body = await request.json();
      sent.push({ path: 'enroll', body });
      if (body.password !== PASSWORD) return apiError('REAUTHENTICATION_FAILED', 403);
      return Response.json({
        secret: 'JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP',
        otpauthUri: 'otpauth://totp/Doctor%20Holiday:user%40example.test?secret=JBSWY3DPEHPK3PXP',
      });
    },
    '/api/v1/auth/mfa/verify': async (request, setSession) => {
      sent.push({ path: 'verify', body: await request.json() });
      const response = confirm();
      if (response.ok) setSession(patient(true));
      return response;
    },
  });
  return { router: renderRoute('/account/mfa'), sent };
}

const ok = () => Response.json({ session: patient(true), recoveryCodes: RECOVERY_CODES });

async function startEnrolment(password = PASSWORD) {
  const user = userEvent.setup();
  await user.type(await screen.findByLabelText('Passwort'), password);
  await user.click(screen.getByRole('button', { name: 'Zweiten Faktor einrichten' }));
}

async function typeCode(code: string) {
  const user = userEvent.setup();
  await user.click(await screen.findByLabelText('Ziffer 1 von 6'));
  await user.keyboard(code);
  return user;
}

describe('MFA setup on the account page', () => {
  it('walks a patient through the password, the code and the recovery codes, and back', async () => {
    const { router, sent } = setup(patient(false));
    await startEnrolment();
    expect(await screen.findByLabelText('QR-Code für die Authenticator-App')).toBeInTheDocument();

    const user = await typeCode('123456');
    await user.click(screen.getByRole('button', { name: 'Bestätigen und aktivieren' }));

    // The guard must not send the user away before the codes were shown.
    const list = await screen.findByRole('list', { name: 'Wiederherstellungscodes' });
    expect(within(list).getAllByRole('listitem')).toHaveLength(10);
    expect(router.state.location.pathname).toBe('/account/mfa');

    await user.click(screen.getByRole('checkbox'));
    await user.click(screen.getByRole('button', { name: 'Weiter' }));

    expect(await screen.findByRole('heading', { name: 'Mein Konto' })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/account');
    expect(await screen.findByText('aktiv')).toBeVisible();
    expect(sent).toEqual([
      { path: 'enroll', body: { password: PASSWORD } },
      { path: 'verify', body: { code: '123456' } },
    ]);
    // Neither the codes nor the secret are kept in the browser.
    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);
  });

  it('stays at the start after a wrong password and sends no code', async () => {
    const { sent } = setup(patient(false));
    await startEnrolment('not the password');

    expect(await findToast()).toHaveTextContent('Das eingegebene Passwort ist nicht korrekt.');
    expect(screen.queryByLabelText('QR-Code für die Authenticator-App')).toBeNull();
    expect(screen.getByLabelText('Passwort')).toHaveValue('');
    expect(sent.map((call) => call.path)).toEqual(['enroll']);
  });

  it('keeps the QR code after a wrong code', async () => {
    setup(patient(false), () => apiError('INVALID_MFA_CODE', 400));
    await startEnrolment();
    await screen.findByLabelText('QR-Code für die Authenticator-App');
    const user = await typeCode('654321');
    await user.click(screen.getByRole('button', { name: 'Bestätigen und aktivieren' }));

    expect(await findToast()).toHaveTextContent('Der Code ist ungültig');
    expect(screen.getByLabelText('QR-Code für die Authenticator-App')).toBeInTheDocument();
    expect(screen.queryByRole('list', { name: 'Wiederherstellungscodes' })).toBeNull();
  });

  describe('leaving while the recovery codes are shown', () => {
    /** The page with the ten codes, not yet saved: MFA is on, and the codes appear only now. */
    async function showCodes() {
      const result = setup(patient(false));
      await startEnrolment();
      await screen.findByLabelText('QR-Code für die Authenticator-App');
      const user = await typeCode('123456');
      await user.click(screen.getByRole('button', { name: 'Bestätigen und aktivieren' }));
      await screen.findByRole('list', { name: 'Wiederherstellungscodes' });
      return { ...result, user };
    }

    const headerLink = () =>
      within(screen.getByRole('navigation', { name: 'Hauptnavigation' })).getByRole('link', {
        name: /^Meine Termine/,
      });

    it('asks first when a header link is clicked, and the codes stay', async () => {
      const { router, user } = await showCodes();
      await user.click(headerLink());

      expect(await screen.findByRole('alertdialog')).toHaveTextContent(
        'Codes noch nicht gesichert',
      );
      expect(router.state.location.pathname).toBe('/account/mfa');
      await user.click(screen.getByRole('button', { name: 'Hier bleiben' }));

      await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
      expect(router.state.location.pathname).toBe('/account/mfa');
      expect(screen.getByRole('list', { name: 'Wiederherstellungscodes' })).toBeInTheDocument();
    });

    it('lets the person leave on purpose', async () => {
      const { router, user } = await showCodes();
      await user.click(headerLink());
      await user.click(await screen.findByRole('button', { name: 'Ohne Sichern verlassen' }));

      await waitFor(() => expect(router.state.location.pathname).toBe('/appointments'));
      await waitFor(() =>
        expect(screen.queryByRole('list', { name: 'Wiederherstellungscodes' })).toBeNull(),
      );
    });

    it('does not ask once the codes are saved', async () => {
      const { router, user } = await showCodes();
      await user.click(screen.getByRole('checkbox'));
      await user.click(headerLink());

      await waitFor(() => expect(router.state.location.pathname).toBe('/appointments'));
      expect(screen.queryByRole('alertdialog')).toBeNull();
    });

    it('warns before a reload or closing the tab, until the codes are saved', async () => {
      const { user } = await showCodes();
      const before = new Event('beforeunload', { cancelable: true });
      window.dispatchEvent(before);
      expect(before.defaultPrevented).toBe(true);

      await user.click(screen.getByRole('checkbox'));
      const after = new Event('beforeunload', { cancelable: true });
      window.dispatchEvent(after);
      expect(after.defaultPrevented).toBe(false);
    });
  });

  it('can be left before the start and goes back to the account', async () => {
    const { router, sent } = setup(patient(false));
    await userEvent.click(
      await screen.findByRole('link', { name: 'Abbrechen und zurück zum Konto' }),
    );

    expect(await screen.findByRole('heading', { name: 'Mein Konto' })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/account');
    expect(sent).toEqual([]);
  });

  it('offers no way to decline or log out, the patient is already in the app', async () => {
    setup(patient(false));
    await screen.findByLabelText('Passwort');
    expect(screen.queryByRole('button', { name: /Ohne zweiten Faktor/ })).toBeNull();
    expect(screen.queryByRole('button', { name: /abmelden/ })).toBeNull();
  });

  it('also works for a patient who declined the offer earlier', async () => {
    setup(patient(false, { mfaOfferPending: false }));
    expect(await screen.findByLabelText('Passwort')).toBeInTheDocument();
  });

  it('sends a patient with MFA straight back to the account', async () => {
    const { router } = setup(patient(true));
    await waitFor(() => expect(router.state.location.pathname).toBe('/account'));
  });

  it.each(['STAFF', 'DOCTOR', 'ADMIN'] as const)('is not for %s', async (role: Role) => {
    const { router } = setup(activeSession(role));
    await waitFor(() => expect(router.state.location.pathname).not.toBe('/account/mfa'));
  });

  it('sends a guest to the login', async () => {
    stubSession(null);
    const router = renderRoute('/account/mfa');
    await waitFor(() => expect(router.state.location.pathname).toBe('/login'));
  });
});
