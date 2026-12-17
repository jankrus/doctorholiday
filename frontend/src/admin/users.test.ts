import { describe, expect, it } from 'vitest';
import { filterFromSearch, userName, validateInvitation } from './users';

describe('filterFromSearch', () => {
  it('has no filter by default', () => {
    expect(filterFromSearch(new URLSearchParams())).toEqual({
      role: undefined,
      status: 'all',
      offset: 0,
    });
  });

  it('reads a role, a status and an offset', () => {
    expect(filterFromSearch(new URLSearchParams('role=DOCTOR&status=inactive&offset=40'))).toEqual({
      role: 'DOCTOR',
      status: 'inactive',
      offset: 40,
    });
  });

  it.each([
    ['role=SUPERUSER', { role: undefined, status: 'all', offset: 0 }],
    ['status=<script>', { role: undefined, status: 'all', offset: 0 }],
    ['offset=-5', { role: undefined, status: 'all', offset: 0 }],
    ['offset=abc', { role: undefined, status: 'all', offset: 0 }],
    ['offset=1.5', { role: undefined, status: 'all', offset: 0 }],
  ])('ignores an unknown value in %s', (query, expected) => {
    expect(filterFromSearch(new URLSearchParams(query))).toEqual(expected);
  });
});

describe('validateInvitation', () => {
  const valid = { email: 'neu@example.test', displayName: 'Dr. Neu', role: 'DOCTOR' };

  it('returns the trimmed values', () => {
    expect(
      validateInvitation({
        email: '  neu@example.test ',
        displayName: ' Dr. Neu  ',
        role: 'DOCTOR',
      }),
    ).toEqual({ value: { email: 'neu@example.test', displayName: 'Dr. Neu', role: 'DOCTOR' } });
  });

  it.each(['STAFF', 'DOCTOR', 'ADMIN'])('accepts the role %s', (role) => {
    expect('value' in validateInvitation({ ...valid, role })).toBe(true);
  });

  it('never accepts the patient role (BR-02)', () => {
    expect(validateInvitation({ ...valid, role: 'PATIENT' })).toEqual({
      errors: { role: 'Bitte wählen Sie eine Rolle.' },
    });
  });

  it.each([
    ['', 'Bitte geben Sie eine E-Mail-Adresse ein.'],
    ['kein-at', 'Bitte geben Sie eine gültige E-Mail-Adresse ein.'],
    ['a@b', 'Bitte geben Sie eine gültige E-Mail-Adresse ein.'],
    ['mit leerzeichen@example.test', 'Bitte geben Sie eine gültige E-Mail-Adresse ein.'],
    [`${'a'.repeat(250)}@example.test`, 'Bitte geben Sie eine gültige E-Mail-Adresse ein.'],
  ])('rejects the e-mail address %j', (email, message) => {
    expect(validateInvitation({ ...valid, email })).toEqual({ errors: { email: message } });
  });

  it.each([
    ['', 'Bitte geben Sie den Namen ein.'],
    ['   ', 'Bitte geben Sie den Namen ein.'],
    ['x'.repeat(101), 'Der Name darf höchstens 100 Zeichen lang sein.'],
    ['<b>Neu</b>', 'Der Name enthält Zeichen, die nicht erlaubt sind.'],
    ['Neu\u0007', 'Der Name enthält Zeichen, die nicht erlaubt sind.'],
  ])('rejects the name %j', (displayName, message) => {
    expect(validateInvitation({ ...valid, displayName })).toEqual({
      errors: { displayName: message },
    });
  });

  it('reports every wrong field at once', () => {
    const result = validateInvitation({ email: '', displayName: '', role: '' });
    expect('errors' in result && Object.keys(result.errors)).toEqual([
      'email',
      'displayName',
      'role',
    ]);
  });
});

describe('userName', () => {
  it('uses the name, or the e-mail address while there is none', () => {
    expect(userName({ displayName: 'Sabine Wagner', email: 's@example.test' })).toBe(
      'Sabine Wagner',
    );
    expect(userName({ email: 's@example.test' })).toBe('s@example.test');
    expect(userName({ displayName: '  ', email: 's@example.test' })).toBe('s@example.test');
  });
});
