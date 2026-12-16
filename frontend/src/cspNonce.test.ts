import { afterEach, describe, expect, it } from 'vitest';
import mainSource from './main.tsx?raw';
import { applyCspNonce, NONCE_PLACEHOLDER, readCspNonce } from './cspNonce';

function documentWithMeta(content?: string): Document {
  const doc = document.implementation.createHTMLDocument('test');
  if (content !== undefined) {
    const meta = doc.createElement('meta');
    meta.name = 'csp-nonce';
    meta.content = content;
    doc.head.append(meta);
  }
  return doc;
}

describe('readCspNonce', () => {
  it('returns the nonce nginx wrote into the entry document', () => {
    expect(readCspNonce(documentWithMeta('61b272838f01e48990f0d5c5c882a736'))).toBe(
      '61b272838f01e48990f0d5c5c882a736',
    );
  });

  it('returns nothing without nginx: no tag, an empty one, or the placeholder as it is in the dev server', () => {
    expect(readCspNonce(documentWithMeta())).toBeUndefined();
    expect(readCspNonce(documentWithMeta(''))).toBeUndefined();
    expect(readCspNonce(documentWithMeta('  '))).toBeUndefined();
    expect(readCspNonce(documentWithMeta(NONCE_PLACEHOLDER))).toBeUndefined();
  });
});

describe('applyCspNonce', () => {
  const target: Record<string, unknown> = {};

  afterEach(() => {
    for (const key of Object.keys(target)) Reflect.deleteProperty(target, key);
  });

  it('hands the nonce to the style library under the name it reads (get-nonce)', () => {
    applyCspNonce(documentWithMeta('abc123'), target);

    expect(target.__webpack_nonce__).toBe('abc123');
  });

  it('sets nothing when there is no nonce', () => {
    applyCspNonce(documentWithMeta(NONCE_PLACEHOLDER), target);
    applyCspNonce(documentWithMeta(), target);

    expect(Object.keys(target)).toEqual([]);
  });
});

describe('the entry point', () => {
  it('hands the nonce over before anything is rendered', () => {
    // A run in a browser needs nginx and a real policy, so this guards the one line that is easy to lose.
    const apply = mainSource.indexOf('applyCspNonce();');
    expect(apply).toBeGreaterThan(-1);
    expect(apply).toBeLessThan(mainSource.indexOf('createRoot('));
  });
});
