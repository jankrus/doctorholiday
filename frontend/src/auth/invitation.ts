// Accepting an invitation (A02, BR-14): what the page checks before it sends anything.
import {
  PASSWORD_MAX_LENGTH,
  PASSWORD_MIN_LENGTH,
  passwordLength,
  type FieldErrors,
} from './validation';

// The token: 32 random bytes as base64url without padding (`InvitationToken` in openapi.yaml). It is case
// sensitive, so it is never lower-cased; only blanks and line breaks from copying are removed.
const TOKEN = /^[A-Za-z0-9_-]{43}$/;

export function normalizeInvitationToken(value: string): string {
  return value.replace(/\s+/g, '');
}

export type InvitationAcceptance = { token: string; password: string; confirmPassword: string };

/** Field errors in form order, or `null` if the input may be sent. */
export function validateInvitationAcceptance(
  input: InvitationAcceptance,
): FieldErrors<keyof InvitationAcceptance> | null {
  const errors: FieldErrors<keyof InvitationAcceptance> = {};

  if (!input.token) {
    errors.token = 'Bitte geben Sie das Token der Einladung ein.';
  } else if (!TOKEN.test(input.token)) {
    errors.token =
      'Das Token hat 43 Zeichen (Buchstaben, Ziffern, - und _). Bitte geben Sie es genau so ein.';
  }

  const length = passwordLength(input.password);
  if (length < PASSWORD_MIN_LENGTH) {
    errors.password = `Bitte verwenden Sie mindestens ${PASSWORD_MIN_LENGTH} Zeichen.`;
  } else if (length > PASSWORD_MAX_LENGTH) {
    errors.password = `Bitte verwenden Sie höchstens ${PASSWORD_MAX_LENGTH} Zeichen.`;
  }

  if (input.confirmPassword !== input.password) {
    errors.confirmPassword = 'Die Passwörter stimmen nicht überein.';
  }

  return Object.keys(errors).length > 0 ? errors : null;
}
