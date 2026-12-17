import {
  Badge,
  Button,
  Callout,
  Card,
  Flex,
  Heading,
  IconButton,
  Select,
  Text,
  TextField,
} from '@radix-ui/themes';
import { useEffect, useRef, useState } from 'react';
import {
  Form,
  useActionData,
  useLoaderData,
  useNavigation,
  useSearchParams,
  type ActionFunctionArgs,
  type LoaderFunctionArgs,
} from 'react-router';
import { api, type Role } from '../../api/client';
import { errorCode, errorMessage } from '../../api/errors';
import { fetchDoctors, type Doctor } from '../../appointments/api';
import { dateKey } from '../../appointments/time';
import { requireRole } from '../../auth/guards';
import { loadSession } from '../../auth/session';
import { FormField, useFocusFirstError } from '../../components/FormField';
import { CloseIcon, InfoIcon, PlusIcon } from '../../components/icons';
import { Notice } from '../../components/Notice';
import { PageHeader } from '../../components/PageHeader';
import { useErrorToast, useToast } from '../../components/Toasts';
import {
  describeAbsence,
  fetchSchedule,
  MAX_RANGES_PER_DAY,
  rowsFromEntries,
  validateAbsence,
  validateHours,
  WEEKDAYS,
  type Absence,
  type DoctorSchedule,
  type HoursRow,
  type RowErrors,
} from '../../staff/schedule';

export type StaffData = {
  role: Role;
  /** The doctors the user may edit: every active doctor for staff, only themselves for a doctor. */
  doctors: Doctor[];
  selected: string | null;
  schedule: DoctorSchedule | null;
  today: string;
  error?: string;
};

const guard = requireRole(['STAFF', 'DOCTOR']);

/**
 * Doctors and the schedule of the chosen one. The doctor lives in the query string
 * (`?doctor=<id>`, not personal data); an unknown value falls back to the first doctor.
 */
export async function staffLoader(args: LoaderFunctionArgs): Promise<StaffData | Response> {
  const redirect = await guard(args);
  if (redirect instanceof Response) return redirect;
  const session = await loadSession();
  const user = session?.user;
  const base = { role: user?.role ?? 'STAFF', doctors: [], selected: null, schedule: null };
  const today = dateKey(new Date());
  try {
    const all = await fetchDoctors();
    // A doctor edits only their own schedule (x-own-only); the backend enforces it as well.
    const doctors = user?.role === 'DOCTOR' ? all.filter((doctor) => doctor.id === user.id) : all;
    const wanted = new URL(args.request.url).searchParams.get('doctor');
    const selected = doctors.find((doctor) => doctor.id === wanted) ?? doctors[0] ?? null;
    const schedule = selected ? await fetchSchedule(selected.id) : null;
    return { ...base, doctors, selected: selected?.id ?? null, schedule, today };
  } catch (error) {
    return { ...base, today, error: errorMessage(error) };
  }
}

export type StaffResult = {
  saved?: 'hours' | 'absence' | 'removed';
  error?: string;
  absenceErrors?: { from?: string; to?: string };
};

/** Working hours (A13), a new absence (A14) or the removal of one (A31). */
export async function staffAction({ request }: ActionFunctionArgs): Promise<StaffResult> {
  const form = await request.formData();
  const intent = String(form.get('intent') ?? '');
  const doctorId = String(form.get('doctorId') ?? '');
  try {
    if (intent === 'hours') {
      const rows = parseRows(String(form.get('entries') ?? '[]'));
      const checked = rows && validateHours(rows);
      if (!checked || 'errors' in checked)
        return { error: errorMessage({ error: { code: 'VALIDATION_ERROR' } }) };
      const { data, error } = await api.PUT('/api/v1/doctors/{id}/working-hours', {
        params: { path: { id: doctorId } },
        body: { entries: checked.entries },
      });
      return data ? { saved: 'hours' } : { error: scheduleError(error) };
    }
    if (intent === 'absence') {
      const checked = validateAbsence(
        { from: String(form.get('from') ?? ''), to: String(form.get('to') ?? '') },
        dateKey(new Date()),
      );
      if ('errors' in checked) return { absenceErrors: checked.errors };
      const { data, error } = await api.POST('/api/v1/absences', {
        body: { doctorId, startsAt: checked.startsAt, endsAt: checked.endsAt },
      });
      return data ? { saved: 'absence' } : { error: scheduleError(error) };
    }
    if (intent === 'removeAbsence') {
      const { response, error } = await api.DELETE('/api/v1/absences/{id}', {
        params: { path: { id: String(form.get('absenceId') ?? '') } },
      });
      return response.ok ? { saved: 'removed' } : { error: scheduleError(error) };
    }
    return { error: errorMessage(null) };
  } catch {
    return { error: errorMessage(null) };
  }
}

