import { describe, expect, it } from 'vitest';
import { normalizeInvitationToken, validateInvitationAcceptance } from './invitation';

const TOKEN = 'Ab3_-'.repeat(8) + 'xyz'; // 43 characters of base64url
const valid = {
  token: TOKEN,
  password: 'correct horse battery',
  confirmPassword: 'correct horse battery',
};

describe('normalizeInvitationToken', () => {
  it('removes blanks and line breaks from copying, and never changes the case', () => {
    expect(normalizeInvitationToken(`  ${TOKEN.slice(0, 20)}\n${TOKEN.slice(20)} `)).toBe(TOKEN);
    expect(normalizeInvitationToken('AbCd')).toBe('AbCd');
  });
});

describe('validateInvitationAcceptance', () => {
  it('accepts a token of 43 base64url characters and a fitting password', () => {
    expect(TOKEN).toHaveLength(43);
    expect(validateInvitationAcceptance(valid)).toBeNull();
  });

  it('asks for the token when it is missing, and describes it when it has the wrong shape', () => {
    expect(validateInvitationAcceptance({ ...valid, token: '' })).toEqual({
      token: 'Bitte geben Sie das Token der Einladung ein.',
    });
    for (const bad of [TOKEN.slice(1), `${TOKEN}x`, `${TOKEN.slice(1)}+`, `${TOKEN.slice(1)}=`]) {
      expect(validateInvitationAcceptance({ ...valid, token: bad })?.token, bad).toMatch(
        /43 Zeichen/,
      );
    }
  });

  it('names every wrong field, in form order', () => {
    expect(
      validateInvitationAcceptance({ token: 'x', password: 'short', confirmPassword: 'other' }),
    ).toEqual({
      token: expect.stringMatching(/43 Zeichen/),
      password: 'Bitte verwenden Sie mindestens 12 Zeichen.',
      confirmPassword: 'Die Passwörter stimmen nicht überein.',
    });
  });

  it('counts the password length in code points, like the registration', () => {
    const emoji = '\u{1F600}'.repeat(12);
    expect(
      validateInvitationAcceptance({ ...valid, password: emoji, confirmPassword: emoji }),
    ).toBeNull();
    expect(
      validateInvitationAcceptance({
        ...valid,
        password: 'x'.repeat(129),
        confirmPassword: 'x'.repeat(129),
      })?.password,
    ).toBe('Bitte verwenden Sie höchstens 128 Zeichen.');
  });
});
