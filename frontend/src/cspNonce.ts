// The nonce of the Content-Security-Policy (frontend/security-headers.conf, #27).
//
// The nginx image replaces the placeholder in the entry document with the nonce of the response, which
// is also in the `style-src` of that response's header. Radix's scroll lock adds a <style> element while
// a menu or a dialog is open; the library (react-style-singleton, through get-nonce) reads the nonce from
// `__webpack_nonce__` and puts it on that element, so the browser allows it.
//
// Without nginx (the dev server, `vite preview`, the tests) the placeholder stays as it is and there is
// no policy to satisfy, so nothing is set.
export const NONCE_PLACEHOLDER = '__CSP_NONCE__';

export function readCspNonce(doc: Document = document): string | undefined {
  const content = doc.querySelector<HTMLMetaElement>('meta[name="csp-nonce"]')?.content.trim();
  return content && content !== NONCE_PLACEHOLDER ? content : undefined;
}

export function applyCspNonce(doc: Document = document, target: object = window): void {
  const nonce = readCspNonce(doc);
  if (nonce) Object.assign(target, { __webpack_nonce__: nonce });
}
