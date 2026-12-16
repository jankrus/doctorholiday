import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it } from 'vitest';
import { findToast, renderRoute } from '../../test/render';
import { activeSession, apiError, stubSession } from '../../test/session';

const TOKEN = 'Ab3_-'.repeat(8) + 'xyz';
const PASSWORD = 'correct horse battery';

function renderInvitation(answer: () => Response = () => new Response(null, { status: 201 })) {
  const sent: unknown[] = [];
  stubSession(null, {
    'POST /api/v1/auth/invitations/accept': async (request) => {
      sent.push(await request.json());
      return answer();
    },
  });
  return { router: renderRoute('/invitation'), sent };
}

type Input = { token?: string; password?: string; confirm?: string };

async function fill({ token, password, confirm }: Input) {
  const user = userEvent.setup();
  await screen.findByRole('heading', { level: 1, name: 'Einladung annehmen' });
  if (token) await user.type(screen.getByLabelText('Token der Einladung'), token);
  if (password) await user.type(screen.getByLabelText('Neues Passwort'), password);
  if (confirm) await user.type(screen.getByLabelText('Neues Passwort wiederholen'), confirm);
  return user;
}

async function submit(input: Input) {
  const user = await fill(input);
  await user.click(screen.getByRole('button', { name: 'Konto anlegen' }));
}

const valid = { token: TOKEN, password: PASSWORD, confirm: PASSWORD };

const invalidToken = (message: string) =>
  Response.json(
    {
      error: {
        code: 'INVALID_INVITATION',
        message,
        requestId: '00000000-0000-4000-8000-000000000003',
      },
    },
    { status: 400 },
  );

