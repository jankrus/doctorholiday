// Client-side checks that mirror the API contract (`backend/openapi.yaml`). They only give early
// feedback; the server validates every request again and stays authoritative.

export const PASSWORD_MIN_LENGTH = 12; // BR-01
export const PASSWORD_MAX_LENGTH = 128;
const EMAIL_MAX_LENGTH = 254;
const DISPLAY_NAME_MAX_LENGTH = 100; // also the practice name

// Same rule as the `DisplayName` and `practiceName` schemas: no control characters, no angle brackets.
// eslint-disable-next-line no-control-regex
const DISPLAY_NAME_FORBIDDEN = /[\u0000-\u001f\u007f<>]/;

/**
 * Length in Unicode code points, as the backend counts it. `string.length` counts UTF-16 units,
 * so an emoji would count twice.
 */
export function passwordLength(password: string): number {
  return [...password].length;
}

export function isPasswordLengthValid(password: string): boolean {
  const length = passwordLength(password);
  return length >= PASSWORD_MIN_LENGTH && length <= PASSWORD_MAX_LENGTH;
}

export type RegistrationInput = {
  email: string;
  password: string;
  confirmPassword: string;
  displayName: string;
};

export type FieldErrors<K extends string> = Partial<Record<K, string>>;

/** Field errors in form order, or `null` if the input may be sent. */
export function validateRegistration(
  input: RegistrationInput,
): FieldErrors<keyof RegistrationInput> | null {
  const errors: FieldErrors<keyof RegistrationInput> = {};

  if (input.displayName.length > DISPLAY_NAME_MAX_LENGTH) {
    errors.displayName = `Bitte verwenden Sie höchstens ${DISPLAY_NAME_MAX_LENGTH} Zeichen.`;
  } else if (DISPLAY_NAME_FORBIDDEN.test(input.displayName)) {
    errors.displayName = 'Spitze Klammern (< >) sind nicht erlaubt.';
  }

  const emailProblem = emailError(input.email, 'Bitte geben Sie Ihre E-Mail-Adresse ein.');
  if (emailProblem) errors.email = emailProblem;

  const passwordProblem = newPasswordError(input.password);
  if (passwordProblem) errors.password = passwordProblem;

  if (input.confirmPassword !== input.password) {
    errors.confirmPassword = 'Die Passwörter stimmen nicht überein.';
  }

  return Object.keys(errors).length > 0 ? errors : null;
}

export type PasswordChangeInput = {
  currentPassword: string;
  newPassword: string;
  confirmPassword: string;
};

/** Field errors of the password change in form order (A23, BR-01), or `null` if it may be sent. */
export function validatePasswordChange(
  input: PasswordChangeInput,
): FieldErrors<keyof PasswordChangeInput> | null {
  const errors: FieldErrors<keyof PasswordChangeInput> = {};

  if (!input.currentPassword) {
    errors.currentPassword = 'Bitte geben Sie Ihr aktuelles Passwort ein.';
  }

  const length = passwordLength(input.newPassword);
  if (length < PASSWORD_MIN_LENGTH) {
    errors.newPassword = `Bitte verwenden Sie mindestens ${PASSWORD_MIN_LENGTH} Zeichen.`;
  } else if (length > PASSWORD_MAX_LENGTH) {
    errors.newPassword = `Bitte verwenden Sie höchstens ${PASSWORD_MAX_LENGTH} Zeichen.`;
  }

  if (input.confirmPassword !== input.newPassword) {
    errors.confirmPassword = 'Die Passwörter stimmen nicht überein.';
  }

  return Object.keys(errors).length > 0 ? errors : null;
}

/** Why an e-mail address cannot be sent, or `undefined`; `empty` names who the address belongs to. */
export function emailError(email: string, empty: string): string | undefined {
  if (!email) return empty;
  if (email.length > EMAIL_MAX_LENGTH || !/^[^\s@]+@[^\s@]+$/.test(email)) {
    return 'Bitte geben Sie eine gültige E-Mail-Adresse ein.';
  }
  return undefined;
}

/** Why a new password is refused locally (BR-01), or `undefined`. */
export function newPasswordError(password: string): string | undefined {
  const length = passwordLength(password);
  if (length < PASSWORD_MIN_LENGTH) {
    return `Bitte verwenden Sie mindestens ${PASSWORD_MIN_LENGTH} Zeichen.`;
  }
  if (length > PASSWORD_MAX_LENGTH) {
    return `Bitte verwenden Sie höchstens ${PASSWORD_MAX_LENGTH} Zeichen.`;
  }
  return undefined;
}

// A password reset code (BR-25) has the shape of a recovery code: 10 base32 characters, `xxxxx-xxxxx`.
const RESET_CODE = /^[a-z2-7]{5}-[a-z2-7]{5}$/;

