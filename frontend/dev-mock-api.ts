import type { IncomingMessage, ServerResponse } from 'node:http';
import type { Plugin } from 'vite';
import { addDays, dateKey, startOfDay } from './src/appointments/time.ts';

// Dev server only (`apply: 'serve'`, never part of the build): answers /api while no backend runs,
// so the pages can be viewed and the auth flows clicked through. The frontend code is unchanged
// and talks to it like to the backend. All values are dummies; nothing is checked for real.
// Pick a session directly with http://localhost:5173/__mock/session?as=<one of SESSIONS>.

type Role = 'PATIENT' | 'STAFF' | 'DOCTOR' | 'ADMIN';
type Session = Record<string, unknown>;

const active = (role: string, email = `${role.toLowerCase()}@example.test`) => ({
  state: 'ACTIVE',
  user: {
    id: '00000000-0000-4000-8000-000000000001',
    email,
    // A name only for patients, so the header also shows the e-mail fallback for other roles.
    ...(role === 'PATIENT' ? { displayName: 'Erika Mustermann' } : {}),
    role,
    mfaEnabled: role !== 'PATIENT',
  },
});

const DOCTOR_A_ID = '00000000-0000-4000-8000-0000000000d1';

const SESSIONS: Record<string, Session | null> = {
  none: null,
  MFA_PENDING: { state: 'MFA_PENDING' },
  MFA_ENROLLMENT_REQUIRED: { state: 'MFA_ENROLLMENT_REQUIRED' },
  PATIENT: active('PATIENT'),
  PATIENT_MFA_OFFER: {
    ...active('PATIENT'),
    user: { ...active('PATIENT').user, mfaOfferPending: true },
  },
  STAFF: active('STAFF'),
  // The doctor of the staff page (#176) is the first doctor of the list, as in the backend.
  DOCTOR: { ...active('DOCTOR'), user: { ...active('DOCTOR').user, id: DOCTOR_A_ID } },
  ADMIN: active('ADMIN'),
  ADMIN_SETUP: { ...active('ADMIN'), setupRequired: true },
};

// Well-known example secret from TOTP documentation; not a real credential.
const SECRET = 'JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP';
const RECOVERY_CODES = [
  'k7m2p-q4x5z',
  'abcde-fghij',
  'mnopq-rstuv',
  'wxyz2-34567',
  'qwert-zuiop',
  'asdfg-hjklm',
  'yxcvb-nmqwe',
  'pomnb-vcxyl',
  'kjhgf-dsaqw',
  'zt5r4-e3w2q',
];

function sendJson(res: ServerResponse, status: number, body: object) {
  res.statusCode = status;
  res.setHeader('Content-Type', 'application/json');
  res.end(JSON.stringify(body));
}

function sendEmpty(res: ServerResponse, status: number) {
  res.statusCode = status;
  res.end();
}

const apiError = (code: string, message: string) => ({
  error: { code, message, requestId: '00000000-0000-4000-8000-000000000000' },
});

async function readJson(req: IncomingMessage): Promise<Record<string, unknown>> {
  const chunks: Buffer[] = [];
  for await (const chunk of req) chunks.push(chunk as Buffer);
  try {
    return JSON.parse(Buffer.concat(chunks).toString('utf8') || '{}');
  } catch {
    return {};
  }
}

// Appointments (#25): two doctors with working hours Monday to Friday, 08:00-12:00 and 14:00-17:00
// practice time, like the backend's seed data. Times at minute 45 are "taken by someone else" when
// booked, so the 409 handling can be tried out.
const DOCTOR_A = { id: DOCTOR_A_ID, displayName: 'Dr. Anna Berger' };
const DOCTOR_B = { id: '00000000-0000-4000-8000-0000000000d2', displayName: 'Dr. Mehmet Yilmaz' };
const DOCTORS = [DOCTOR_A, DOCTOR_B];
type MockHours = { weekday: number; startTime: string; endTime: string };
type MockAbsence = {
  id: string;
  doctor: { id: string; displayName: string };
  startsAt: string;
  endsAt: string;
};

/** Monday to Friday 08:00-12:00 and 14:00-17:00; doctor 2 does not work on Wednesdays. */
function seedHours(doctorId: string): MockHours[] {
  return [1, 2, 3, 4, 5]
    .filter((weekday) => !(doctorId === DOCTOR_B.id && weekday === 3))
    .flatMap((weekday) => [
      { weekday, startTime: '08:00', endTime: '12:00' },
      { weekday, startTime: '14:00', endTime: '17:00' },
    ]);
}

const toMs = (time: string) => {
  const [hours = 0, minutes = 0] = time.split(':').map(Number);
  return hours * HOUR + minutes * MINUTE;
};
const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

type MockAppointment = {
  id: string;
  status: 'BOOKED' | 'CANCELLED';
  reason: string;
  doctor: { id: string; displayName: string };
  startsAt: string;
  endsAt: string;
  bookedBy: 'PATIENT' | 'PRACTICE';
  createdAt: string;
  cancelledAt?: string;
  cancelledBy?: 'PATIENT' | 'PRACTICE';
  // Who the appointment is for (#212): a patient account or a guest (BR-24). Only the practice
  // sees these fields; the patient's own view leaves them out, as the backend does.
  patient?: { id: string; deleted: boolean; email?: string; displayName?: string };
  guest?: { name: string; phone: string };
};

// Patient accounts the practice can book for by e-mail (#212). The first one is the signed-in
// patient of `?as=PATIENT`.
const PATIENTS = [
  {
    id: '00000000-0000-4000-8000-0000000000c1',
    deleted: false,
    email: 'patient@example.test',
    displayName: 'Erika Mustermann',
  },
  {
    id: '00000000-0000-4000-8000-0000000000c2',
    deleted: false,
    email: 'max@example.test',
    displayName: 'Max Muster',
  },
];
const [ERIKA, MAX] = PATIENTS;
const E164 = /^\+[1-9][0-9]{6,14}$/;

/**
 * The patient account of a signed-in patient. The login accepts any other address as a patient, so
 * an address that is not in `PATIENTS` yet is added on first use: it can book, sees its own
 * appointments, keeps one ID for the limit of five, and the practice can then book for it too.
 */
