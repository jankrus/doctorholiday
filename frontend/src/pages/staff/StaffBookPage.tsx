import { Button, Flex } from '@radix-ui/themes';
import { useState } from 'react';
import {
  Link as RouterLink,
  useLoaderData,
  type ActionFunctionArgs,
  type LoaderFunctionArgs,
} from 'react-router';
import { api } from '../../api/client';
import { errorMessage, isTimeConflict } from '../../api/errors';
import { loadAvailability, type BrowserData } from '../../appointments/availability';
import { isReason } from '../../appointments/reasons';
import { requireRole } from '../../auth/guards';
import {
  AvailabilityBrowser,
  type TimeOption,
} from '../../components/appointments/AvailabilityBrowser';
import {
  StaffTimeDialog,
  type StaffTimeResult,
} from '../../components/appointments/StaffTimeDialog';
import { ArrowLeftIcon } from '../../components/icons';
import { Notice } from '../../components/Notice';
import { PageHeader } from '../../components/PageHeader';
import {
  bookingParty,
  staffErrorMessage,
  type BookingFieldErrors,
  type BookingParty,
} from '../../staff/appointments';
import { usePracticeSettings } from '../AppLayout';

// A08 on behalf of someone else is for STAFF only; doctors and admins cannot book.
const guard = requireRole(['STAFF']);

export async function staffBookLoader(args: LoaderFunctionArgs): Promise<BrowserData | Response> {
  const redirect = await guard(args);
  if (redirect instanceof Response) return redirect;
  return loadAvailability(new URL(args.request.url));
}

/** Books the chosen time for a patient (by e-mail) or a guest (BR-09, BR-24). */
export async function staffBookAction({ request }: ActionFunctionArgs): Promise<StaffTimeResult> {
  const form = await request.formData();
  const field = (name: string) => String(form.get(name) ?? '');
  const party: BookingParty = field('party') === 'guest' ? 'guest' : 'patient';
  const who = bookingParty({
    party,
    patientEmail: field('patientEmail'),
    guestName: field('guestName'),
    guestPhone: field('guestPhone'),
  });
  const reason = form.get('reason');
  // Keys in form order, so the first error gets the focus.
  const fieldErrors: BookingFieldErrors & { reason?: string } = 'errors' in who ? who.errors : {};
  if (!isReason(reason)) fieldErrors.reason = 'Bitte wählen Sie den Grund des Termins.';
  if ('errors' in who || !isReason(reason)) return { fieldErrors };

  try {
    const { data, error } = await api.POST('/api/v1/appointments', {
      body: { doctorId: field('doctorId'), startsAt: field('startsAt'), reason, ...who.body },
    });
    if (data) return { appointment: data };
    return { error: staffErrorMessage(error, 'book'), conflict: isTimeConflict(error) };
  } catch {
    return { error: errorMessage(null) };
  }
}

export function StaffBookPage() {
  const data = useLoaderData<BrowserData>();
  const settings = usePracticeSettings();
  const [option, setOption] = useState<TimeOption | null>(null);

  return (
    <Flex direction="column" gap="6">
      <Flex direction="column" gap="3" align="start">
        <Button asChild variant="ghost" color="gray">
          <RouterLink to="/staff/appointments">
            <ArrowLeftIcon />
            Zur Terminliste
          </RouterLink>
        </Button>
        <PageHeader title="Termin buchen">
          Für eine Patientin oder einen Patienten mit Konto oder für einen Gast ohne Konto. Wählen
          Sie zuerst Tag und Uhrzeit.
          {settings && ` Ein Termin dauert ${settings.appointmentMinutes} Minuten.`}
        </PageHeader>
      </Flex>

      {data.error && <Notice tone="error">{data.error}</Notice>}

      <AvailabilityBrowser data={data} onSelect={setOption} />

      {option && (
        <StaffTimeDialog
          mode="book"
          option={option}
          today={data.today}
          onClose={() => setOption(null)}
        />
      )}
    </Flex>
  );
}