/** The rows the editor posted, checked again here; anything unexpected is rejected. */
function parseRows(json: string): HoursRow[] | null {
  try {
    const parsed: unknown = JSON.parse(json);
    if (!Array.isArray(parsed)) return null;
    return parsed.map((entry, index) => {
      const { weekday, startTime, endTime } = entry as Record<string, unknown>;
      return {
        key: String(index),
        weekday: Number(weekday),
        start: String(startTime),
        end: String(endTime),
      };
    });
  } catch {
    return null;
  }
}

// Fixed texts for this page; the server's message is never shown (api/errors.ts).
function scheduleError(error: unknown): string {
  switch (errorCode(error)) {
    case 'WORKING_HOURS_OVERLAP':
      return 'Die Zeiten überschneiden sich an einem Wochentag. Bitte korrigieren Sie sie.';
    case 'ABSENCE_HAS_APPOINTMENTS':
      return 'In diesem Zeitraum gibt es gebuchte Termine. Bitte sagen Sie diese zuerst ab; danach lässt sich die Abwesenheit eintragen.';
    case 'CONFLICT':
      return 'Für diese Ärztin oder diesen Arzt sind schon 100 Abwesenheiten eingetragen. Bitte entfernen Sie zuerst eine.';
    default:
      return errorMessage(error);
  }
}

const SAVED_TEXT = {
  hours: 'Die Arbeitszeiten wurden gespeichert.',
  absence: 'Die Abwesenheit wurde eingetragen.',
  removed: 'Die Abwesenheit wurde entfernt.',
} as const;

export function StaffPage() {
  const data = useLoaderData<StaffData>();
  const result = useActionData<StaffResult>();
  const toast = useToast();
  useErrorToast(result);
  useEffect(() => {
    if (result?.saved) toast.success(SAVED_TEXT[result.saved]);
  }, [result, toast]);

  const [params, setParams] = useSearchParams();
  const selected = data.doctors.find((doctor) => doctor.id === data.selected) ?? null;

  return (
    <Flex direction="column" gap="6">
      <PageHeader title="Praxis">
        Hier legen Sie die wöchentlichen Arbeitszeiten und die Abwesenheiten fest. Patientinnen und
        Patienten können nur Zeiten buchen, die in den Arbeitszeiten liegen und nicht in eine
        Abwesenheit fallen.
      </PageHeader>

      {data.error && <Notice tone="error">{data.error}</Notice>}

      {data.role === 'STAFF' && data.doctors.length > 0 && (
        <Flex direction="column" gap="2">
          <Text as="label" id="staff-doctor-label" size="2" weight="medium">
            Ärztin oder Arzt
          </Text>
          <Select.Root
            value={data.selected ?? undefined}
            onValueChange={(doctor) => setParams({ doctor }, { preventScrollReset: true })}
            size="3"
          >
            <Select.Trigger aria-labelledby="staff-doctor-label" style={{ maxWidth: 360 }} />
            <Select.Content>
              {data.doctors.map((doctor) => (
                <Select.Item key={doctor.id} value={doctor.id}>
                  {doctor.displayName}
                </Select.Item>
              ))}
            </Select.Content>
          </Select.Root>
          {params.get('doctor') && !data.doctors.some((d) => d.id === params.get('doctor')) && (
            <Text size="2" color="gray">
              Diese Auswahl gibt es nicht, es wird die erste Ärztin oder der erste Arzt gezeigt.
            </Text>
          )}
        </Flex>
      )}

      {!data.error && data.doctors.length === 0 && (
        <Callout.Root color="amber" highContrast>
          <Callout.Icon>
            <InfoIcon />
          </Callout.Icon>
          <Callout.Text>
            Es gibt noch keine Ärztinnen oder Ärzte. Sie erscheinen hier, sobald ein Konto mit der
            Rolle Arzt oder Ärztin angelegt ist.
          </Callout.Text>
        </Callout.Root>
      )}

      {selected && data.schedule && (
        <>
          <Flex align="center" gap="3" wrap="wrap">
            <Heading as="h2" size="5">
              {selected.displayName}
            </Heading>
            {data.role === 'DOCTOR' && <Badge color="gray">Ihr Plan</Badge>}
          </Flex>
          <HoursEditor
            key={`${selected.id}:${JSON.stringify(data.schedule.workingHours)}`}
            doctorId={selected.id}
            schedule={data.schedule}
          />
          <Absences
            doctorId={selected.id}
            absences={data.schedule.absences}
            today={data.today}
            result={result}
          />
        </>
      )}
    </Flex>
  );
}

