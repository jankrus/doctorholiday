import { Button, Card, Flex, Text } from '@radix-ui/themes';
import { useState } from 'react';
import {
  Link as RouterLink,
  useLoaderData,
  useNavigate,
  type ActionFunctionArgs,
  type LoaderFunctionArgs,
} from 'react-router';
import { api } from '../../api/client';
import { errorMessage, isTimeConflict } from '../../api/errors';
import { fetchPracticeAppointments, type Appointment } from '../../appointments/api';
import { loadAvailability, type BrowserData } from '../../appointments/availability';
import { dateKey, mondayOf } from '../../appointments/time';
import { requireRole } from '../../auth/guards';
import { AppointmentCard } from '../../components/appointments/AppointmentCard';
import {
  AvailabilityBrowser,
  type TimeOption,
} from '../../components/appointments/AvailabilityBrowser';
import {
  listLink,
  StaffTimeDialog,
  type StaffTimeResult,
} from '../../components/appointments/StaffTimeDialog';
import { ArrowLeftIcon } from '../../components/icons';
import { Notice } from '../../components/Notice';
import { PageHeader } from '../../components/PageHeader';
import { partyLabel, staffErrorMessage } from '../../staff/appointments';

type RescheduleData =
  (BrowserData & { current: Appointment }) | { current: null; today: string; error?: string };

// A30: staff and doctors move an appointment until its start.
const guard = requireRole(['STAFF', 'DOCTOR']);

/**
 * The appointment to move and the free times, starting with its doctor and week. There is no
 * single-appointment endpoint: it is looked up among the booked appointments from now on.
 */
export async function staffRescheduleLoader(
  args: LoaderFunctionArgs,
): Promise<RescheduleData | Response> {
  const redirect = await guard(args);
  if (redirect instanceof Response) return redirect;
  const today = dateKey(new Date());
  let current: Appointment | undefined;
  try {
    const open = await fetchPracticeAppointments({ status: 'BOOKED', from: new Date() });
    current = open.find(({ id }) => id === args.params.id);
  } catch (error) {
    return { current: null, today, error: errorMessage(error) };
  }
  if (!current) return { current: null, today };
  const browser = await loadAvailability(new URL(args.request.url), {
    doctor: current.doctor.id,
    week: mondayOf(dateKey(new Date(current.startsAt))),
  });
  return { ...browser, current };
}

/** Moves the appointment (A30) in one step; the old time stays booked if anything fails. */
export async function staffRescheduleAction({
  request,
  params,
}: ActionFunctionArgs): Promise<StaffTimeResult> {
  const form = await request.formData();
  const startsAt = String(form.get('startsAt') ?? '');
  const doctorId = String(form.get('doctorId') ?? '') || undefined;
  try {
    const { data, error } = await api.POST('/api/v1/appointments/{id}/reschedule', {
      params: { path: { id: params.id ?? '' } },
      body: { startsAt, doctorId },
    });
    if (data) return { appointment: data };
    return { error: staffErrorMessage(error), conflict: isTimeConflict(error) };
  } catch {
    return { error: errorMessage(null) };
  }
}

export function StaffReschedulePage() {
  const data = useLoaderData<RescheduleData>();
  const navigate = useNavigate();
  const [option, setOption] = useState<TimeOption | null>(null);

  const back = (
    <Button asChild variant="ghost" color="gray">
      <RouterLink to={data.current ? listLink(data.current.startsAt) : '/staff/appointments'}>
        <ArrowLeftIcon />
        Zur Terminliste
      </RouterLink>
    </Button>
  );

  if (!data.current) {
    return (
      <Flex direction="column" gap="6">
        <Flex direction="column" gap="3" align="start">
          {back}
          <PageHeader title="Termin verschieben">Wählen Sie eine neue Uhrzeit.</PageHeader>
        </Flex>
        {data.error ? (
          <Notice tone="error">{data.error}</Notice>
        ) : (
          <Card size="3">
            <Text as="p" size="3">
              Dieser Termin wurde nicht gefunden, ist abgesagt oder hat bereits begonnen.
            </Text>
          </Card>
        )}
      </Flex>
    );
  }

  const current = data.current;
  return (
    <Flex direction="column" gap="6">
      <Flex direction="column" gap="3" align="start">
        {back}
        <PageHeader title="Termin verschieben">
          Termin von {partyLabel(current).name}. Der bisherige Termin bleibt bestehen, bis der neue
          bestätigt ist.
        </PageHeader>
      </Flex>

      <Flex direction="column" gap="2">
        <Text size="2" weight="medium" color="gray">
          Aktueller Termin
        </Text>
        <AppointmentCard appointment={current} today={data.today} />
      </Flex>

      {data.error && <Notice tone="error">{data.error}</Notice>}

      <AvailabilityBrowser data={data} onSelect={setOption} />

      {option && (
        <StaffTimeDialog
          mode="reschedule"
          option={option}
          current={current}
          today={data.today}
          onClose={(done) => (done ? navigate(listLink(done.startsAt)) : setOption(null))}
        />
      )}
    </Flex>
  );
}
