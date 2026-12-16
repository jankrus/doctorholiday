import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { findToast, queryToasts, renderRoute } from '../../test/render';
import { activeSession, apiError, stubSession } from '../../test/session';

// The link on the login page is switched on with the backend (#61, src/features.ts).
vi.mock('../../features', () => ({ PASSWORD_RESET_ENABLED: true }));

function renderForgot(resetResponse: () => Response = () => new Response(null, { status: 204 })) {
  const sent: unknown[] = [];
  stubSession(null, {
    'POST /api/v1/auth/password-reset': async (request) => {
      sent.push(await request.json());
      return resetResponse();
    },
  });
  return { router: renderRoute('/forgot-password'), sent };
}

type Input = { email?: string; code?: string; password?: string; confirm?: string };

async function fill({ email, code, password, confirm }: Input) {
  const user = userEvent.setup();
  await screen.findByRole('heading', { level: 1, name: 'Passwort zurücksetzen' });
  if (email) await user.type(screen.getByLabelText('E-Mail-Adresse'), email);
  if (code) await user.type(screen.getByLabelText('Code der Praxis'), code);
  if (password) await user.type(screen.getByLabelText('Neues Passwort'), password);
  if (confirm) await user.type(screen.getByLabelText('Neues Passwort wiederholen'), confirm);
  return user;
}

async function submit(input: Input) {
  const user = await fill(input);
  await user.click(screen.getByRole('button', { name: 'Passwort zurücksetzen' }));
}

const valid = {
  email: 'erika@example.test',
  code: 'k7m2q-x4p5d',
  password: 'correct horse battery',
  confirm: 'correct horse battery',
};

const invalidCode = (message: string) =>
  Response.json(
    {
      error: {
        code: 'INVALID_RESET_CODE',
        message,
        requestId: '00000000-0000-4000-8000-000000000003',
      },
    },
    { status: 400 },
  );

describe('forgot password page', () => {
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
  });

  it('is reachable without a session and explains where the code comes from', async () => {
    renderForgot();

    expect(
      await screen.findByRole('heading', { level: 1, name: 'Passwort zurücksetzen' }),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/stellt Ihnen die Praxis einen einmaligen Code aus/),
    ).toBeInTheDocument();
    expect(screen.getByText(/Es wird nichts per E-Mail verschickt/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Zurück zur Anmeldung' })).toHaveAttribute(
      'href',
      '/login',
    );
  });

  it('is linked from the login page', async () => {
    stubSession(null);
    renderRoute('/login');

    expect(
      await screen.findByRole('link', { name: 'Mit dem Code der Praxis zurücksetzen' }),
    ).toHaveAttribute('href', '/forgot-password');
  });

  it('sets the new password and leads to the login page, without logging in', async () => {
    const { router, sent } = renderForgot();
    await submit(valid);

    expect(await findToast()).toHaveTextContent('Ihr Passwort wurde zurückgesetzt.');
    expect(router.state.location.pathname).toBe('/login');
    expect(router.state.location.search).toBe('');
    expect(sent).toEqual([
      { email: 'erika@example.test', code: 'k7m2q-x4p5d', newPassword: 'correct horse battery' },
    ]);
    // The login form is shown: no session was started.
    expect(await screen.findByRole('button', { name: 'Anmelden' })).toBeInTheDocument();
  });

  it('brings a typed or pasted code into shape: blanks, capitals and a missing dash', async () => {
    const { sent } = renderForgot();
    await submit({ ...valid, code: '  K7M2Q X4P5D ' });

    await findToast();
    expect(sent).toHaveLength(1);
    expect((sent[0] as { code: string }).code).toBe('k7m2q-x4p5d');
  });

  it.each([
    ['an address without an account', 'No such address.'],
    ['a wrong code', 'Code is wrong.'],
    ['an expired code', 'Code expired.'],
    ['a used up code', 'Code was used.'],
  ])('says the same for %s, and never what the server said', async (_name, serverMessage) => {
    renderForgot(() => invalidCode(serverMessage));
    await submit(valid);

    const toast = await findToast();
    expect(toast).toHaveTextContent(
      'Die E-Mail-Adresse oder der Code ist ungültig oder abgelaufen. Bitte fragen Sie in der Praxis nach einem neuen Code.',
    );
    expect(toast).not.toHaveTextContent(serverMessage);
  });

  it('tells the user to wait after too many attempts', async () => {
    renderForgot(() => apiError('RATE_LIMITED', 429));
    await submit(valid);

    expect(await findToast()).toHaveTextContent('Zu viele Versuche.');
  });

  it('tells the user to choose another password when it is too common', async () => {
    renderForgot(() => apiError('PASSWORD_TOO_COMMON', 422));
    await submit(valid);

    expect(await findToast()).toHaveTextContent('zu häufig oder zu leicht zu erraten');
  });

  it('checks the fields locally, in form order, without calling the API', async () => {
    const { sent } = renderForgot();
    await submit({ email: 'nope', code: 'abc', password: 'short', confirm: 'other' });

    expect(
      await screen.findByText('Bitte geben Sie eine gültige E-Mail-Adresse ein.'),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Bitte geben Sie den Code im Format xxxxx-xxxxx ein/),
    ).toBeInTheDocument();
    expect(screen.getByText('Bitte verwenden Sie mindestens 12 Zeichen.')).toBeInTheDocument();
    expect(screen.getByText('Die Passwörter stimmen nicht überein.')).toBeInTheDocument();
    expect(sent).toEqual([]);
  });

  it('asks for every field when the form is empty', async () => {
    const { sent } = renderForgot();
    await submit({});

    expect(await screen.findByText('Bitte geben Sie Ihre E-Mail-Adresse ein.')).toBeInTheDocument();
    expect(
      screen.getByText(/Bitte geben Sie den Code im Format xxxxx-xxxxx ein/),
    ).toBeInTheDocument();
    expect(sent).toEqual([]);
  });

  it('keeps the passwords hidden and the code out of the browser autofill', async () => {
    renderForgot();
    await screen.findByRole('heading', { level: 1, name: 'Passwort zurücksetzen' });

    expect(screen.getByLabelText('Neues Passwort')).toHaveAttribute('type', 'password');
    expect(screen.getByLabelText('Neues Passwort')).toHaveAttribute('autocomplete', 'new-password');
    expect(screen.getByLabelText('Code der Praxis')).toHaveAttribute('autocomplete', 'off');
  });

  it.each([
    ['a success', () => new Response(null, { status: 204 })],
    ['a failure', () => invalidCode('Server text.')],
  ])(
    'leaves no code or password in the URL or in the browser storage after %s',
    async (_name, response) => {
      const { router } = renderForgot(response);
      await submit(valid);
      await findToast();

      for (const store of [localStorage, sessionStorage]) {
        expect(store.length).toBe(0);
      }
      const { search, hash, pathname } = router.state.location;
      expect(search + hash).toBe('');
      expect(pathname).not.toContain('k7m2q');
    },
  );

  it('sends a signed-in user to their own page instead', async () => {
    stubSession(activeSession('PATIENT'));
    const router = renderRoute('/forgot-password');

    await waitFor(() => expect(router.state.location.pathname).not.toBe('/forgot-password'));
    expect(queryToasts()).toHaveLength(0);
  });
});
