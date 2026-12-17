import {
  AlertDialog,
  Button,
  Card,
  Flex,
  Heading,
  IconButton,
  Select,
  Text,
} from '@radix-ui/themes';
import { useEffect } from 'react';
import {
  Link as RouterLink,
  useFetcher,
  useLoaderData,
  useRouteLoaderData,
  useSearchParams,
  type ActionFunctionArgs,
  type LoaderFunctionArgs,
} from 'react-router';
import { api, type SessionInfo } from '../../api/client';
import { errorMessage } from '../../api/errors';
import {
  fetchDoctors,
  fetchPracticeAppointments,
  type Appointment,
  type Doctor,
} from '../../appointments/api';
import { ALL_DOCTORS } from '../../appointments/availability';
import {
  addDays,
  dateKey,
  formatDateTime,
  formatDay,
  formatWeekRange,
  isDateKey,
  mondayOf,
  startOfDay,
} from '../../appointments/time';
import { useNow } from '../../appointments/useNow';
import { requireRole } from '../../auth/guards';
import { AppointmentCard } from '../../components/appointments/AppointmentCard';
import {
  CalendarEmptyIcon,
  CancelIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  PhoneIcon,
  PlusIcon,
  RescheduleIcon,
} from '../../components/icons';
import { Notice } from '../../components/Notice';
import { PageHeader } from '../../components/PageHeader';
import { useToast } from '../../components/Toasts';
import { partyLabel, staffErrorMessage } from '../../staff/appointments';

/** `status` query value that also lists cancelled appointments. */
export const ALL_STATUSES = 'all';

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const CANCEL_FETCHER = 'staff-cancel-appointment';

type ListData = {
  doctors: Doctor[];
  /** A doctor's ID or `ALL_DOCTORS`. */
  doctor: string;
  /** `BOOKED` or `ALL_STATUSES`. */
  status: string;
  /** Monday of the shown week (date key in the practice time zone). */
  week: string;
  today: string;
  appointments: Appointment[];
  error?: string;
};

type CancelResult = { cancelled: Appointment } | { error: string; id: string };

// A12 and A10: staff and doctors see and cancel every appointment; booking is for staff only.
const guard = requireRole(['STAFF', 'DOCTOR']);

/**
 * One week of the practice's appointments (A12). Week, doctor and status filter live in the query
 * string (`?week=YYYY-MM-DD&doctor=<id>|all&status=BOOKED|all`); none of them is personal data.
 * Invalid values fall back to the defaults: this week, every doctor, booked only.
 */
export async function staffAppointmentsLoader(
  args: LoaderFunctionArgs,
): Promise<ListData | Response> {
  const redirect = await guard(args);
  if (redirect instanceof Response) return redirect;
  const url = new URL(args.request.url);
  const today = dateKey(new Date());
  const weekParam = url.searchParams.get('week') ?? '';
  const week = isDateKey(weekParam) ? mondayOf(weekParam) : mondayOf(today);
  const status = url.searchParams.get('status') === ALL_STATUSES ? ALL_STATUSES : 'BOOKED';
  const base = { doctors: [], doctor: ALL_DOCTORS, status, week, today, appointments: [] };

  let doctors: Doctor[];
  try {
    doctors = await fetchDoctors();
  } catch (error) {
    return { ...base, error: errorMessage(error) };
  }
  const doctorParam = url.searchParams.get('doctor') ?? ALL_DOCTORS;
  // An inactive doctor is not in the list, but their appointments still show under "all".
  const doctor =
    UUID.test(doctorParam) && doctors.some(({ id }) => id === doctorParam)
      ? doctorParam
      : ALL_DOCTORS;

  try {
    const appointments = await fetchPracticeAppointments({
      doctorId: doctor === ALL_DOCTORS ? undefined : doctor,
      status: status === ALL_STATUSES ? undefined : 'BOOKED',
      from: startOfDay(week),
      to: startOfDay(addDays(week, 7)),
    });
    return { ...base, doctors, doctor, appointments };
  } catch (error) {
    return { ...base, doctors, doctor, error: errorMessage(error) };
  }
}