/** What a person typed or pasted, brought into the shape of the code: no blanks, lower case, with the dash. */
export function normalizeResetCode(value: string): string {
  const compact = value.replace(/\s+/g, '').toLowerCase();
  return /^[a-z2-7]{10}$/.test(compact) ? `${compact.slice(0, 5)}-${compact.slice(5)}` : compact;
}

export function resetCodeError(code: string): string | undefined {
  return RESET_CODE.test(code)
    ? undefined
    : 'Bitte geben Sie den Code im Format xxxxx-xxxxx ein, wie ihn die Praxis genannt hat.';
}

export type PasswordResetInput = {
  email: string;
  code: string;
  password: string;
  confirmPassword: string;
};

/** Field errors of the reset form in form order, or `null` if it may be sent. */
export function validatePasswordReset(
  input: PasswordResetInput,
): FieldErrors<keyof PasswordResetInput> | null {
  const errors: FieldErrors<keyof PasswordResetInput> = {};
  const emailProblem = emailError(input.email, 'Bitte geben Sie Ihre E-Mail-Adresse ein.');
  if (emailProblem) errors.email = emailProblem;
  const codeProblem = resetCodeError(input.code);
  if (codeProblem) errors.code = codeProblem;
  const passwordProblem = newPasswordError(input.password);
  if (passwordProblem) errors.password = passwordProblem;
  if (input.confirmPassword !== input.password) {
    errors.confirmPassword = 'Die Passwörter stimmen nicht überein.';
  }
  return Object.keys(errors).length > 0 ? errors : null;
}

const TOTP_CODE = /^[0-9]{6}$/;
const RECOVERY_CODE = /^[a-z2-7]{5}-[a-z2-7]{5}$/;

/** Apps often show the code in two groups ("123 456"); spaces are dropped before checking. */
export function normalizeTotpCode(value: string): string {
  return value.replace(/\s/g, '');
}

export function normalizeRecoveryCode(value: string): string {
  return value.trim().toLowerCase();
}

export function totpCodeError(code: string): string | undefined {
  return TOTP_CODE.test(code)
    ? undefined
    : 'Bitte geben Sie den 6-stelligen Code aus Ihrer App ein.';
}

export function recoveryCodeError(code: string): string | undefined {
  return RECOVERY_CODE.test(code)
    ? undefined
    : 'Bitte geben Sie einen Wiederherstellungscode im Format xxxxx-xxxxx ein.';
}

export type PracticeSettingsInput = {
  practiceName: string;
  cancellationDeadlineHours: string;
  appointmentMinutes: string;
};

export type PracticeSettingsValue = {
  practiceName: string;
  cancellationDeadlineHours: number;
  appointmentMinutes: number;
};

function wholeNumberIn(value: string, min: number, max: number): number | undefined {
  if (!/^\d+$/.test(value)) return undefined;
  const number = Number(value);
  return number >= min && number <= max ? number : undefined;
}

/** BR-18: name 1–100 characters, deadline 0–168 hours, appointment length 5–240 minutes. */
export function validatePracticeSettings(
  input: PracticeSettingsInput,
): { errors: FieldErrors<keyof PracticeSettingsInput> } | { value: PracticeSettingsValue } {
  const errors: FieldErrors<keyof PracticeSettingsInput> = {};

  if (!input.practiceName) {
    errors.practiceName = 'Bitte geben Sie den Namen der Praxis ein.';
  } else if (input.practiceName.length > DISPLAY_NAME_MAX_LENGTH) {
    errors.practiceName = `Bitte verwenden Sie höchstens ${DISPLAY_NAME_MAX_LENGTH} Zeichen.`;
  } else if (DISPLAY_NAME_FORBIDDEN.test(input.practiceName)) {
    errors.practiceName = 'Spitze Klammern (< >) sind nicht erlaubt.';
  }

  const hours = wholeNumberIn(input.cancellationDeadlineHours.trim(), 0, 168);
  if (hours === undefined) {
    errors.cancellationDeadlineHours = 'Bitte geben Sie eine ganze Zahl von 0 bis 168 ein.';
  }
  const minutes = wholeNumberIn(input.appointmentMinutes.trim(), 5, 240);
  if (minutes === undefined) {
    errors.appointmentMinutes = 'Bitte geben Sie eine ganze Zahl von 5 bis 240 ein.';
  }

  if (hours === undefined || minutes === undefined || Object.keys(errors).length > 0) {
    return { errors };
  }
  return {
    value: {
      practiceName: input.practiceName,
      cancellationDeadlineHours: hours,
      appointmentMinutes: minutes,
    },
  };
}
