import { describe, expect, it } from 'vitest';
import { GENERIC_ERROR_MESSAGE, errorMessage } from './errors';

const apiError = (code: string, message = 'server text') => ({
  error: { code, message, requestId: '00000000-0000-4000-8000-000000000003' },
});

describe('errorMessage', () => {
  it('maps known codes to fixed texts and ignores the server message', () => {
    const text = errorMessage(apiError('INVALID_CREDENTIALS', 'internal detail'));
    expect(text).toBe('E-Mail-Adresse oder Passwort ist falsch.');
    expect(text).not.toContain('internal detail');
  });

  it('tells the user that the password is wrong for REAUTHENTICATION_FAILED (#65)', () => {
    const text = errorMessage(apiError('REAUTHENTICATION_FAILED', 'internal detail'));
    expect(text).toBe('Das eingegebene Passwort ist nicht korrekt.');
    expect(text).not.toContain('internal detail');
  });

  it('says the same for INVALID_RESET_CODE whatever the server wrote, as the server does (#62, BR-25)', () => {
    const texts = ['No such address.', 'Code expired.', 'Code used up.'].map((message) =>
      errorMessage(apiError('INVALID_RESET_CODE', message)),
    );

    expect(new Set(texts).size).toBe(1);
    expect(texts[0]).toBe(
      'Die E-Mail-Adresse oder der Code ist ungültig oder abgelaufen. Bitte fragen Sie in der Praxis nach einem neuen Code.',
    );
    expect(texts[0]).not.toBe(GENERIC_ERROR_MESSAGE);
  });

  it('says the same for INVALID_INVITATION whatever the server wrote (#179)', () => {
    const texts = ['No such token.', 'Token expired.', 'Token used.'].map((message) =>
      errorMessage(apiError('INVALID_INVITATION', message)),
    );

    expect(new Set(texts).size).toBe(1);
    expect(texts[0]).toContain('ungültig, abgelaufen oder schon benutzt');
    expect(texts[0]).not.toBe(GENERIC_ERROR_MESSAGE);
  });

  it('tells the user to choose another password for PASSWORD_TOO_COMMON (#90)', () => {
    const text = errorMessage(apiError('PASSWORD_TOO_COMMON', 'internal detail'));
    expect(text).toBe(
      'Dieses Passwort ist zu häufig oder zu leicht zu erraten. Bitte wählen Sie ein anderes.',
    );
    expect(text).not.toBe(GENERIC_ERROR_MESSAGE);
    expect(text).not.toContain('internal detail');
  });

  it.each([
    ['an unmapped code', apiError('INTERNAL_ERROR')],
    ['an unknown code', apiError('SOMETHING_NEW')],
    ['a network failure', new TypeError('Failed to fetch')],
    ['a non-JSON body', '<html>Bad gateway</html>'],
    ['nothing', undefined],
  ])('falls back to the generic text for %s', (_, error) => {
    expect(errorMessage(error)).toBe(GENERIC_ERROR_MESSAGE);
  });
});
