import { describe, expect, it } from 'vitest';
import {
  normalizeRecoveryCode,
  normalizeTotpCode,
  passwordLength,
  recoveryCodeError,
  totpCodeError,
  validatePasswordChange,
  validatePracticeSettings,
  validateRegistration,
} from './validation';

const valid = {
  displayName: '',
  email: 'erika@example.test',
  password: 'correct horse battery',
  confirmPassword: 'correct horse battery',
};

describe('validateRegistration', () => {
  it('accepts valid input', () => {
    expect(validateRegistration(valid)).toBeNull();
  });

  it.each([
    [{ email: '' }, 'email', 'Bitte geben Sie Ihre E-Mail-Adresse ein.'],
    [{ email: 'erika@' }, 'email', 'Bitte geben Sie eine gültige E-Mail-Adresse ein.'],
    [
      { email: `${'a'.repeat(250)}@x.de` },
      'email',
      'Bitte geben Sie eine gültige E-Mail-Adresse ein.',
    ],
    [
      { password: 'a'.repeat(11), confirmPassword: 'a'.repeat(11) },
      'password',
      'mindestens 12 Zeichen',
    ],
    [
      { password: 'a'.repeat(129), confirmPassword: 'a'.repeat(129) },
      'password',
      'höchstens 128 Zeichen',
    ],
    [
      { confirmPassword: 'something else' },
      'confirmPassword',
      'Die Passwörter stimmen nicht überein.',
    ],
    [{ displayName: 'a'.repeat(101) }, 'displayName', 'höchstens 100 Zeichen'],
    [{ displayName: '<script>' }, 'displayName', 'Spitze Klammern'],
    [{ displayName: 'Erika\u0007' }, 'displayName', 'Spitze Klammern'],
  ])('rejects %o', (change, field, message) => {
    const errors = validateRegistration({ ...valid, ...change });
    expect(errors?.[field as keyof typeof errors]).toContain(message);
  });

  it('counts the password length in code points like the backend', () => {
    const emoji = '🔒'.repeat(12);
    expect(emoji.length).toBe(24);
    expect(passwordLength(emoji)).toBe(12);
    expect(validateRegistration({ ...valid, password: emoji, confirmPassword: emoji })).toBeNull();
  });
});

describe('MFA codes', () => {
  it('accepts six digits, also with spaces', () => {
    expect(totpCodeError(normalizeTotpCode(' 123 456 '))).toBeUndefined();
    expect(totpCodeError('12345')).toBeDefined();
    expect(totpCodeError('12345a')).toBeDefined();
  });

  it('accepts recovery codes in any case', () => {
    expect(recoveryCodeError(normalizeRecoveryCode(' ABCDE-FGH27 '))).toBeUndefined();
    expect(recoveryCodeError('abcde-fgh18')).toBeDefined(); // 1 and 8 are not Base32
    expect(recoveryCodeError('abcdefghij')).toBeDefined();
  });
});

describe('validatePracticeSettings', () => {
  const input = {
    practiceName: 'Praxis',
    cancellationDeadlineHours: '24',
    appointmentMinutes: '15',
  };

  it('converts valid input to numbers', () => {
    expect(validatePracticeSettings(input)).toEqual({
      value: { practiceName: 'Praxis', cancellationDeadlineHours: 24, appointmentMinutes: 15 },
    });
  });

  it.each([
    [{ practiceName: '' }, 'practiceName'],
    [{ practiceName: 'a'.repeat(101) }, 'practiceName'],
    [{ practiceName: 'Praxis <b>' }, 'practiceName'],
    [{ cancellationDeadlineHours: '-1' }, 'cancellationDeadlineHours'],
    [{ cancellationDeadlineHours: '169' }, 'cancellationDeadlineHours'],
    [{ cancellationDeadlineHours: '1.5' }, 'cancellationDeadlineHours'],
    [{ appointmentMinutes: '4' }, 'appointmentMinutes'],
    [{ appointmentMinutes: '241' }, 'appointmentMinutes'],
    [{ appointmentMinutes: '' }, 'appointmentMinutes'],
  ])('rejects %o', (change, field) => {
    const result = validatePracticeSettings({ ...input, ...change });
    expect('errors' in result && Object.keys(result.errors)).toEqual([field]);
  });
});

describe('validatePasswordChange', () => {
  const change = {
    currentPassword: 'the old passphrase',
    newPassword: 'a brand new passphrase',
    confirmPassword: 'a brand new passphrase',
  };

  it('accepts a complete change', () => {
    expect(validatePasswordChange(change)).toBeNull();
  });

  it('counts the length in code points, as the backend does', () => {
    const emoji = '\u{1F600}'.repeat(12); // 12 code points, 24 UTF-16 units
    expect(
      validatePasswordChange({ ...change, newPassword: emoji, confirmPassword: emoji }),
    ).toBeNull();
    const eleven = '\u{1F600}'.repeat(11);
    expect(
      validatePasswordChange({ ...change, newPassword: eleven, confirmPassword: eleven }),
    ).toEqual({ newPassword: 'Bitte verwenden Sie mindestens 12 Zeichen.' });
  });

  it('names every wrong field, in form order', () => {
    expect(
      validatePasswordChange({
        currentPassword: '',
        newPassword: 'short',
        confirmPassword: 'other',
      }),
    ).toEqual({
      currentPassword: 'Bitte geben Sie Ihr aktuelles Passwort ein.',
      newPassword: 'Bitte verwenden Sie mindestens 12 Zeichen.',
      confirmPassword: 'Die Passw\u00f6rter stimmen nicht \u00fcberein.',
    });
  });

  it('rejects a new password over 128 characters', () => {
    const long = 'x'.repeat(129);
    expect(validatePasswordChange({ ...change, newPassword: long, confirmPassword: long })).toEqual(
      {
        newPassword: 'Bitte verwenden Sie h\u00f6chstens 128 Zeichen.',
      },
    );
  });
});
