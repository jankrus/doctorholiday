import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { baseHandlers } from '../test/appointments';
import { renderRoute } from '../test/render';
import { activeSession, stubSession } from '../test/session';

describe('app layout', () => {
  it('shows the practice, the account and the patient navigation', async () => {
    const session = activeSession('PATIENT');
    stubSession(
      { ...session, user: session.user && { ...session.user, displayName: 'Erika Mustermann' } },
      baseHandlers,
    );
    renderRoute('/appointments');

    const nav = await screen.findByRole('navigation', { name: 'Hauptnavigation' });
    // Radix repeats each label in a `visibility: hidden` span; jsdom has no CSS, so it counts twice.
    expect(within(nav).getByRole('link', { name: /^Meine Termine/ })).toHaveAttribute(
      'aria-current',
      'page',
    );
    expect(within(nav).getByRole('link', { name: /^Termin buchen/ })).toHaveAttribute(
      'href',
      '/appointments/book',
    );
    expect(await screen.findByText('Praxis am Park')).toBeInTheDocument();
  });

  it('keeps logout in an account menu that names the user', async () => {
    const session = activeSession('PATIENT');
    stubSession(
      { ...session, user: session.user && { ...session.user, displayName: 'Erika Mustermann' } },
      baseHandlers,
    );
    renderRoute('/appointments');

    const account = await screen.findByRole('button', { name: 'Erika Mustermann' });
    // The initials come from the Avatar fallback, which Radix Themes shows only after the image
    // status has changed to "error" (one tick later), so wait for them.
    await waitFor(() => expect(account).toHaveTextContent('EM'));
    expect(screen.queryByRole('button', { name: 'Abmelden' })).toBeNull();

    await userEvent.click(account);
    const menu = await screen.findByRole('menu');
    expect(menu).toHaveTextContent('Erika Mustermann');
    expect(menu).toHaveTextContent('user@example.test');
    expect(within(menu).getByRole('menuitem', { name: 'Abmelden' })).toBeVisible();
  });

  it('offers the password codes to STAFF only, not to a doctor', async () => {
    stubSession(activeSession('DOCTOR'), baseHandlers);
    renderRoute('/staff');

    const nav = await screen.findByRole('navigation', { name: 'Hauptnavigation' });
    expect(within(nav).getByRole('link', { name: /^Praxis/ })).toBeInTheDocument();
    expect(within(nav).queryByRole('link', { name: /Passwort-Codes/ })).toBeNull();
  });

  it('gives the admin the accounts and the audit log as tabs', async () => {
    stubSession(activeSession('ADMIN'), {
      ...baseHandlers,
      'GET /api/v1/audit-events': () =>
        Response.json({ items: [], total: 0, limit: 20, offset: 0 }),
    });
    renderRoute('/admin/audit');
    expect(await screen.findByRole('heading', { name: 'Protokoll' })).toBeVisible();
    const nav = screen.getByRole('navigation', { name: 'Hauptnavigation' });
    expect(within(nav).getByRole('link', { name: /^Verwaltung/ })).toHaveAttribute(
      'href',
      '/admin',
    );
    // Only the open tab is marked: "Verwaltung" (/admin) is not active on /admin/audit.
    expect(within(nav).getByRole('link', { name: /^Protokoll/ })).toHaveAttribute(
      'aria-current',
      'page',
    );
    expect(within(nav).getByRole('link', { name: /^Verwaltung/ })).not.toHaveAttribute(
      'aria-current',
    );
  });
});
