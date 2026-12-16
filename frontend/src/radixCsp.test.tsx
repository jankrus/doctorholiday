// Radix adds <style> elements while a menu, a select or a dialog is open. The Content-Security-Policy
// (frontend/security-headers.conf, #27) has to allow each one, otherwise the browser blocks it and logs
// "Applying inline style violates ..." (found while testing #65 and #200; the select was missed at first and
// found in the review of #205). These tests render the Radix parts that the app uses, open them and compare
// every <style> element with the policy, in both directions: a Radix update that changes a rule or adds one
// fails here, not in the browser, and a hash that nothing uses any more has to be removed.
import {
  AlertDialog,
  Checkbox,
  DropdownMenu,
  Dialog,
  RadioCards,
  ScrollArea,
  SegmentedControl,
  Select,
  TabNav,
  Theme,
} from '@radix-ui/themes';
import { act, render } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import securityHeaders from '../security-headers.conf?raw';
import { ToastProvider } from './components/Toasts';
import { toast } from './components/toastStore';
import { applyCspNonce } from './cspNonce';

const NONCE = '61b272838f01e48990f0d5c5c882a736';

function styleSources(): string[] {
  const header =
    /add_header Content-Security-Policy "([^"]+)" always;/.exec(securityHeaders)?.[1] ?? '';
  const directive = header
    .split(';')
    .map((part) => part.trim())
    .find((part) => part.startsWith('style-src '));
  return (directive ?? '').split(/\s+/).slice(1);
}

const policyHashes = () =>
  styleSources()
    .filter((source) => source.startsWith("'sha256-"))
    .map((source) => source.slice(1, -1));

async function sha256(text: string): Promise<string> {
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
  return `sha256-${btoa(String.fromCharCode(...new Uint8Array(digest)))}`;
}

/** Renders every Radix part that the app uses, with what opens (menu, select, dialogs) open, as the nonce arrives from nginx. */
function renderOpenComponents() {
  const meta = document.createElement('meta');
  meta.name = 'csp-nonce';
  meta.content = NONCE;
  document.head.append(meta);
  applyCspNonce();

  render(
    <Theme>
      <ToastProvider>
        <ScrollArea>Inhalt</ScrollArea>
        <Select.Root defaultOpen defaultValue="a">
          <Select.Trigger />
          <Select.Content>
            <Select.Item value="a">A</Select.Item>
            <Select.Item value="b">B</Select.Item>
          </Select.Content>
        </Select.Root>
        <DropdownMenu.Root defaultOpen>
          <DropdownMenu.Trigger>
            <button type="button">Menü</button>
          </DropdownMenu.Trigger>
          <DropdownMenu.Content>
            <DropdownMenu.Item>Eintrag</DropdownMenu.Item>
          </DropdownMenu.Content>
        </DropdownMenu.Root>
        <Dialog.Root defaultOpen>
          <Dialog.Content>
            <Dialog.Title>Titel</Dialog.Title>
            <Dialog.Description>Text</Dialog.Description>
          </Dialog.Content>
        </Dialog.Root>
        <AlertDialog.Root defaultOpen>
          <AlertDialog.Content>
            <AlertDialog.Title>Frage</AlertDialog.Title>
            <AlertDialog.Description>Text</AlertDialog.Description>
          </AlertDialog.Content>
        </AlertDialog.Root>
        <TabNav.Root>
          <TabNav.Link href="/a" active>
            A
          </TabNav.Link>
        </TabNav.Root>
        <SegmentedControl.Root defaultValue="a">
          <SegmentedControl.Item value="a">A</SegmentedControl.Item>
        </SegmentedControl.Root>
        <RadioCards.Root defaultValue="a">
          <RadioCards.Item value="a">A</RadioCards.Item>
        </RadioCards.Root>
        <Checkbox defaultChecked />
      </ToastProvider>
    </Theme>,
  );
  act(() => {
    toast.success('Gespeichert.');
  });
}

describe('Radix under the Content-Security-Policy', () => {
  afterEach(() => {
    document.head.querySelector('meta[name="csp-nonce"]')?.remove();
    Reflect.deleteProperty(window, '__webpack_nonce__');
    toast.clear();
  });

  it('allows every <style> that the open components add: by the nonce, or by a hash of the policy', async () => {
    renderOpenComponents();

    const styles = [...document.querySelectorAll('style')];
    expect(styles.length).toBeGreaterThan(0);
    const refused: string[] = [];
    for (const style of styles) {
      const allowed =
        style.getAttribute('nonce') === NONCE ||
        policyHashes().includes(await sha256(style.textContent ?? ''));
      if (!allowed) refused.push((style.textContent ?? '').trim().slice(0, 90));
    }

    expect(refused).toEqual([]);
  });

  it('has no hash in the policy that no open component uses any more', async () => {
    renderOpenComponents();

    const rendered = new Set<string>();
    for (const style of document.querySelectorAll('style')) {
      if (!style.hasAttribute('nonce')) rendered.add(await sha256(style.textContent ?? ''));
    }

    expect([...rendered].sort()).toEqual(policyHashes().sort());
  });

  it('gives the stylesheet of the scroll lock (dialogs, menus) the nonce of the response', () => {
    renderOpenComponents();

    const locks = [...document.querySelectorAll('style')].filter((style) =>
      style.textContent?.includes('data-scroll-locked'),
    );
    expect(locks.length).toBeGreaterThan(0);
    for (const lock of locks) expect(lock.getAttribute('nonce')).toBe(NONCE);
  });
});