let nextRow = 0;

function HoursEditor({ doctorId, schedule }: { doctorId: string; schedule: DoctorSchedule }) {
  const [rows, setRows] = useState<HoursRow[]>(() => rowsFromEntries(schedule.workingHours));
  const [errors, setErrors] = useState<RowErrors>({});
  const [general, setGeneral] = useState<string>();
  const navigation = useNavigation();
  const saving =
    navigation.state === 'submitting' && navigation.formData?.get('intent') === 'hours';

  const change = (key: string, field: 'start' | 'end', value: string) =>
    setRows((current) =>
      current.map((row) => (row.key === key ? { ...row, [field]: value } : row)),
    );
  const add = (weekday: number) =>
    setRows((current) => {
      const last = [...current]
        .filter((row) => row.weekday === weekday)
        .sort((a, b) => a.end.localeCompare(b.end))
        .pop();
      // After an existing range the new one starts where it ended; the first range of a day is a morning.
      const start = last ? last.end : '08:00';
      const end = last ? (last.end < '17:00' ? '17:00' : '23:55') : '12:00';
      return [...current, { key: `new-${nextRow++}`, weekday, start, end }];
    });
  const remove = (key: string) => setRows((current) => current.filter((row) => row.key !== key));

  return (
    <Form
      method="post"
      noValidate
      onSubmit={(event) => {
        const checked = validateHours(rows);
        if ('errors' in checked) {
          event.preventDefault();
          setErrors(checked.errors);
          setGeneral(checked.general);
          return;
        }
        setErrors({});
        setGeneral(undefined);
      }}
    >
      <input type="hidden" name="intent" value="hours" />
      <input type="hidden" name="doctorId" value={doctorId} />
      <input
        type="hidden"
        name="entries"
        value={JSON.stringify(
          rows.map((row) => ({ weekday: row.weekday, startTime: row.start, endTime: row.end })),
        )}
      />
      <Flex direction="column" gap="4">
        <Heading as="h3" size="4">
          Arbeitszeiten pro Woche
        </Heading>
        <Text as="p" size="2" color="gray">
          Pro Wochentag sind bis zu {MAX_RANGES_PER_DAY} Zeiträume möglich, zum Beispiel vormittags
          und nachmittags. Die Zeiten gelten für die Zeitzone der Praxis (Europa/Berlin) und auf
          volle 5 Minuten. Bereits gebuchte Termine bleiben unverändert.
        </Text>
        {general && <Notice tone="error">{general}</Notice>}
        <Card size="2">
          <Flex direction="column" gap="4">
            {WEEKDAYS.map(({ day, label }) => {
              const dayRows = rows.filter((row) => row.weekday === day);
              return (
                <Flex key={day} direction="column" gap="2" role="group" aria-label={label}>
                  <Flex justify="between" align="center" gap="3">
                    <Text weight="medium">{label}</Text>
                    <Button
                      type="button"
                      variant="soft"
                      size="1"
                      disabled={dayRows.length >= MAX_RANGES_PER_DAY}
                      aria-label={`${label}: Zeitraum hinzufügen`}
                      onClick={() => add(day)}
                    >
                      <PlusIcon />
                      Zeitraum
                    </Button>
                  </Flex>
                  {dayRows.length === 0 && (
                    <Text size="2" color="gray">
                      Keine Arbeitszeit
                    </Text>
                  )}
                  {dayRows.map((row, index) => (
                    <Flex key={row.key} direction="column" gap="1">
                      <Flex align="center" gap="2" wrap="wrap">
                        <TextField.Root
                          type="time"
                          step={300}
                          size="2"
                          value={row.start}
                          aria-label={`${label}, Zeitraum ${index + 1}, Beginn`}
                          aria-invalid={errors[row.key] ? true : undefined}
                          onChange={(event) => change(row.key, 'start', event.target.value)}
                        />
                        <Text size="2" color="gray">
                          bis
                        </Text>
                        <TextField.Root
                          type="time"
                          step={300}
                          size="2"
                          value={row.end}
                          aria-label={`${label}, Zeitraum ${index + 1}, Ende`}
                          aria-invalid={errors[row.key] ? true : undefined}
                          onChange={(event) => change(row.key, 'end', event.target.value)}
                        />
                        <IconButton
                          type="button"
                          variant="ghost"
                          color="gray"
                          size="2"
                          aria-label={`${label}, Zeitraum ${index + 1} entfernen`}
                          onClick={() => remove(row.key)}
                        >
                          <CloseIcon />
                        </IconButton>
                      </Flex>
                      {errors[row.key] && (
                        <Text size="2" color="red" role="alert">
                          {errors[row.key]}
                        </Text>
                      )}
                    </Flex>
                  ))}
                </Flex>
              );
            })}
          </Flex>
        </Card>
        <Flex>
          <Button type="submit" size="3" loading={saving}>
            Arbeitszeiten speichern
          </Button>
        </Flex>
      </Flex>
    </Form>
  );
}

