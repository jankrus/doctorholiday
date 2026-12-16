// Until the backend (#61) exists, the ways in to the password reset stay out of sight (src/features.ts).
import { screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { baseHandlers } from '../test/appointments';
import { renderRoute } from '../test/render';
import { activeSession, stubSession } from '../test/session';

vi.mock('../features', () => ({ PASSWORD_RESET_ENABLED: false }));

describe('password reset while the backend is missing', () => {
  it('keeps the old hint on the login page instead of a link to the reset', async () => {
    stubSession(null);
    renderRoute('/login');

    expect(
      await screen.findByText('Passwort vergessen? Bitte wenden Sie sich an die Praxis.'),
    ).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /zurücksetzen/ })).toBeNull();
  });

  it('shows STAFF no tab for the password codes', async () => {
    stubSession(activeSession('STAFF'), baseHandlers);
    renderRoute('/staff');

    const nav = await screen.findByRole('navigation', { name: 'Hauptnavigation' });
    expect(within(nav).getByRole('link', { name: /^Praxis/ })).toBeInTheDocument();
    expect(within(nav).queryByRole('link', { name: /Passwort-Codes/ })).toBeNull();
  });

  it('shows the admin no button to issue a code', async () => {
    stubSession(activeSession('ADMIN'), {
      'GET /api/v1/users': () =>
        Response.json({
          items: [
            {
              id: '00000000-0000-4000-8000-000000000011',
              email: 'sabine@example.test',
              displayName: 'Sabine Wagner',
              role: 'STAFF',
              isActive: true,
              mfaEnabled: true,
              createdAt: '2026-10-01T08:00:00.000Z',
            },
          ],
          total: 1,
          limit: 20,
          offset: 0,
        }),
    });
    renderRoute('/admin');

    expect(await screen.findByText('Sabine Wagner')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Rolle ändern: Sabine Wagner' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Passwort-Code/ })).toBeNull();
  });
});
