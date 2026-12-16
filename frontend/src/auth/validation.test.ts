import { describe, expect, it } from 'vitest';
import {
  emailError,
  newPasswordError,
  normalizeRecoveryCode,
  normalizeResetCode,
  normalizeTotpCode,
  passwordLength,
  recoveryCodeError,
  resetCodeError,
  totpCodeError,
  validatePasswordChange,
  validatePasswordReset,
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

describe('emailError and newPasswordError', () => {
  it('names the owner of an empty address and checks the shape of a filled one', () => {
    expect(emailError('', 'Bitte geben Sie die Adresse der Person ein.')).toBe(
      'Bitte geben Sie die Adresse der Person ein.',
    );
    expect(emailError('keine-adresse', 'leer')).toBe(
      'Bitte geben Sie eine gültige E-Mail-Adresse ein.',
    );
    expect(emailError(`${'a'.repeat(250)}@example.test`, 'leer')).toBe(
      'Bitte geben Sie eine gültige E-Mail-Adresse ein.',
    );
    expect(emailError('erika@example.test', 'leer')).toBeUndefined();
  });

  it('accepts 12 to 128 characters, counted in code points', () => {
    expect(newPasswordError('x'.repeat(11))).toBe('Bitte verwenden Sie mindestens 12 Zeichen.');
    expect(newPasswordError('x'.repeat(129))).toBe('Bitte verwenden Sie höchstens 128 Zeichen.');
    expect(newPasswordError('x'.repeat(12))).toBeUndefined();
    expect(newPasswordError('\u{1F600}'.repeat(12))).toBeUndefined();
  });
});

describe('the password reset code', () => {
  it('is brought into shape: no blanks, lower case, and the dash if it is missing', () => {
    expect(normalizeResetCode(' K7M2Q-X4P5D ')).toBe('k7m2q-x4p5d');
    expect(normalizeResetCode('k7m2q x4p5d')).toBe('k7m2q-x4p5d');
    expect(normalizeResetCode('K7M2QX4P5D')).toBe('k7m2q-x4p5d');
    // Anything else stays as typed (without blanks), so the check can say what is wrong.
    expect(normalizeResetCode('k7m2q-x4p5')).toBe('k7m2q-x4p5');
    expect(normalizeResetCode('k7m2q1x4p5d')).toBe('k7m2q1x4p5d');
  });

  it('is checked against the shape of the contract: 5 and 5 base32 characters', () => {
    expect(resetCodeError('k7m2q-x4p5d')).toBeUndefined();
    for (const bad of [
      '',
      'k7m2q-x4p5',
      'k7m2q-x4p5dd',
      'k7m2q_x4p5d',
      'k7m2q-x4p9d',
      'K7M2Q-X4P5D',
    ]) {
      expect(resetCodeError(bad), bad).toMatch(/Format xxxxx-xxxxx/);
    }
  });
});

describe('validatePasswordReset', () => {
  const reset = {
    email: 'erika@example.test',
    code: 'k7m2q-x4p5d',
    password: 'correct horse battery',
    confirmPassword: 'correct horse battery',
  };

  it('accepts a complete form', () => {
    expect(validatePasswordReset(reset)).toBeNull();
  });

  it('names every wrong field, in form order', () => {
    expect(
      validatePasswordReset({
        email: '',
        code: 'abc',
        password: 'short',
        confirmPassword: 'other',
      }),
    ).toEqual({
      email: 'Bitte geben Sie Ihre E-Mail-Adresse ein.',
      code: 'Bitte geben Sie den Code im Format xxxxx-xxxxx ein, wie ihn die Praxis genannt hat.',
      password: 'Bitte verwenden Sie mindestens 12 Zeichen.',
      confirmPassword: 'Die Passwörter stimmen nicht überein.',
    });
  });
});
