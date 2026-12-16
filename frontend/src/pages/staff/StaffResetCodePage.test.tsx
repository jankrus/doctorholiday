import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { Role } from '../../api/client';
import { baseHandlers, freezeTime } from '../../test/appointments';
import { findToast, queryToasts, renderRoute } from '../../test/render';
import { activeSession, apiError, stubSession } from '../../test/session';

// The tab is switched on with the backend (#61, src/features.ts).
vi.mock('../../features', () => ({ PASSWORD_RESET_ENABLED: true }));

const CODE = 'k7m2q-x4p5d';

function setup(
  role: Role = 'STAFF',
  answer: () => Response = () =>
    Response.json({ code: CODE, expiresAt: '2026-11-13T09:15:00.000Z' }, { status: 201 }),
) {
  const sent: unknown[] = [];
  stubSession(activeSession(role), {
    ...baseHandlers,
    'GET /api/v1/users': () => Response.json({ items: [], total: 0, limit: 20, offset: 0 }),
    'POST /api/v1/users/password-reset-codes': async (request) => {
      sent.push(await request.json());
      return answer();
    },
  });
  return { router: renderRoute('/staff/reset-codes'), sent };
}

async function issue(email = 'erika@example.test') {
  const user = userEvent.setup();
  await user.type(
    await screen.findByLabelText('E-Mail-Adresse der Patientin oder des Patienten'),
    email,
  );
  await user.click(screen.getByRole('button', { name: 'Code ausstellen' }));
  return user;
}

