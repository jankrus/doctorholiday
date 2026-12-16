import { api } from '../api/client';
import { ApiRequestError } from '../api/errors';
import type { components } from '../api/schema';
import { addDays, isDateKey, startOfDay } from '../appointments/time';

export type AuditEvent = components['schemas']['AuditEvent'];
export type AuditEventPage = components['schemas']['AuditEventPage'];
export type AuditAction = components['schemas']['AuditAction'];
export type AuditOutcome = components['schemas']['AuditOutcome'];

export const AUDIT_PAGE_SIZE = 20;
/** The contract's maximum `offset` (`Offset` in openapi.yaml); older entries are reached by date. */
export const MAX_AUDIT_OFFSET = 10000;

/** German names of the audited actions (BR-19); the Record type fails when the contract adds one. */
export const AUDIT_ACTION_LABEL: Record<AuditAction, string> = {
  USER_REGISTERED: 'Registrierung',
  INVITATION_CREATED: 'Einladung erstellt',
  INVITATION_ACCEPTED: 'Einladung angenommen',
  LOGIN: 'Anmeldung',
  LOGOUT: 'Abmeldung',
  MFA_ENROLLED: 'Zweiter Faktor eingerichtet',
  MFA_VERIFIED: 'Zweiter Faktor bestätigt',
  MFA_RECOVERY_CODE_USED: 'Wiederherstellungscode verwendet',
  MFA_RESET: 'Zweiter Faktor zurückgesetzt',
  ADMIN_BOOTSTRAPPED: 'Erste Administration angelegt',
  PASSWORD_CHANGED: 'Passwort geändert',
  ACCOUNT_DELETED: 'Konto gelöscht',
  ROLE_CHANGED: 'Rolle geändert',
  USER_DEACTIVATED: 'Konto deaktiviert',
  USER_REACTIVATED: 'Konto wieder aktiviert',
  PASSWORD_RESET_CODE_ISSUED: 'Passwort-Code ausgestellt',
  PASSWORD_RESET: 'Passwort zurückgesetzt',
  WORKING_HOURS_CHANGED: 'Arbeitszeiten geändert',
  ABSENCE_CREATED: 'Abwesenheit eingetragen',
  ABSENCE_DELETED: 'Abwesenheit entfernt',
  APPOINTMENT_BOOKED: 'Termin gebucht',
  APPOINTMENT_RESCHEDULED: 'Termin verschoben',
  APPOINTMENT_CANCELLED: 'Termin abgesagt',
  APPOINTMENT_ACCESS_GRANTED: 'Terminzugriff freigeschaltet',
  APPOINTMENT_ACCESS_EXPIRED: 'Terminzugriff abgelaufen',
  APPOINTMENT_DATA_ACCESSED: 'Termindaten eingesehen',
  SETTINGS_UPDATED: 'Praxiseinstellungen geändert',
  ACCESS_DENIED: 'Zugriff verweigert',
};

export const AUDIT_OUTCOME_LABEL: Record<AuditOutcome, string> = {
  SUCCESS: 'Erfolgreich',
  FAILURE: 'Fehlgeschlagen',
  DENIED: 'Verweigert',
};

const ACTIONS = Object.keys(AUDIT_ACTION_LABEL) as AuditAction[];
const OUTCOMES = Object.keys(AUDIT_OUTCOME_LABEL) as AuditOutcome[];
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/**
 * A practice day the log can be filtered by: a real `YYYY-MM-DD` from 1900 on. Years 0-99 would turn
 * into 19xx in `Date.UTC`, and a date field reports them while a year is still being typed (0002, 0020).
 */
export function isAuditDay(value: string): boolean {
  return isDateKey(value) && value >= '1900-01-01';
}

/** `from` and `to` are practice days (`YYYY-MM-DD`), both included. */
export type AuditFilter = {
  action?: AuditAction;
  outcome?: AuditOutcome;
  actor?: string;
  from?: string;
  to?: string;
  offset: number;
};

/** The filter of the log from the query string; every unknown value falls back to "no filter". */
export function auditFilterFromSearch(params: URLSearchParams): AuditFilter {
  const action = params.get('action');
  const outcome = params.get('outcome');
  const actor = params.get('actor') ?? '';
  const from = params.get('from') ?? '';
  const to = params.get('to') ?? '';
  const offset = Number(params.get('offset'));
  return {
    action: ACTIONS.find((candidate) => candidate === action),
    outcome: OUTCOMES.find((candidate) => candidate === outcome),
    actor: UUID.test(actor) ? actor : undefined,
    from: isAuditDay(from) ? from : undefined,
    to: isAuditDay(to) ? to : undefined,
    offset: Number.isSafeInteger(offset) && offset > 0 && offset <= MAX_AUDIT_OFFSET ? offset : 0,
  };
}

/** A range that ends before it starts is not sent; the page shows this text instead. */
export function auditRangeError(filter: AuditFilter): string | undefined {
  return filter.from && filter.to && filter.to < filter.from
    ? 'Das Enddatum liegt vor dem Startdatum.'
    : undefined;
}

/** One page of the log (A21), newest first as the server sorts it. */
export async function fetchAuditEvents(filter: AuditFilter): Promise<AuditEventPage> {
  const { data, error } = await api.GET('/api/v1/audit-events', {
    params: {
      query: {
        action: filter.action,
        outcome: filter.outcome,
        actorId: filter.actor,
        from: filter.from ? startOfDay(filter.from).toISOString() : undefined,
        // The contract's `to` is exclusive: the start of the day after the last one shown.
        to: filter.to ? startOfDay(addDays(filter.to, 1)).toISOString() : undefined,
        limit: AUDIT_PAGE_SIZE,
        offset: filter.offset,
      },
    },
  });
  if (!data) throw new ApiRequestError(error);
  return data;
}

/**
 * The last 8 characters of a UUID: enough to tell entries apart on screen. The end, not the start,
 * because fixed IDs (seed data, mock) differ only there; random IDs differ everywhere.
 */
export function shortId(id: string): string {
  return id.slice(-8);
}

const TARGET_LABEL: Record<string, string> = {
  user: 'Konto',
  appointment: 'Termin',
  absence: 'Abwesenheit',
  admin_access_grant: 'Terminzugriff',
};

/** `<type>:<uuid>` as a German type name and a short ID; the log holds no personal data. */
export function describeTarget(target: string | undefined): string | undefined {
  if (!target) return undefined;
  const [type = '', id = ''] = target.split(':');
  return `${TARGET_LABEL[type] ?? type} ${shortId(id)}`;
}