/** Cancels an appointment for the practice (A10, until the start, BR-11). */
export async function staffAppointmentsAction({
  request,
}: ActionFunctionArgs): Promise<CancelResult> {
  const form = await request.formData();
  const id = String(form.get('id') ?? '');
  try {
    const { data, error } = await api.POST('/api/v1/appointments/{id}/cancel', {
      params: { path: { id } },
    });
    if (data) return { cancelled: data };
    return { error: staffErrorMessage(error), id };
  } catch {
    return { error: errorMessage(null), id };
  }
}

export function StaffAppointmentsPage() {
  const data = useLoaderData<ListData>();
  const session = useRouteLoaderData<SessionInfo | null>('root');
  const canBook = session?.user?.role === 'STAFF';
  const cancel = useFetcher<CancelResult>({ key: CANCEL_FETCHER });
  const cancelled = cancel.data && 'cancelled' in cancel.data ? cancel.data.cancelled : undefined;
  const toast = useToast();

  useEffect(() => {
    if (cancelled) {
      toast.success(
        `Der Termin am ${formatDateTime(cancelled.startsAt, data.today)} wurde abgesagt.`,
      );
    }
  }, [cancelled, data.today, toast]);

  const days = groupByDay(data.appointments);

  return (
    <Flex direction="column" gap="6">
      <Flex justify="between" align={{ initial: 'start', sm: 'end' }} gap="4" wrap="wrap">
        <PageHeader title="Termine">
          Alle Termine der Praxis, Woche für Woche. Absagen und Verschieben ist bis zum Beginn
          möglich.
        </PageHeader>
        {canBook && (
          <Button asChild size="3">
            <RouterLink to="/staff/appointments/book">
              <PlusIcon />
              Termin buchen
            </RouterLink>
          </Button>
        )}
      </Flex>

      <Filters data={data} />

      {data.error && <Notice tone="error">{data.error}</Notice>}

      {!data.error && days.length === 0 && (
        <Card size="3">
          <Flex direction="column" align="center" gap="2" py="4">
            <CalendarEmptyIcon size={32} />
            <Text as="p" size="3" color="gray">
              In dieser Woche gibt es keine Termine
              {data.status === ALL_STATUSES ? '' : ' (abgesagte sind ausgeblendet)'}.
            </Text>
          </Flex>
        </Card>
      )}

      {days.map(([day, items]) => (
        <Flex key={day} direction="column" gap="3" asChild>
          <section aria-labelledby={`day-${day}`}>
            <Heading as="h2" size="4" id={`day-${day}`}>
              {formatDay(day, data.today)}
            </Heading>
            {items.map((appointment) => (
              <StaffAppointmentCard
                key={appointment.id}
                appointment={appointment}
                today={data.today}
              />
            ))}
          </section>
        </Flex>
      ))}
    </Flex>
  );
}

function groupByDay(appointments: Appointment[]): [string, Appointment[]][] {
  const days = new Map<string, Appointment[]>();
  for (const appointment of [...appointments].sort((a, b) =>
    a.startsAt.localeCompare(b.startsAt),
  )) {
    const day = dateKey(new Date(appointment.startsAt));
    days.set(day, [...(days.get(day) ?? []), appointment]);
  }
  return [...days];
}