function patientAccount(email: string): (typeof PATIENTS)[number] {
  let patient = PATIENTS.find((p) => p.email === email);
  if (!patient) {
    patient = { id: crypto.randomUUID(), deleted: false, email, displayName: email };
    PATIENTS.push(patient);
  }
  return patient;
}

/** The patient's own view of an appointment: without `patient` and `guest`. */
function ownView(appointment: MockAppointment): MockAppointment {
  const own = { ...appointment };
  delete own.patient;
  delete own.guest;
  return own;
}

/** Every start time of a doctor with `hours` in [from, to), ignoring bookings and absences. */
function workingStarts(hours: MockHours[], from: Date, to: Date, minutes: number): Date[] {
  const starts: Date[] = [];
  for (let day = dateKey(from); startOfDay(day) < to; day = addDays(day, 1)) {
    const utcDay = new Date(`${day}T12:00:00Z`).getUTCDay();
    const weekday = utcDay === 0 ? 7 : utcDay; // ISO weekday, as in the contract
    const midnight = startOfDay(day).getTime();
    for (const entry of hours.filter((h) => h.weekday === weekday)) {
      // Local hours from midnight; days with a DST change are close enough for a mock.
      for (
        let t = toMs(entry.startTime);
        t + minutes * MINUTE <= toMs(entry.endTime);
        t += minutes * MINUTE
      ) {
        const start = new Date(midnight + t);
        if (start >= from && start < to) starts.push(start);
      }
    }
  }
  return starts;
}

// Answers `409 CONFLICT` when someone accepts an invitation with it (#179).
const DEMO_INVITATION_TOKEN = 'Demo-Token-'.padEnd(43, '0');

// Accounts of the admin page (#177): the signed-in admin, the practice team, two doctors (one
// deactivated) and 22 patients, so the paging and the filters have something to do.
type MockUser = {
  id: string;
  email: string;
  displayName?: string;
  role: Role;
  isActive: boolean;
  mfaEnabled: boolean;
  createdAt: string;
};

function seedUsers(): MockUser[] {
  const day = 24 * 60 * 60 * 1000;
  const make = (n: number, role: Role, name: string | undefined, isActive = true): MockUser => ({
    id: `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`,
    email: `${(name ?? `konto${n}`).toLowerCase().replace(/[^a-z0-9]+/g, '.')}@example.test`,
    ...(name ? { displayName: name } : {}),
    role,
    isActive,
    mfaEnabled: role !== 'PATIENT',
    createdAt: new Date(Date.now() - (60 - n) * day).toISOString(),
  });
  return [
    { ...make(1, 'ADMIN', 'Praxis Administration'), email: 'admin@example.test' },
    make(11, 'STAFF', 'Sabine Wagner'),
    make(12, 'DOCTOR', 'Dr. Anna Berger'),
    make(13, 'DOCTOR', 'Dr. Mehmet Yilmaz', false),
    ...Array.from({ length: 22 }, (_, i) => make(100 + i, 'PATIENT', `Patientin Nr ${i + 1}`)),
  ];
}

// Audit log of the admin page (#226): about 30 events of the last two weeks, newest first, so the
// filters and the paging have something to do. IDs only, as in the backend (no personal data).
type MockAuditEvent = {
  id: string;
  actorId?: string;
  action: string;
  target?: string;
  ip?: string;
  timestamp: string;
  outcome: 'SUCCESS' | 'FAILURE' | 'DENIED';
};

