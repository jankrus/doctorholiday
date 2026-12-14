import { describe, expect, it } from 'vitest';
import { appointment } from '../test/appointments';
import { bookingParty, normalizePhone, partyLabel, staffErrorMessage } from './appointments';

const fields = {
  party: 'patient' as const,
  patientEmail: '',
  guestName: '',
  guestPhone: '',
};

describe('bookingParty', () => {
  it('sends only the patient e-mail for a patient', () => {
    expect(bookingParty({ ...fields, patientEmail: ' a@example.test ', guestName: 'x' })).toEqual({
      body: { patientEmail: 'a@example.test' },
    });
  });

  it('rejects a missing or malformed e-mail', () => {
    expect(bookingParty(fields)).toEqual({
      errors: { patientEmail: 'Bitte geben Sie die E-Mail-Adresse ein.' },
    });
    expect(bookingParty({ ...fields, patientEmail: 'no-at-sign' })).toHaveProperty(
      'errors.patientEmail',
    );
  });

  it('sends only the guest contact for a guest, phone in E.164', () => {
    expect(
      bookingParty({
        ...fields,
        party: 'guest',
        patientEmail: 'ignored@example.test',
        guestName: ' Max Gast ',
        guestPhone: '+49 (170) 123-45/67',
      }),
    ).toEqual({ body: { guest: { name: 'Max Gast', phone: '+491701234567' } } });
  });

  it.each([
    ['0170 1234567', 'guestPhone'],
    ['+0123456789', 'guestPhone'],
    ['+49123', 'guestPhone'],
    ['+4912345678901234', 'guestPhone'],
  ])('rejects the phone %s', (phone, key) => {
    expect(
      bookingParty({ ...fields, party: 'guest', guestName: 'Max', guestPhone: phone }),
    ).toHaveProperty(`errors.${key}`);
  });

  it.each(['', '<script>', 'a'.repeat(101), 'tab\there'])('rejects the name %j', (name) => {
    expect(
      bookingParty({ ...fields, party: 'guest', guestName: name, guestPhone: '+491701234567' }),
    ).toHaveProperty('errors.guestName');
  });
});

describe('normalizePhone', () => {
  it('keeps a leading 0: a national number is not guessed into a country code', () => {
    expect(normalizePhone('0170 123')).toBe('0170123');
  });
});

describe('partyLabel', () => {
  it('names a patient, a deleted account, a guest and an erased guest', () => {
    expect(
      partyLabel(
        appointment({ patient: { id: 'p', deleted: false, email: 'e@x.test', displayName: 'E' } }),
      ),
    ).toEqual({ name: 'E', detail: 'e@x.test' });
    expect(
      partyLabel(appointment({ patient: { id: 'p', deleted: false, email: 'e@x.test' } })),
    ).toEqual({
      name: 'e@x.test',
    });
    expect(partyLabel(appointment({ patient: { id: 'p', deleted: true } }))).toEqual({
      name: 'Gelöschtes Patientenkonto',
    });
    expect(partyLabel(appointment({ guest: { name: 'G', phone: '+491701234567' } }))).toEqual({
      name: 'G (Gast)',
      detail: '+491701234567',
    });
    expect(partyLabel(appointment())).toEqual({ name: 'Gast (Kontaktdaten gelöscht)' });
  });
});

describe('staffErrorMessage', () => {
  const body = (code: string) => ({ error: { code, message: 'Server text.', requestId: 'r' } });

  it('maps a 404 on a booking to the patient e-mail, elsewhere to the generic text', () => {
    expect(staffErrorMessage(body('NOT_FOUND'), 'book')).toMatch(/kein aktives Patientenkonto/);
    expect(staffErrorMessage(body('NOT_FOUND'))).toBe('Dieser Eintrag wurde nicht gefunden.');
  });

  it('never returns the server message', () => {
    expect(staffErrorMessage(body('SOMETHING_NEW'))).not.toContain('Server text.');
  });
});