function Filters({ data }: { data: ListData }) {
  const [params, setParams] = useSearchParams();
  const set = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    next.set(key, value);
    setParams(next);
  };

  return (
    <Flex gap="3" align="center" wrap="wrap">
      <Flex align="center" gap="2">
        <IconButton
          variant="soft"
          color="gray"
          aria-label="Vorherige Woche"
          onClick={() => set('week', addDays(data.week, -7))}
        >
          <ChevronLeftIcon />
        </IconButton>
        <Text size="3" weight="medium" aria-live="polite">
          {formatWeekRange(data.week)}
        </Text>
        <IconButton
          variant="soft"
          color="gray"
          aria-label="Nächste Woche"
          onClick={() => set('week', addDays(data.week, 7))}
        >
          <ChevronRightIcon />
        </IconButton>
        {data.week !== mondayOf(data.today) && (
          <Button variant="ghost" onClick={() => set('week', mondayOf(data.today))}>
            Diese Woche
          </Button>
        )}
      </Flex>
      <Select.Root value={data.doctor} onValueChange={(value) => set('doctor', value)}>
        <Select.Trigger aria-label="Ärztin/Arzt" />
        <Select.Content>
          <Select.Item value={ALL_DOCTORS}>Alle Ärztinnen und Ärzte</Select.Item>
          {data.doctors.map((d) => (
            <Select.Item key={d.id} value={d.id}>
              {d.displayName}
            </Select.Item>
          ))}
        </Select.Content>
      </Select.Root>
      <Select.Root value={data.status} onValueChange={(value) => set('status', value)}>
        <Select.Trigger aria-label="Status" />
        <Select.Content>
          <Select.Item value="BOOKED">Nur gebuchte</Select.Item>
          <Select.Item value={ALL_STATUSES}>Auch abgesagte</Select.Item>
        </Select.Content>
      </Select.Root>
    </Flex>
  );
}

function StaffAppointmentCard({ appointment, today }: { appointment: Appointment; today: string }) {
  const party = partyLabel(appointment);
  const now = useNow();
  // The practice may act until the start (BR-11, BR-22); the server checks it again.
  const changeable =
    appointment.status === 'BOOKED' && new Date(appointment.startsAt).getTime() > now;

  return (
    <AppointmentCard
      appointment={appointment}
      today={today}
      muted={appointment.status === 'CANCELLED'}
      footer={
        <Flex direction="column" gap="1">
          <Text size="3" weight="medium">
            {party.name}
          </Text>
          {party.detail && (
            <Text size="2" color="gray">
              {appointment.guest && <PhoneIcon size={14} />} {party.detail}
            </Text>
          )}
        </Flex>
      }
      actions={
        changeable && (
          <>
            <Button asChild variant="soft" size="2">
              <RouterLink to={`/staff/appointments/${appointment.id}/reschedule`}>
                <RescheduleIcon />
                Verschieben
              </RouterLink>
            </Button>
            <CancelDialog appointment={appointment} today={today} />
          </>
        )
      }
    />
  );
}

function CancelDialog({ appointment, today }: { appointment: Appointment; today: string }) {
  const fetcher = useFetcher<CancelResult>({ key: CANCEL_FETCHER });
  const submitting = fetcher.state !== 'idle' && fetcher.formData?.get('id') === appointment.id;
  const failure =
    fetcher.data && 'error' in fetcher.data && fetcher.data.id === appointment.id
      ? fetcher.data.error
      : undefined;

  return (
    <AlertDialog.Root>
      <AlertDialog.Trigger>
        <Button variant="soft" color="gray" size="2">
          <CancelIcon />
          Absagen
        </Button>
      </AlertDialog.Trigger>
      <AlertDialog.Content maxWidth="480px">
        <fetcher.Form method="post">
          <input type="hidden" name="id" value={appointment.id} />
          <Flex direction="column" gap="4">
            <AlertDialog.Title size="5" mb="0">
              Termin absagen?
            </AlertDialog.Title>
            <AlertDialog.Description size="3">
              {formatDateTime(appointment.startsAt, today)} bei {appointment.doctor.displayName} für{' '}
              {partyLabel(appointment).name}. Die Uhrzeit wird danach wieder frei. Bitte informieren
              Sie die Person über die Absage.
            </AlertDialog.Description>
            {/* Inside the modal dialog: a toast outside it would be inert (ui-design.md, section 7). */}
            {failure && <Notice tone="error">{failure}</Notice>}
            <Flex direction={{ initial: 'column-reverse', xs: 'row' }} gap="3" justify="end">
              <AlertDialog.Cancel>
                <Button type="button" variant="soft" color="gray" size="3">
                  Termin behalten
                </Button>
              </AlertDialog.Cancel>
              <Button type="submit" color="red" size="3" loading={submitting}>
                Termin absagen
              </Button>
            </Flex>
          </Flex>
        </fetcher.Form>
      </AlertDialog.Content>
    </AlertDialog.Root>
  );
}
