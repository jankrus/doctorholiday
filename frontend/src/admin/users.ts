import { api, type Role } from '../api/client';
import { ApiRequestError } from '../api/errors';
import type { components } from '../api/schema';

export type User = components['schemas']['User'];
export type UserPage = components['schemas']['UserPage'];
export type PracticeRole = components['schemas']['PracticeRole'];
export type Invitation = components['schemas']['InvitationCreated'];

export const PAGE_SIZE = 20;

/** The roles an invitation or a role change can give (a patient account is never promoted, BR-02). */
export const PRACTICE_ROLES: PracticeRole[] = ['STAFF', 'DOCTOR', 'ADMIN'];

const ALL_ROLES: Role[] = ['PATIENT', 'STAFF', 'DOCTOR', 'ADMIN'];

export const ROLE_LABEL: Record<Role, string> = {
  PATIENT: 'Patientenkonto',
  STAFF: 'Praxisteam',
  DOCTOR: 'Ärztin oder Arzt',
  ADMIN: 'Administration',
};

export type StatusFilter = 'all' | 'active' | 'inactive';

export type UserFilter = { role?: Role; status: StatusFilter; offset: number };

/** The filter of the list from the query string; every unknown value falls back to "no filter". */
export function filterFromSearch(params: URLSearchParams): UserFilter {
  const role = params.get('role');
  const status = params.get('status');
  const offset = Number(params.get('offset'));
  return {
    role: ALL_ROLES.find((candidate) => candidate === role),
    status: status === 'active' || status === 'inactive' ? status : 'all',
    offset: Number.isSafeInteger(offset) && offset > 0 ? offset : 0,
  };
}

/** One page of accounts (A15), newest last as the server sorts them. */
export async function fetchUsers(filter: UserFilter): Promise<UserPage> {
  const { data, error } = await api.GET('/api/v1/users', {
    params: {
      query: {
        role: filter.role,
        isActive: filter.status === 'all' ? undefined : filter.status === 'active',
        limit: PAGE_SIZE,
        offset: filter.offset,
      },
    },
  });
  if (!data) throw new ApiRequestError(error);
  return data;
}

export type InvitationErrors = { email?: string; displayName?: string; role?: string };

export type InvitationInput = { email: string; displayName: string; role: string };

/**
 * The same limits as the contract (e-mail 3 to 254 characters, name 1 to 100 without control
 * characters or angle brackets). This only saves a round trip; the server decides.
 */
export function validateInvitation(
  input: InvitationInput,
):
  | { value: { email: string; displayName: string; role: PracticeRole } }
  | { errors: InvitationErrors } {
  const email = input.email.trim();
  const displayName = input.displayName.trim();
  const errors: InvitationErrors = {};

  if (!email) errors.email = 'Bitte geben Sie eine E-Mail-Adresse ein.';
  else if (email.length > 254 || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email))
    errors.email = 'Bitte geben Sie eine gültige E-Mail-Adresse ein.';

  if (!displayName) errors.displayName = 'Bitte geben Sie den Namen ein.';
  else if (displayName.length > 100)
    errors.displayName = 'Der Name darf höchstens 100 Zeichen lang sein.';
  // eslint-disable-next-line no-control-regex -- the contract forbids control characters
  else if (/[\x00-\x1F\x7F<>]/.test(displayName))
    errors.displayName = 'Der Name enthält Zeichen, die nicht erlaubt sind.';

  const role = PRACTICE_ROLES.find((candidate) => candidate === input.role);
  if (!role) errors.role = 'Bitte wählen Sie eine Rolle.';

  if (Object.keys(errors).length > 0 || !role) return { errors };
  return { value: { email, displayName, role } };
}

/** The name of an account, or its e-mail address while it has none (older accounts). */
export function userName(user: Pick<User, 'displayName' | 'email'>): string {
  return user.displayName?.trim() || user.email;
}