const mockUserId = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`;

function seedAuditEvents(): MockAuditEvent[] {
  const pattern: [string, MockAuditEvent['outcome'], number | null, string | null][] = [
    ['LOGIN', 'SUCCESS', 11, 'user:11'],
    ['WORKING_HOURS_CHANGED', 'SUCCESS', 11, 'user:12'],
    ['APPOINTMENT_BOOKED', 'SUCCESS', 100, 'appointment:a1'],
    ['LOGIN', 'FAILURE', null, null],
    ['ACCESS_DENIED', 'DENIED', 101, 'user:101'],
    ['ABSENCE_CREATED', 'SUCCESS', 12, 'absence:b1'],
    ['APPOINTMENT_CANCELLED', 'SUCCESS', 102, 'appointment:a2'],
    ['LOGOUT', 'SUCCESS', 12, 'user:12'],
    ['ROLE_CHANGED', 'SUCCESS', 1, 'user:13'],
    ['MFA_VERIFIED', 'SUCCESS', 1, 'user:1'],
  ];
  const now = Date.now();
  return Array.from({ length: 30 }, (_, i) => {
    const [action, outcome, actor, target] = pattern[i % pattern.length] as (typeof pattern)[0];
    const [type, ref] = (target ?? ':').split(':');
    const targetId =
      type === 'user'
        ? mockUserId(Number(ref))
        : `00000000-0000-4000-8000-0000000000${ref}`.slice(0, 36);
    return {
      id: `00000000-0000-4000-8000-0000000e${String(i).padStart(4, '0')}`,
      ...(actor !== null ? { actorId: mockUserId(actor) } : {}),
      action,
      ...(target ? { target: `${type}:${targetId}` } : {}),
      ip: `10.0.0.${(i % 7) + 2}`,
      timestamp: new Date(now - (i + 1) * 11 * HOUR).toISOString(),
      outcome,
    };
  });
}

/** One absence of doctor 2 next week, so the list on the staff page is not empty. */
function seedAbsences(): MockAbsence[] {
  const today = dateKey(new Date());
  return [
    {
      id: crypto.randomUUID(),
      doctor: DOCTOR_B,
      startsAt: startOfDay(addDays(today, 7)).toISOString(),
      endsAt: startOfDay(addDays(today, 10)).toISOString(),
    },
  ];
}

function seedAppointments(minutes: number): MockAppointment[] {
  const now = Date.now();
  const at = (days: number, hour: number) =>
    new Date(startOfDay(addDays(dateKey(new Date(now)), days)).getTime() + hour * HOUR);
  const make = (
    id: number,
    start: Date,
    doctor: number,
    reason: string,
    extra: Partial<MockAppointment> = {},
  ): MockAppointment => ({
    // a1 … a9, then aa, ab …: always a valid UUID.
    id: `00000000-0000-4000-8000-0000000000${(0xa0 + id).toString(16)}`,
    status: 'BOOKED',
    reason,
    doctor: doctor === 1 ? DOCTOR_B : DOCTOR_A,
    startsAt: start.toISOString(),
    endsAt: new Date(start.getTime() + minutes * MINUTE).toISOString(),
    bookedBy: 'PATIENT',
    createdAt: new Date(now - 7 * DAY).toISOString(),
    patient: ERIKA,
    ...extra,
  });
  return [
    make(1, at(1, 9), 0, 'CHECKUP'), // within the 24-hour deadline: locked
    make(2, at(6, 10.5), 1, 'BLOOD_TEST_FASTING'),
    make(3, at(13, 15), 0, 'FOLLOW_UP', { bookedBy: 'PRACTICE' }),
    make(4, at(-12, 8.25), 1, 'VACCINATION'),
    make(5, at(9, 11), 0, 'CONSULTATION', {
      status: 'CANCELLED',
      cancelledAt: new Date(now - DAY).toISOString(),
      cancelledBy: 'PRACTICE',
    }),
    make(6, at(-41, 14.5), 0, 'BLOOD_TEST'),
    make(7, at(-63, 10), 0, 'CONSULTATION', {
      status: 'CANCELLED',
      cancelledAt: new Date(now - 65 * DAY).toISOString(),
      cancelledBy: 'PATIENT',
    }),
    make(8, at(-118, 9.25), 1, 'PRESCRIPTION'),
    make(9, at(-390, 8.5), 0, 'CHECKUP'),
    // Appointments of other people, only in the practice's list (#212): another patient, two
    // guests booked by phone, and a patient who has deleted the account.
    make(10, at(2, 10), 0, 'VACCINATION', { patient: MAX }),
    make(11, at(2, 14.5), 1, 'PRESCRIPTION', {
      patient: undefined,
      guest: { name: 'Hans Gast', phone: '+491701234567' },
      bookedBy: 'PRACTICE',
    }),
    make(12, at(3, 8.5), 0, 'CHECKUP', {
      patient: undefined,
      guest: { name: 'Lena Anrufer', phone: '+4930123456789' },
      bookedBy: 'PRACTICE',
    }),
    make(13, at(4, 11), 1, 'FOLLOW_UP', {
      patient: { id: '00000000-0000-4000-8000-0000000000c3', deleted: true },
    }),
  ];
}

export function mockApi(): Plugin {
  let session: Session | null = null;
  // Role the session gets once the MFA step is done.
  let pendingRole: Role = 'PATIENT';
  let setupDone = false;
  // Per patient e-mail, like `user.mfa_offer_declined_at` per account: optional MFA offer
  // (BR-26) still open (default for every new address), declined, or MFA enabled.
  const patientMfa = new Map<string, 'offer' | 'declined' | 'enabled'>();
  let currentEmail = '';
  let secretPending = false;
  let settings = {
    practiceName: 'Doctor Holiday',
    cancellationDeadlineHours: 24,
    appointmentMinutes: 15,
    updatedAt: new Date().toISOString(),
  };

  let appointments = seedAppointments(settings.appointmentMinutes);
  // Working hours and absences of the staff page (#176), by doctor; the patient pages offer only
  // times that these allow.
  let hours: Record<string, MockHours[]> = {};
  let absences: MockAbsence[] = seedAbsences();
  // Times someone else "booked" after a simulated conflict.
  const takenByOthers = new Set<string>();

  const isFree = (doctorId: string, start: Date, ignoreId?: string) => {
    const end = start.getTime() + settings.appointmentMinutes * MINUTE;
    return (
      !takenByOthers.has(`${doctorId}|${start.toISOString()}`) &&
      !appointments.some(
        (a) =>
          a.id !== ignoreId &&
          a.status === 'BOOKED' &&
          a.doctor.id === doctorId &&
          new Date(a.startsAt).getTime() < end &&
          new Date(a.endsAt).getTime() > start.getTime(),
      )
    );
  };

  const hoursOf = (doctorId: string) => (hours[doctorId] ??= seedHours(doctorId));
  const absent = (doctorId: string, start: Date) =>
    absences.some(
      (a) =>
        a.doctor.id === doctorId &&
        new Date(a.startsAt).getTime() <=
          start.getTime() + settings.appointmentMinutes * MINUTE - 1 &&
        new Date(a.endsAt).getTime() > start.getTime(),
    );

  const isOffered = (doctorId: string, start: Date, ignoreId?: string) =>
    start.getTime() > Date.now() &&
    start.getTime() <= Date.now() + 365 * DAY &&
    workingStarts(
      hoursOf(doctorId),
      start,
      new Date(start.getTime() + 1),
      settings.appointmentMinutes,
    ).length === 1 &&
    !absent(doctorId, start) &&
    isFree(doctorId, start, ignoreId);

  const page = <T>(items: T[], query: URLSearchParams) => {
    const limit = Number(query.get('limit') ?? 20);
    const offset = Number(query.get('offset') ?? 0);
    return { items: items.slice(offset, offset + limit), limit, offset, total: items.length };
  };

  // Accounts made by accepting an invitation (#179) survive a session switch, like the open invitations
  // (their tokens and addresses), so the admin page can show them afterwards.
  const acceptedUsers: MockUser[] = [];
  let users: MockUser[] = seedUsers();
  const invitedEmails = new Set<string>();
  // Open invitations by token (A16, A02): a token is single use, like the backend's.
  const invitationTokens = new Map<string, { email: string; role: Role }>();
  let auditEvents: MockAuditEvent[] = seedAuditEvents();
  // What the admin does in the mock shows up in the log at once.
  const audit = (action: string, targetUserId?: string) =>
    auditEvents.unshift({
      id: crypto.randomUUID(),
      actorId: (session?.user as { id?: string } | undefined)?.id,
      action,
      ...(targetUserId ? { target: `user:${targetUserId}` } : {}),
      ip: '127.0.0.1',
      timestamp: new Date().toISOString(),
      outcome: 'SUCCESS',
    });

  const patientSession = () => (session?.user as { role?: Role } | undefined)?.role === 'PATIENT';

  const deadlinePassed = (a: MockAppointment) =>
    Date.now() > new Date(a.startsAt).getTime() - settings.cancellationDeadlineHours * HOUR;

  const activeSession = (role: Role): Session => {
    const session = active(role, currentEmail || undefined);
    if (role === 'PATIENT') {
      const mfa = patientMfa.get(currentEmail) ?? 'offer';
      session.user.mfaEnabled = mfa === 'enabled';
      if (mfa === 'offer') Object.assign(session.user, { mfaOfferPending: true });
    }
    return { ...session, ...(role === 'ADMIN' && !setupDone ? { setupRequired: true } : {}) };
  };

  return {
    name: 'doctorholiday-mock-api',
    apply: 'serve',
    configureServer(server) {
      server.middlewares.use('/__mock/session', (req, res) => {
        const value = new URL(req.url ?? '/', 'http://mock').searchParams.get('as') ?? '';
        if (!(value in SESSIONS)) {
          res.statusCode = 400;
          res.end(`Unknown session. Use ?as=${Object.keys(SESSIONS).join('|')}`);
          return;
        }
        session = SESSIONS[value] ?? null;
        appointments = seedAppointments(settings.appointmentMinutes);
        takenByOthers.clear();
        users = [...seedUsers(), ...acceptedUsers];
        auditEvents = seedAuditEvents();
        hours = {};
        absences = seedAbsences();
        if (value === 'ADMIN' || value === 'ADMIN_SETUP') setupDone = value === 'ADMIN';
        currentEmail = value.startsWith('PATIENT') ? 'patient@example.test' : '';
        if (value === 'PATIENT_MFA_OFFER') patientMfa.set(currentEmail, 'offer');
        if (value === 'PATIENT') patientMfa.set(currentEmail, 'declined');
        pendingRole = value === 'MFA_PENDING' ? 'DOCTOR' : 'ADMIN';
        res.statusCode = 302;
        res.setHeader('Location', '/');
        res.end();
      });

      server.middlewares.use('/api', async (req, res) => {
        const { pathname, searchParams: query } = new URL(req.url ?? '/', 'http://mock');
        const action = /^\/v1\/appointments\/([0-9a-f-]{36})\/(cancel|reschedule)$/.exec(pathname);
        const userRoute =
          /^\/v1\/users\/([0-9a-f-]{36})\/(role|deactivate|reactivate|mfa\/reset)$/.exec(pathname);
        const doctorRoute = /^\/v1\/doctors\/([0-9a-f-]{36})\/(schedule|working-hours)$/.exec(
          pathname,
        );
        const absenceRoute = /^\/v1\/absences\/([0-9a-f-]{36})$/.exec(pathname);
        const route = action
          ? `${req.method} /v1/appointments/{id}/${action[2]}`
          : userRoute
            ? `${req.method} /v1/users/{id}/${userRoute[2]}`
            : doctorRoute
              ? `${req.method} /v1/doctors/{id}/${doctorRoute[2]}`
              : absenceRoute
                ? `${req.method} /v1/absences/{id}`
                : `${req.method} ${pathname}`;
        const role = (session?.user as { role?: Role; id?: string } | undefined)?.role;
        const userId = (session?.user as { id?: string } | undefined)?.id;
        const staffRole = role === 'STAFF' || role === 'DOCTOR' || role === 'ADMIN';
        // A doctor reaches only their own schedule (x-own-only); another ID answers 404.
        const reachable = (doctorId: string | undefined) =>
          DOCTORS.find((d) => d.id === doctorId && (role !== 'DOCTOR' || d.id === userId));
        const scheduleOf = (doctor: { id: string; displayName: string }) => ({
          doctor,
          workingHours: hoursOf(doctor.id),
          absences: absences
            .filter((a) => a.doctor.id === doctor.id && a.endsAt > new Date().toISOString())
            .sort((a, b) => a.startsAt.localeCompare(b.startsAt)),
        });
        const isAdmin = (session?.user as { role?: Role } | undefined)?.role === 'ADMIN';
        const activeAdmins = () => users.filter((u) => u.role === 'ADMIN' && u.isActive);
        const lastAdmin = (user: MockUser) =>
          user.isActive && activeAdmins().length === 1 && user.role === 'ADMIN';

        switch (route) {
          case 'GET /v1/doctors':
            sendJson(res, 200, page(DOCTORS, query));
            return;

          case 'GET /v1/doctors/{id}/schedule': {
            const doctor = reachable(doctorRoute?.[1]);
            if (!staffRole) sendJson(res, 403, apiError('FORBIDDEN', 'Not allowed.'));
            else if (!doctor) sendJson(res, 404, apiError('NOT_FOUND', 'Not found.'));
            else sendJson(res, 200, scheduleOf(doctor));
            return;
          }

          case 'PUT /v1/doctors/{id}/working-hours': {
            const doctor = reachable(doctorRoute?.[1]);
            const body = (await readJson(req)) as { entries?: MockHours[] };
            const entries = body.entries ?? [];
            const sorted = [...entries].sort(
              (a, b) => a.weekday - b.weekday || a.startTime.localeCompare(b.startTime),
            );
            const overlaps = sorted.some((e, i) => {
              const before = sorted[i - 1];
              return before && before.weekday === e.weekday && e.startTime < before.endTime;
            });
            if (!staffRole) sendJson(res, 403, apiError('FORBIDDEN', 'Not allowed.'));
            else if (!doctor) sendJson(res, 404, apiError('NOT_FOUND', 'Not found.'));
            else if (overlaps) sendJson(res, 409, apiError('WORKING_HOURS_OVERLAP', 'Overlap.'));
            else {
              hours[doctor.id] = sorted;
              sendJson(res, 200, scheduleOf(doctor));
            }
            return;
          }

          case 'POST /v1/absences': {
            const body = (await readJson(req)) as Record<string, string>;
            const doctor = reachable(role === 'DOCTOR' ? (body.doctorId ?? userId) : body.doctorId);
            if (!staffRole) {
              sendJson(res, 403, apiError('FORBIDDEN', 'Not allowed.'));
            } else if (!doctor) {
              sendJson(res, 404, apiError('NOT_FOUND', 'Not found.'));
            } else if (
              appointments.some(
                (a) =>
                  a.status === 'BOOKED' &&
                  a.doctor.id === doctor.id &&
                  a.startsAt < (body.endsAt ?? '') &&
                  a.endsAt > (body.startsAt ?? ''),
              )
            ) {
              sendJson(res, 409, apiError('ABSENCE_HAS_APPOINTMENTS', 'Appointments.'));
            } else {
              const absence: MockAbsence = {
                id: crypto.randomUUID(),
                doctor,
                startsAt: new Date(body.startsAt ?? '').toISOString(),
                endsAt: new Date(body.endsAt ?? '').toISOString(),
              };
              absences.push(absence);
              sendJson(res, 201, absence);
            }
            return;
          }

          case 'DELETE /v1/absences/{id}': {
            const absence = absences.find((a) => a.id === absenceRoute?.[1]);
            if (!staffRole) {
              sendJson(res, 403, apiError('FORBIDDEN', 'Not allowed.'));
            } else if (!absence || !reachable(absence.doctor.id)) {
              sendJson(res, 404, apiError('NOT_FOUND', 'Not found.'));
            } else {
              absences = absences.filter((a) => a !== absence);
              res.statusCode = 204;
              res.end();
            }
            return;
          }

          case 'GET /v1/availability': {
            const from = new Date(query.get('from') ?? '');
            const to = new Date(query.get('to') ?? '');
            if (
              Number.isNaN(from.getTime()) ||
              Number.isNaN(to.getTime()) ||
              to <= from ||
              to.getTime() - from.getTime() > 31 * DAY
            ) {
              sendJson(res, 422, apiError('VALIDATION_ERROR', 'Invalid range.'));
              return;
            }
            const doctorId = query.get('doctorId');
            const minutes = settings.appointmentMinutes;
            const times = DOCTORS.filter((d) => !doctorId || d.id === doctorId)
              .flatMap((doctor) =>
                workingStarts(hoursOf(doctor.id), from, to, minutes)
                  .filter((start) => isOffered(doctor.id, start))
                  .map((start) => ({
                    doctor,
                    startsAt: start.toISOString(),
                    endsAt: new Date(start.getTime() + minutes * MINUTE).toISOString(),
                  })),
              )
              .sort(
                (a, b) =>
                  a.startsAt.localeCompare(b.startsAt) ||
                  a.doctor.displayName.localeCompare(b.doctor.displayName),
              );
            sendJson(res, 200, page(times, query));
            return;
          }

          case 'GET /v1/appointments/me': {
            const status = query.get('status');
            const from = query.get('from');
            const to = query.get('to');
            const items = appointments
              .filter(
                (a) =>
                  a.patient?.email === currentEmail &&
                  (!status || a.status === status) &&
                  (!from || a.startsAt >= new Date(from).toISOString()) &&
                  (!to || a.startsAt < new Date(to).toISOString()),
              )
              .sort((a, b) => a.startsAt.localeCompare(b.startsAt))
              .map(ownView);
            sendJson(res, 200, page(items, query));
            return;
          }

          // All appointments of the practice (A12, #212), with the patient or guest. An admin
          // would need an active time-limited grant (BR-17), which the mock does not offer.
          case 'GET /v1/appointments': {
            if (role === 'ADMIN') {
              sendJson(res, 403, apiError('ACCESS_GRANT_REQUIRED', 'Grant required.'));
              return;
            }
            if (role !== 'STAFF' && role !== 'DOCTOR') {
              sendJson(res, 403, apiError('FORBIDDEN', 'Not allowed.'));
              return;
            }
            const status = query.get('status');
            const doctorId = query.get('doctorId');
            const from = query.get('from');
            const to = query.get('to');
            const items = appointments
              .filter(
                (a) =>
                  (!status || a.status === status) &&
                  (!doctorId || a.doctor.id === doctorId) &&
                  (!from || a.startsAt >= new Date(from).toISOString()) &&
                  (!to || a.startsAt < new Date(to).toISOString()),
              )
              .sort((a, b) => a.startsAt.localeCompare(b.startsAt));
            sendJson(res, 200, page(items, query));
            return;
          }

          case 'POST /v1/appointments': {
            const body = (await readJson(req)) as Record<string, unknown>;
            const doctor = DOCTORS.find((d) => d.id === body.doctorId);
            const start = new Date(String(body.startsAt ?? ''));
            const named = body.patientEmail !== undefined || body.guest !== undefined;
            // STAFF books for someone else (#212): exactly one of patientEmail and guest.
            const guest = body.guest as { name?: string; phone?: string } | undefined;
            const forPatient =
              role === 'STAFF'
                ? PATIENTS.find(
                    (p) =>
                      p.email ===
                      String(body.patientEmail ?? '')
                        .trim()
                        .toLowerCase(),
                  )
                : patientSession()
                  ? patientAccount(currentEmail)
                  : undefined;
            const party = (a: MockAppointment) =>
              guest ? a.guest?.phone === guest.phone : a.patient?.id === forPatient?.id;
            if (role !== 'STAFF' && !patientSession()) {
              sendJson(res, 403, apiError('FORBIDDEN', 'Not allowed.'));
            } else if (patientSession() && named) {
              sendJson(res, 403, apiError('FORBIDDEN', 'Not allowed.'));
            } else if (
              role === 'STAFF' &&
              ((body.patientEmail === undefined) === (guest === undefined) ||
                (guest !== undefined &&
                  (!guest.name?.trim() || !E164.test(String(guest.phone ?? '')))))
            ) {
              sendJson(res, 422, apiError('VALIDATION_ERROR', 'Invalid input.'));
            } else if (!doctor || (!guest && !forPatient)) {
              sendJson(res, 404, apiError('NOT_FOUND', 'Not found.'));
            } else if (
              appointments.filter(
                (a) =>
                  party(a) && a.status === 'BOOKED' && new Date(a.endsAt).getTime() > Date.now(),
              ).length >= 5
            ) {
              sendJson(res, 409, apiError('APPOINTMENT_LIMIT_REACHED', 'Limit reached.'));
            } else if (!isOffered(doctor.id, start)) {
              sendJson(res, 409, apiError('TIME_NOT_AVAILABLE', 'Not available.'));
            } else if (new Date(start).getUTCMinutes() === 45) {
              takenByOthers.add(`${doctor.id}|${start.toISOString()}`);
              sendJson(res, 409, apiError('TIME_ALREADY_BOOKED', 'Already booked.'));
            } else {
              const appointment: MockAppointment = {
                id: crypto.randomUUID(),
                status: 'BOOKED',
                reason: String(body.reason ?? 'OTHER'),
                doctor,
                startsAt: start.toISOString(),
                endsAt: new Date(
                  start.getTime() + settings.appointmentMinutes * MINUTE,
                ).toISOString(),
                bookedBy: role === 'STAFF' ? 'PRACTICE' : 'PATIENT',
                createdAt: new Date().toISOString(),
                ...(guest
                  ? { guest: { name: String(guest.name).trim(), phone: String(guest.phone) } }
                  : { patient: forPatient }),
              };
              appointments.push(appointment);
              sendJson(res, 201, role === 'STAFF' ? appointment : ownView(appointment));
            }
            return;
          }

          case 'POST /v1/appointments/{id}/cancel':
          case 'POST /v1/appointments/{id}/reschedule': {
            // The patient acts on own appointments until the deadline; staff and doctors on all
            // of them until the start (BR-11, BR-22, #212).
            const practice = role === 'STAFF' || role === 'DOCTOR';
            const appointment = appointments.find(
              (a) => a.id === action?.[1] && (practice || a.patient?.email === currentEmail),
            );
            const view = (a: MockAppointment) => (practice ? a : ownView(a));
            if ((!patientSession() && !practice) || !appointment) {
              sendJson(res, 404, apiError('NOT_FOUND', 'Not found.'));
              return;
            }
            const started = new Date(appointment.startsAt).getTime() <= Date.now();
            if (appointment.status !== 'BOOKED' || started) {
              const code =
                action?.[2] === 'cancel'
                  ? 'APPOINTMENT_NOT_CANCELLABLE'
                  : 'APPOINTMENT_NOT_RESCHEDULABLE';
              sendJson(res, 409, apiError(code, 'Not possible.'));
              return;
            }
            if (!practice && deadlinePassed(appointment)) {
              sendJson(res, 409, apiError('CANCELLATION_DEADLINE_PASSED', 'Too late.'));
              return;
            }
            if (action?.[2] === 'cancel') {
              Object.assign(appointment, {
                status: 'CANCELLED',
                cancelledAt: new Date().toISOString(),
                cancelledBy: practice ? 'PRACTICE' : 'PATIENT',
              });
              sendJson(res, 200, view(appointment));
              return;
            }
            const body = (await readJson(req)) as Record<string, string>;
            const doctor = DOCTORS.find((d) => d.id === (body.doctorId ?? appointment.doctor.id));
            const start = new Date(body.startsAt ?? '');
            if (!doctor) {
              sendJson(res, 404, apiError('NOT_FOUND', 'Not found.'));
            } else if (!isOffered(doctor.id, start, appointment.id)) {
              sendJson(res, 409, apiError('TIME_NOT_AVAILABLE', 'Not available.'));
            } else {
              Object.assign(appointment, {
                doctor,
                startsAt: start.toISOString(),
                endsAt: new Date(
                  start.getTime() + settings.appointmentMinutes * MINUTE,
                ).toISOString(),
              });
              sendJson(res, 200, view(appointment));
            }
            return;
          }

          case 'GET /v1/users': {
            const role = query.get('role');
            const isActive = query.get('isActive');
            const items = users.filter(
              (u) =>
                (!role || u.role === role) &&
                (isActive === null || String(u.isActive) === isActive),
            );
            if (!isAdmin) sendJson(res, 403, apiError('FORBIDDEN', 'Not allowed.'));
            else sendJson(res, 200, page(items, query));
            return;
          }

          // The token is shown once; nothing is sent. An address that has an account or an open
          // invitation answers 409, as the backend will.
          case 'POST /v1/users/invitations': {
            const body = (await readJson(req)) as Record<string, string>;
            const email = (body.email ?? '').trim().toLowerCase();
            if (!isAdmin) {
              sendJson(res, 403, apiError('FORBIDDEN', 'Not allowed.'));
            } else if (!email || !['STAFF', 'DOCTOR', 'ADMIN'].includes(body.role ?? '')) {
              sendJson(res, 422, apiError('VALIDATION_ERROR', 'Invalid.'));
            } else if (users.some((u) => u.email === email) || invitedEmails.has(email)) {
              sendJson(res, 409, apiError('CONFLICT', 'Exists.'));
            } else {
              invitedEmails.add(email);
              const token = Buffer.from(crypto.getRandomValues(new Uint8Array(32))).toString(
                'base64url',
              );
              invitationTokens.set(token, { email, role: body.role as Role });
              audit('INVITATION_CREATED');
              sendJson(res, 201, {
                id: crypto.randomUUID(),
                email,
                role: body.role,
                token,
                expiresAt: new Date(Date.now() + 72 * HOUR).toISOString(),
              });
            }
            return;
          }

          case 'PATCH /v1/users/{id}/role':
          case 'POST /v1/users/{id}/deactivate':
          case 'POST /v1/users/{id}/reactivate': {
            const user = users.find((u) => u.id === userRoute?.[1]);
            const kind = userRoute?.[2];
            const body = kind === 'role' ? ((await readJson(req)) as Record<string, string>) : {};
            if (!isAdmin) {
              sendJson(res, 403, apiError('FORBIDDEN', 'Not allowed.'));
            } else if (!user) {
              sendJson(res, 404, apiError('NOT_FOUND', 'Not found.'));
            } else if (kind === 'role' && !['STAFF', 'DOCTOR', 'ADMIN'].includes(body.role ?? '')) {
              sendJson(res, 422, apiError('VALIDATION_ERROR', 'Invalid.'));
            } else if (kind === 'role' && user.role === 'PATIENT') {
              sendJson(res, 409, apiError('ROLE_CHANGE_NOT_ALLOWED', 'Not allowed.'));
            } else if (kind === 'role' && body.role !== 'ADMIN' && lastAdmin(user)) {
              sendJson(res, 409, apiError('LAST_ADMIN', 'Last admin.'));
            } else if (kind === 'deactivate' && lastAdmin(user)) {
              sendJson(res, 409, apiError('LAST_ADMIN', 'Last admin.'));
            } else if (
              (kind === 'deactivate' && !user.isActive) ||
              (kind === 'reactivate' && user.isActive)
            ) {
              sendJson(res, 409, apiError('CONFLICT', 'Unchanged.'));
            } else {
              if (kind === 'role') user.role = body.role as Role;
              else user.isActive = kind === 'reactivate';
              audit(
                kind === 'role'
                  ? 'ROLE_CHANGED'
                  : kind === 'deactivate'
                    ? 'USER_DEACTIVATED'
                    : 'USER_REACTIVATED',
                user.id,
              );
              sendJson(res, 200, user);
            }
            return;
          }

          // Never the own account (BR-16); an account without a second factor answers 409.
          case 'POST /v1/users/{id}/mfa/reset': {
            const user = users.find((u) => u.id === userRoute?.[1]);
            if (!isAdmin || user?.id === userId) {
              sendJson(res, 403, apiError('FORBIDDEN', 'Not allowed.'));
            } else if (!user) {
              sendJson(res, 404, apiError('NOT_FOUND', 'Not found.'));
            } else if (!user.mfaEnabled) {
              sendJson(res, 409, apiError('MFA_NOT_ENABLED', 'No MFA.'));
            } else {
              user.mfaEnabled = false;
              audit('MFA_RESET', user.id);
              sendEmpty(res, 204);
            }
            return;
          }

          case 'GET /v1/audit-events': {
            const filter = (key: string) => query.get(key);
            const from = filter('from');
            const to = filter('to');
            const items = auditEvents.filter(
              (e) =>
                (!filter('action') || e.action === filter('action')) &&
                (!filter('outcome') || e.outcome === filter('outcome')) &&
                (!filter('actorId') || e.actorId === filter('actorId')) &&
                (!from || e.timestamp >= new Date(from).toISOString()) &&
                (!to || e.timestamp < new Date(to).toISOString()),
            );
            if (!isAdmin) sendJson(res, 403, apiError('FORBIDDEN', 'Not allowed.'));
            else sendJson(res, 200, page(items, query));
            return;
          }

          case 'GET /v1/auth/me':
            if (session) sendJson(res, 200, session);
            else sendJson(res, 401, apiError('UNAUTHENTICATED', 'Login required.'));
            return;

          // E-mail decides the flow: any other address is a patient (with the MFA offer until that
          // address answers it), mfa@… needs a code, staff@…, doctor@… and admin@… must enrol MFA first,
          // limit@… is rate limited. Password "falsch" fails.
          case 'POST /v1/auth/login': {
            const { email = '', password = '' } = (await readJson(req)) as Record<string, string>;
            const name = email.split('@')[0]?.toLowerCase();
            currentEmail = email.trim().toLowerCase();
            if (name === 'limit') {
              sendJson(res, 429, apiError('RATE_LIMITED', 'Too many attempts.'));
            } else if (password === 'falsch') {
              sendJson(res, 401, apiError('INVALID_CREDENTIALS', 'Invalid credentials.'));
            } else if (name === 'mfa') {
              pendingRole = 'PATIENT';
              patientMfa.set(currentEmail, 'enabled');
              session = { state: 'MFA_PENDING' };
              sendJson(res, 200, session);
            } else if (name === 'staff' || name === 'doctor' || name === 'admin') {
              pendingRole = name.toUpperCase() as Role;
              session = { state: 'MFA_ENROLLMENT_REQUIRED' };
              sendJson(res, 200, session);
            } else {
              session = activeSession('PATIENT');
              sendJson(res, 200, session);
            }
            return;
          }

          case 'POST /v1/auth/register':
            sendEmpty(res, 202);
            return;

          // Password reset without e-mail (A35, #62). The code `abcde-23456` is the valid one for
          // every address, any other well-formed code is wrong (the same `400` for all failures),
          // `limit@example.test` is rate limited, a new password under 12 characters is `422`.
          case 'POST /v1/auth/password-reset': {
            const body = (await readJson(req)) as Record<string, string>;
            if (session?.user) {
              sendJson(res, 403, apiError('FORBIDDEN', 'Not allowed.'));
            } else if ((body.email ?? '').trim().toLowerCase() === 'limit@example.test') {
              sendJson(res, 429, apiError('RATE_LIMITED', 'Too many attempts.'));
            } else if ([...(body.newPassword ?? '')].length < 12) {
              sendJson(res, 422, apiError('VALIDATION_ERROR', 'Invalid.'));
            } else if (body.newPassword === 'passwordpassword') {
              sendJson(res, 422, apiError('PASSWORD_TOO_COMMON', 'Too common.'));
            } else if (body.code !== 'abcde-23456') {
              sendJson(res, 400, apiError('INVALID_RESET_CODE', 'Invalid code.'));
            } else {
              sendEmpty(res, 204);
            }
            return;
          }

          // A one-time code for an account (A34): `STAFF` only for active patients (any other address
          // is `404`), an admin for any active account except their own (`403`).
          case 'POST /v1/users/password-reset-codes': {
            const body = (await readJson(req)) as Record<string, string>;
            const email = (body.email ?? '').trim().toLowerCase();
            const caller = session?.user as { role?: Role; email?: string } | undefined;
            const target = users.find((u) => u.email === email && u.isActive);
            if (caller?.role !== 'STAFF' && caller?.role !== 'ADMIN') {
              sendJson(res, 403, apiError('FORBIDDEN', 'Not allowed.'));
            } else if (!target || (caller.role === 'STAFF' && target.role !== 'PATIENT')) {
              sendJson(res, 404, apiError('NOT_FOUND', 'No such account.'));
            } else if (target.email === caller.email?.toLowerCase()) {
              sendJson(res, 403, apiError('FORBIDDEN', 'Not allowed.'));
            } else {
              const alphabet = 'abcdefghijklmnopqrstuvwxyz234567';
              const chars = Array.from(
                crypto.getRandomValues(new Uint8Array(10)),
                (n) => alphabet[n % 32],
              );
              sendJson(res, 201, {
                code: `${chars.slice(0, 5).join('')}-${chars.slice(5).join('')}`,
                expiresAt: new Date(Date.now() + 15 * 60 * 1000).toISOString(),
              });
            }
            return;
          }

          // Accepting an invitation (A02, #179): the token of an invitation made on the admin page works
          // once (any other, and a used one, answers the same `400 INVALID_INVITATION`); the fixed
          // `DEMO_INVITATION_TOKEN` answers `409 CONFLICT` (the address got an account meanwhile); a new
          // password under 12 characters is `422`, `passwordpassword` `422 PASSWORD_TOO_COMMON`.
          case 'POST /v1/auth/invitations/accept': {
            const body = (await readJson(req)) as Record<string, string>;
            const invitation = invitationTokens.get(body.token ?? '');
            if (session?.user) {
              sendJson(res, 403, apiError('FORBIDDEN', 'Not allowed.'));
            } else if ([...(body.password ?? '')].length < 12) {
              sendJson(res, 422, apiError('VALIDATION_ERROR', 'Invalid.'));
            } else if (body.password === 'passwordpassword') {
              sendJson(res, 422, apiError('PASSWORD_TOO_COMMON', 'Too common.'));
            } else if (body.token === DEMO_INVITATION_TOKEN) {
              sendJson(res, 409, apiError('CONFLICT', 'The address has an account.'));
            } else if (!invitation) {
              sendJson(res, 400, apiError('INVALID_INVITATION', 'Invalid token.'));
            } else {
              invitationTokens.delete(body.token ?? '');
              const account: MockUser = {
                id: crypto.randomUUID(),
                email: invitation.email,
                role: invitation.role,
                isActive: true,
                mfaEnabled: false,
                createdAt: new Date().toISOString(),
              };
              acceptedUsers.push(account);
              users.push(account);
              sendEmpty(res, 201);
            }
            return;
          }

          case 'POST /v1/auth/logout':
            session = null;
            sendEmpty(res, 204);
            return;

          // Password change (A23): the current password "falsch" fails with 403, a new password
          // under 12 characters is 422, "passwordpassword" is too common.
          case 'POST /v1/auth/password': {
            const body = (await readJson(req)) as Record<string, string>;
            if (!session?.user) {
              sendJson(res, 401, apiError('UNAUTHENTICATED', 'Login required.'));
            } else if (body.currentPassword === 'falsch') {
              sendJson(res, 403, apiError('REAUTHENTICATION_FAILED', 'Wrong password.'));
            } else if ([...(body.newPassword ?? '')].length < 12) {
              sendJson(res, 422, apiError('VALIDATION_ERROR', 'Invalid.'));
            } else if (body.newPassword === 'passwordpassword') {
              sendJson(res, 422, apiError('PASSWORD_TOO_COMMON', 'Too common.'));
            } else {
              sendEmpty(res, 204);
            }
            return;
          }

          // Deletion of the own account (A24): patients only, the password "falsch" fails with 403.
          case 'POST /v1/auth/account/delete': {
            const body = (await readJson(req)) as Record<string, string>;
            if (!session?.user) {
              sendJson(res, 401, apiError('UNAUTHENTICATED', 'Login required.'));
            } else if (!patientSession()) {
              sendJson(res, 403, apiError('FORBIDDEN', 'Not allowed.'));
            } else if (body.password === 'falsch') {
              sendJson(res, 403, apiError('REAUTHENTICATION_FAILED', 'Wrong password.'));
            } else {
              session = null;
              sendEmpty(res, 204);
            }
            return;
          }

          // Starting the enrolment asks for the password again (the password "falsch" fails with 403).
          case 'POST /v1/auth/mfa/enroll': {
            const body = (await readJson(req)) as Record<string, string>;
            if (body.password === 'falsch') {
              sendJson(res, 403, apiError('REAUTHENTICATION_FAILED', 'Wrong password.'));
              return;
            }
            secretPending = true;
            sendJson(res, 200, {
              secret: SECRET,
              otpauthUri: `otpauth://totp/Doctor%20Holiday:${encodeURIComponent(currentEmail || 'user@example.test')}?secret=${SECRET}&issuer=Doctor%20Holiday`,
            });
            return;
          }

          // Every code is accepted except 000000.
          case 'POST /v1/auth/mfa/verify': {
            const body = await readJson(req);
            if (body.code === '000000' || !session) {
              sendJson(res, 400, apiError('INVALID_MFA_CODE', 'Invalid code.'));
              return;
            }
            const enrolling = secretPending;
            secretPending = false;
            const role = (session.user as { role?: Role } | undefined)?.role ?? pendingRole;
            if (enrolling && role === 'PATIENT') patientMfa.set(currentEmail, 'enabled');
            session = activeSession(role);
            sendJson(
              res,
              200,
              enrolling ? { session, recoveryCodes: RECOVERY_CODES } : { session },
            );
            return;
          }

          case 'POST /v1/auth/mfa/decline': {
            const user = session?.user as { role?: Role } | undefined;
            if (user?.role !== 'PATIENT') {
              sendJson(res, 403, apiError('FORBIDDEN', 'Not allowed.'));
              return;
            }
            patientMfa.set(currentEmail, 'declined');
            session = activeSession('PATIENT');
            sendEmpty(res, 204);
            return;
          }

          case 'GET /v1/settings':
            sendJson(res, 200, settings);
            return;

          case 'PUT /v1/settings': {
            const body = await readJson(req);
            settings = { ...settings, ...body, updatedAt: new Date().toISOString() };
            setupDone = true;
            if (session) delete session.setupRequired;
            sendJson(res, 200, settings);
            return;
          }

          default:
            sendJson(res, 500, apiError('INTERNAL_ERROR', 'Not mocked.'));
        }
      });

      server.httpServer?.once('listening', () => {
        server.config.logger.info(
          `  ➜  Mock API: no backend; switch session via /__mock/session?as=${Object.keys(SESSIONS).join('|')}`,
        );
      });
    },
  };
}
