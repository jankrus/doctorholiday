import { errorCode, errorMessage } from '../api/errors';
import type { Appointment } from '../appointments/api';

// Booking on behalf of a patient or a guest (A08 for STAFF, BR-09, BR-24). The checks here only
// save a round trip and give a precise hint; the server validates everything again.

/** E.164 as in the contract's `GuestContact.phone`. */
const E164 = /^\+[1-9][0-9]{6,14}$/;
/** `DisplayName` of the contract: no control characters, no angle brackets. */
// eslint-disable-next-line no-control-regex
const DISPLAY_NAME = /^[^\x00-\x1F\x7F<>]+$/;
const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export type BookingParty = 'patient' | 'guest';

export type BookingFields = {
  party: BookingParty;
  patientEmail: string;
  guestName: string;
  guestPhone: string;
};

export type BookingFieldErrors = Partial<
  Record<'patientEmail' | 'guestName' | 'guestPhone', string>
>;

/**
 * Removes what people type between the digits of a phone number (spaces, dashes, slashes,
 * brackets, dots). A national number (leading 0) is not guessed into a country code.
 */
export function normalizePhone(value: string): string {
  return value.replace(/[\s\-/().]/g, '');
}

/** The booking party as the contract expects it, or the field errors. */
export function bookingParty(
  fields: BookingFields,
):
  | { body: { patientEmail: string } | { guest: { name: string; phone: string } } }
  | { errors: BookingFieldErrors } {
  if (fields.party === 'patient') {
    const email = fields.patientEmail.trim();
    if (!email) return { errors: { patientEmail: 'Bitte geben Sie die E-Mail-Adresse ein.' } };
    if (email.length > 254 || !EMAIL.test(email)) {
      return { errors: { patientEmail: 'Bitte geben Sie eine gültige E-Mail-Adresse ein.' } };
    }
    return { body: { patientEmail: email } };
  }
  const errors: BookingFieldErrors = {};
  const name = fields.guestName.trim();
  const phone = normalizePhone(fields.guestPhone);
  if (!name) errors.guestName = 'Bitte geben Sie den Namen ein.';
  else if (name.length > 100 || !DISPLAY_NAME.test(name)) {
    errors.guestName = 'Bitte höchstens 100 Zeichen, ohne spitze Klammern.';
  }
  if (!phone) errors.guestPhone = 'Bitte geben Sie die Telefonnummer ein.';
  else if (!E164.test(phone)) {
    errors.guestPhone = 'Bitte im internationalen Format mit Ländervorwahl, z. B. +49 170 1234567.';
  }
  if (errors.guestName || errors.guestPhone) return { errors };
  return { body: { guest: { name, phone } } };
}

// Fixed texts for the practice view; the server's `message` is never shown. They differ from the
// patient texts: the practice books for someone else, and its deadline is the start (BR-11).
const STAFF_MESSAGES: Partial<Record<NonNullable<ReturnType<typeof errorCode>>, string>> = {
  TIME_NOT_AVAILABLE:
    'Diese Uhrzeit ist nicht mehr frei, zum Beispiel wegen einer neuen Abwesenheit. Bitte wählen Sie eine andere.',
  TIME_ALREADY_BOOKED:
    'Diese Uhrzeit wurde gerade vergeben. Die freien Zeiten sind neu geladen, bitte wählen Sie eine andere.',
  APPOINTMENT_LIMIT_REACHED:
    'Für diese Person sind bereits 5 offene Termine gebucht. Ein weiterer ist erst nach einer Absage möglich.',
  APPOINTMENT_NOT_CANCELLABLE:
    'Dieser Termin hat bereits begonnen oder ist schon abgesagt. Die Praxis kann nur bis zum Beginn absagen.',
  APPOINTMENT_NOT_RESCHEDULABLE:
    'Dieser Termin hat bereits begonnen oder ist abgesagt. Die Praxis kann nur bis zum Beginn verschieben.',
};

/** User-facing text for an error in the practice's appointment pages. */
export function staffErrorMessage(error: unknown, context: 'book' | 'change' = 'change'): string {
  const code = errorCode(error);
  // On a booking, the patient e-mail is the usual cause of a 404 (an inactive doctor is rare).
  if (code === 'NOT_FOUND' && context === 'book') {
    return 'Zu dieser E-Mail-Adresse gibt es kein aktives Patientenkonto. Prüfen Sie die Adresse oder buchen Sie den Termin als Gast.';
  }
  return (code && STAFF_MESSAGES[code]) ?? errorMessage(error);
}

/** Who the appointment is for, as the practice sees it. */
export function partyLabel(appointment: Appointment): { name: string; detail?: string } {
  const { patient, guest } = appointment;
  if (patient) {
    if (patient.deleted) return { name: 'Gelöschtes Patientenkonto' };
    if (patient.displayName) return { name: patient.displayName, detail: patient.email };
    return { name: patient.email ?? 'Patientin/Patient' };
  }
  if (guest) return { name: `${guest.name} (Gast)`, detail: guest.phone };
  // A guest appointment after the erasure of BR-24.
  return { name: 'Gast (Kontaktdaten gelöscht)' };
}