function Absences({
  doctorId,
  absences,
  today,
  result,
}: {
  doctorId: string;
  absences: Absence[];
  today: string;
  result: StaffResult | undefined;
}) {
  const formRef = useRef<HTMLFormElement>(null);
  const [errors, setErrors] = useState<{ from?: string; to?: string }>({});
  const navigation = useNavigation();
  const intent = navigation.state === 'submitting' ? navigation.formData?.get('intent') : null;
  useFocusFirstError(formRef, errors);

  // The form checks first; this only shows what the action found if a request got past it. A new
  // result is noticed while rendering (not in an effect, which would render twice).
  const [seenResult, setSeenResult] = useState<StaffResult | undefined>(undefined);
  if (result !== seenResult) {
    setSeenResult(result);
    if (result?.absenceErrors) setErrors(result.absenceErrors);
  }
  useEffect(() => {
    if (result?.saved === 'absence') formRef.current?.reset();
  }, [result]);

  return (
    <Flex direction="column" gap="4">
      <Heading as="h3" size="4">
        Abwesenheiten
      </Heading>
      <Text as="p" size="2" color="gray">
        In diesem Zeitraum werden keine Termine angeboten. Tragen Sie den ersten und den letzten Tag
        ein; für einen einzelnen Tag wählen Sie zweimal dasselbe Datum. Gebuchte Termine verhindern
        die Eintragung.
      </Text>

      {absences.length === 0 ? (
        <Text size="2" color="gray">
          Keine anstehenden Abwesenheiten.
        </Text>
      ) : (
        <Flex asChild direction="column" gap="2">
          <ul style={{ listStyle: 'none', padding: 0, margin: 0 }}>
            {absences.map((absence) => {
              const text = describeAbsence(absence);
              return (
                <li key={absence.id}>
                  <Card size="1">
                    <Flex justify="between" align="center" gap="3" wrap="wrap">
                      <Text>{text}</Text>
                      <Form method="post">
                        <input type="hidden" name="intent" value="removeAbsence" />
                        <input type="hidden" name="absenceId" value={absence.id} />
                        <Button
                          type="submit"
                          variant="soft"
                          color="gray"
                          size="1"
                          loading={
                            intent === 'removeAbsence' &&
                            navigation.formData?.get('absenceId') === absence.id
                          }
                          aria-label={`Abwesenheit ${text} entfernen`}
                        >
                          Entfernen
                        </Button>
                      </Form>
                    </Flex>
                  </Card>
                </li>
              );
            })}
          </ul>
        </Flex>
      )}

      <Form
        method="post"
        noValidate
        ref={formRef}
        onSubmit={(event) => {
          const form = new FormData(event.currentTarget);
          const checked = validateAbsence(
            { from: String(form.get('from') ?? ''), to: String(form.get('to') ?? '') },
            today,
          );
          if ('errors' in checked) {
            event.preventDefault();
            setErrors(checked.errors);
            return;
          }
          setErrors({});
        }}
      >
        <input type="hidden" name="intent" value="absence" />
        <input type="hidden" name="doctorId" value={doctorId} />
        <Flex direction="column" gap="4">
          <Flex gap="4" wrap="wrap">
            <FormField label="Erster Tag" error={errors.from}>
              {(control) => (
                <TextField.Root {...control} name="from" type="date" size="3" min={today} />
              )}
            </FormField>
            <FormField label="Letzter Tag" error={errors.to}>
              {(control) => (
                <TextField.Root {...control} name="to" type="date" size="3" min={today} />
              )}
            </FormField>
          </Flex>
          <Flex>
            <Button type="submit" size="3" loading={intent === 'absence'}>
              Abwesenheit eintragen
            </Button>
          </Flex>
        </Flex>
      </Form>
    </Flex>
  );
}