describe('StaffResetCodePage', () => {
  beforeEach(() => {
    freezeTime();
    localStorage.clear();
    sessionStorage.clear();
  });

  it('is offered to STAFF in the navigation, and to nobody else', async () => {
    setup('STAFF');

    const nav = await screen.findByRole('navigation', { name: 'Hauptnavigation' });
    expect(within(nav).getByRole('link', { name: /^Passwort-Codes/ })).toHaveAttribute(
      'aria-current',
      'page',
    );
    expect(within(nav).getByRole('link', { name: /^Praxis/ })).not.toHaveAttribute('aria-current');
  });

  it.each(['DOCTOR', 'ADMIN', 'PATIENT'] as const)(
    'sends %s to their own page instead of showing the form',
    async (role) => {
      const { router } = setup(role);

      await waitFor(() => expect(router.state.location.pathname).not.toBe('/staff/reset-codes'));
      expect(screen.queryByLabelText('E-Mail-Adresse der Patientin oder des Patienten')).toBeNull();
    },
  );

  it('issues a code for the patient and shows it once, with its expiry and a copy button', async () => {
    const { sent } = setup();
    await issue();

    const code = await screen.findByTestId('reset-code');
    expect(code).toHaveTextContent(CODE);
    expect(sent).toEqual([{ email: 'erika@example.test' }]);
    const notice = code.closest('[role="status"]') as HTMLElement;
    expect(notice).toHaveTextContent('Code für erika@example.test');
    expect(notice).toHaveTextContent('nur jetzt angezeigt und danach nicht noch einmal');
    expect(notice).toHaveTextContent(/bis .*10:15/);
    expect(within(notice).getByRole('button', { name: 'Code kopieren' })).toBeInTheDocument();
  });

  it('hides the code on request, and it does not come back', async () => {
    setup();
    const user = await issue();
    await screen.findByTestId('reset-code');

    await user.click(screen.getByRole('button', { name: 'Code ausblenden' }));

    expect(screen.queryByTestId('reset-code')).toBeNull();
    expect(screen.queryByText(CODE)).toBeNull();
  });

  it('removes the code with the page: it is gone after navigating away and back', async () => {
    const { router } = setup();
    await issue();
    await screen.findByTestId('reset-code');

    await act(() => router.navigate('/no-such-page'));
    await act(() => router.navigate('/staff/reset-codes'));

    await screen.findByLabelText('E-Mail-Adresse der Patientin oder des Patienten');
    expect(screen.queryByTestId('reset-code')).toBeNull();
    expect(screen.queryByText(CODE)).toBeNull();
  });

  it('keeps the code out of toasts, the URL and the browser storage', async () => {
    const { router } = setup();
    await issue();
    await screen.findByTestId('reset-code');

    expect(queryToasts()).toHaveLength(0);
    for (const store of [localStorage, sessionStorage]) expect(store.length).toBe(0);
    const { search, hash } = router.state.location;
    expect(search + hash).toBe('');
    expect(router.state.location.pathname).toBe('/staff/reset-codes');
  });

  it('cannot issue a second code while the first is shown: the button is off and Enter does nothing', async () => {
    const { sent } = setup();
    const user = await issue();
    await screen.findByTestId('reset-code');

    expect(screen.getByRole('button', { name: 'Code ausstellen' })).toBeDisabled();
    expect(
      screen.getByLabelText('E-Mail-Adresse der Patientin oder des Patienten'),
    ).toHaveAttribute('readonly');
    expect(
      screen.getByText(/Blenden Sie den Code aus, um einen neuen auszustellen/),
    ).toBeInTheDocument();
    await user.click(screen.getByLabelText('E-Mail-Adresse der Patientin oder des Patienten'));
    await user.keyboard('{Enter}');

    expect(sent).toHaveLength(1);
    expect(screen.getByTestId('reset-code')).toHaveTextContent(CODE);
  });

  it('issues a new code once the old one is hidden, and shows only that one', async () => {
    let next = 0;
    const codes = [CODE, 'abcde-fghij'];
    const { sent } = setup('STAFF', () =>
      Response.json(
        { code: codes[next++], expiresAt: '2026-11-13T09:15:00.000Z' },
        { status: 201 },
      ),
    );
    const user = await issue();
    await screen.findByTestId('reset-code');
    await user.click(screen.getByRole('button', { name: 'Code ausblenden' }));

    await user.click(screen.getByRole('button', { name: 'Code ausstellen' }));

    await waitFor(() => expect(screen.getByTestId('reset-code')).toHaveTextContent('abcde-fghij'));
    expect(screen.getAllByTestId('reset-code')).toHaveLength(1);
    expect(sent).toHaveLength(2);
  });

  it('says there is no matching patient for an unknown address, and shows no code', async () => {
    setup('STAFF', () => apiError('NOT_FOUND', 404));
    await issue('niemand@example.test');

    expect(await findToast()).toHaveTextContent(
      'Zu dieser E-Mail-Adresse gibt es kein passendes Patientenkonto.',
    );
    expect(screen.queryByTestId('reset-code')).toBeNull();
  });

  it('says the same for an address that is not a patient (the server answers 404 for both)', async () => {
    setup('STAFF', () => apiError('NOT_FOUND', 404));
    await issue('admin@example.test');

    const toast = await findToast();
    expect(toast).toHaveTextContent('kein passendes Patientenkonto');
    expect(toast).not.toHaveTextContent('Server text.');
  });

  it('asks for an address that looks like one, without calling the API', async () => {
    const { sent } = setup();
    await issue('keine-adresse');

    expect(
      await screen.findByText('Bitte geben Sie eine gültige E-Mail-Adresse ein.'),
    ).toBeInTheDocument();
    expect(sent).toEqual([]);
  });

  it('asks for the address when the field is empty', async () => {
    const { sent } = setup();
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Code ausstellen' }));

    expect(
      await screen.findByText(
        'Bitte geben Sie die E-Mail-Adresse der Patientin oder des Patienten ein.',
      ),
    ).toBeInTheDocument();
    expect(sent).toEqual([]);
  });

  it('shows a fixed text when the server fails, never the server text', async () => {
    setup('STAFF', () => apiError('INTERNAL_ERROR', 500));
    await issue();

    const toast = await findToast();
    expect(toast).toHaveTextContent('Etwas ist schiefgelaufen.');
    expect(toast).not.toHaveTextContent('Server text.');
  });
});
