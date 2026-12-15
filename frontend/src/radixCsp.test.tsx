// Radix adds <style> elements while a menu or a dialog is open. The Content-Security-Policy
// (frontend/security-headers.conf, #27) has to allow each one, otherwise the browser blocks it and logs
// "Applying inline style violates ..." (found while testing #65). These tests render the real components
// and compare with the policy, so a Radix update that changes what is written fails here, not in the browser.
import { Dialog, ScrollArea, Theme } from '@radix-ui/themes';
import { render } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import securityHeaders from '../security-headers.conf?raw';
import { applyCspNonce } from './cspNonce';

function styleSources(): string[] {
  const header =
    /add_header Content-Security-Policy "([^"]+)" always;/.exec(securityHeaders)?.[1] ?? '';
  const directive = header
    .split(';')
    .map((part) => part.trim())
    .find((part) => part.startsWith('style-src '));
  return (directive ?? '').split(/\s+/).slice(1);
}

async function sha256(text: string): Promise<string> {
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
  return btoa(String.fromCharCode(...new Uint8Array(digest)));
}

function styleElements(containing: string): HTMLStyleElement[] {
  return [...document.querySelectorAll('style')].filter((style) =>
    style.textContent?.includes(containing),
  );
}

describe('Radix under the Content-Security-Policy', () => {
  afterEach(() => {
    document.head.querySelector('meta[name="csp-nonce"]')?.remove();
    Reflect.deleteProperty(window, '__webpack_nonce__');
  });

  it('allows the fixed rule of the ScrollArea (menus, selects) by its hash', async () => {
    render(
      <Theme>
        <ScrollArea>content</ScrollArea>
      </Theme>,
    );

    const rules = styleElements('data-radix-scroll-area-viewport');
    expect(rules).toHaveLength(1);
    expect(styleSources()).toContain(`'sha256-${await sha256(rules[0]?.textContent ?? '')}'`);
  });

  it('gives the stylesheet of the scroll lock (dialogs, menus) the nonce of the response', () => {
    const meta = document.createElement('meta');
    meta.name = 'csp-nonce';
    meta.content = '61b272838f01e48990f0d5c5c882a736';
    document.head.append(meta);
    applyCspNonce();

    render(
      <Theme>
        <Dialog.Root open>
          <Dialog.Content>
            <Dialog.Title>Titel</Dialog.Title>
            <Dialog.Description>Text</Dialog.Description>
          </Dialog.Content>
        </Dialog.Root>
      </Theme>,
    );

    const locks = styleElements('data-scroll-locked');
    expect(locks.length).toBeGreaterThan(0);
    for (const lock of locks) {
      expect(lock.getAttribute('nonce')).toBe('61b272838f01e48990f0d5c5c882a736');
    }
  });
});