describe('accept invitation page', () => {
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
  });

  it('is reachable without a session and explains what to enter', async () => {
    renderInvitation();

    expect(
      await screen.findByRole('heading', { level: 1, name: 'Einladung annehmen' }),
    ).toBeInTheDocument();
    expect(screen.getByText(/Das Token gilt nur einmal/)).toBeInTheDocument();
    expect(screen.getByLabelText('Token der Einladung')).toHaveAttribute('autocomplete', 'off');
    expect(screen.getByLabelText('Neues Passwort')).toHaveAttribute('type', 'password');
    expect(screen.getByLabelText('Neues Passwort')).toHaveAttribute('autocomplete', 'new-password');
  });

  it('is linked from the login page', async () => {
    stubSession(null);
    renderRoute('/login');

    expect(await screen.findByRole('link', { name: 'Einladung annehmen' })).toHaveAttribute(
      'href',
      '/invitation',
    );
  });

  it('creates the account and leads to the login page, without logging in', async () => {
    const { router, sent } = renderInvitation();
    await submit(valid);

    expect(await findToast()).toHaveTextContent('Ihr Konto wurde angelegt.');
    expect(await findToast()).toHaveTextContent('Zwei-Faktor-Anmeldung');
    expect(router.state.location.pathname).toBe('/login');
    expect(sent).toEqual([{ token: TOKEN, password: PASSWORD }]);
    expect(await screen.findByRole('button', { name: 'Anmelden' })).toBeInTheDocument();
  });

  it('removes blanks and line breaks that come with a copied token', async () => {
    const { sent } = renderInvitation();
    await submit({ ...valid, token: ` ${TOKEN.slice(0, 10)} ${TOKEN.slice(10)} ` });

    await findToast();
    expect((sent[0] as { token: string }).token).toBe(TOKEN);
  });

  it.each([
    ['an unknown token', 'No such token.'],
    ['an expired token', 'Token expired.'],
    ['a used token', 'Token used.'],
  ])('says the same for %s, and never what the server said', async (_name, serverMessage) => {
    renderInvitation(() => invalidToken(serverMessage));
    await submit(valid);

    const toast = await findToast();
    expect(toast).toHaveTextContent('Das Token ist ungültig, abgelaufen oder schon benutzt.');
    expect(toast).not.toHaveTextContent(serverMessage);
  });

  it.each([
    ['an unknown, expired or used token', () => invalidToken('Used.')],
    ['an address that has an account now', () => apiError('CONFLICT', 409)],
  ])(
    'clears the token and the passwords after %s: the token is of no use any more',
    async (_name, answer) => {
      renderInvitation(answer);
      await submit(valid);
      await findToast();

      await waitFor(() => expect(screen.getByLabelText('Token der Einladung')).toHaveValue(''));
      expect(screen.getByLabelText('Neues Passwort')).toHaveValue('');
      expect(screen.getByLabelText('Neues Passwort wiederholen')).toHaveValue('');
    },
  );

  it.each([
    ['a password that is too common', () => apiError('PASSWORD_TOO_COMMON', 422)],
    ['too many attempts', () => apiError('RATE_LIMITED', 429)],
    [
      'a network failure',
      () => {
        throw new TypeError('network');
      },
    ],
  ])(
    'keeps the token after %s, which is still valid, and clears the passwords',
    async (_name, answer) => {
      renderInvitation(answer);
      await submit(valid);
      await findToast();

      await waitFor(() => expect(screen.getByLabelText('Neues Passwort')).toHaveValue(''));
      expect(screen.getByLabelText('Neues Passwort wiederholen')).toHaveValue('');
      expect(screen.getByLabelText('Token der Einladung')).toHaveValue(TOKEN);
    },
  );

  it('keeps what was typed when the input was refused locally, and does not call the API', async () => {
    const { sent } = renderInvitation();
    await submit({ token: 'zu-kurz', password: PASSWORD, confirm: PASSWORD });

    expect(await screen.findByText(/Das Token hat 43 Zeichen/)).toBeInTheDocument();
    expect(sent).toEqual([]);
    expect(screen.getByLabelText('Token der Einladung')).toHaveValue('zu-kurz');
    expect(screen.getByLabelText('Neues Passwort')).toHaveValue(PASSWORD);
  });

  it('asks for every field when the form is empty', async () => {
    const { sent } = renderInvitation();
    await submit({});

    expect(
      await screen.findByText('Bitte geben Sie das Token der Einladung ein.'),
    ).toBeInTheDocument();
    expect(screen.getByText('Bitte verwenden Sie mindestens 12 Zeichen.')).toBeInTheDocument();
    expect(sent).toEqual([]);
  });

  it('explains a password that is too common', async () => {
    renderInvitation(() => apiError('PASSWORD_TOO_COMMON', 422));
    await submit(valid);

    expect(await findToast()).toHaveTextContent('zu häufig oder zu leicht zu erraten');
  });

  it('says so when the invited address got an account meanwhile', async () => {
    renderInvitation(() => apiError('CONFLICT', 409));
    await submit(valid);

    expect(await findToast()).toHaveTextContent('gibt es inzwischen ein Konto');
  });

  it('tells the user to wait after too many attempts', async () => {
    renderInvitation(() => apiError('RATE_LIMITED', 429));
    await submit(valid);

    expect(await findToast()).toHaveTextContent('Zu viele Versuche.');
  });

  it.each([
    ['a success', () => new Response(null, { status: 201 })],
    ['a failure', () => invalidToken('Used.')],
  ])(
    'keeps the token and the password out of the URL and the browser storage after %s',
    async (_name, answer) => {
      const { router } = renderInvitation(answer);
      await submit(valid);
      await findToast();

      for (const store of [localStorage, sessionStorage]) expect(store.length).toBe(0);
      const { search, hash, pathname } = router.state.location;
      expect(search + hash).toBe('');
      expect(pathname).not.toContain(TOKEN.slice(0, 8));
    },
  );

  it('sends a signed-in user to their own page instead', async () => {
    stubSession(activeSession('PATIENT'));
    const router = renderRoute('/invitation');

    await waitFor(() => expect(router.state.location.pathname).not.toBe('/invitation'));
  });
});
