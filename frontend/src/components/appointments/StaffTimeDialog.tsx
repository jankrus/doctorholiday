import {
  Button,
  Callout,
  DataList,
  Dialog,
  Flex,
  RadioCards,
  SegmentedControl,
  Text,
  TextField,
} from '@radix-ui/themes';
import { useEffect, useId, useRef, useState } from 'react';
import { Link as RouterLink, useFetcher } from 'react-router';
import type { Appointment } from '../../appointments/api';
import {
  needsFasting,
  reasonLabel,
  REASONS,
  type AppointmentReason,
} from '../../appointments/reasons';
import {
  dateKey,
  formatDateTime,
  formatDay,
  formatTimeRange,
  mondayOf,
} from '../../appointments/time';
import { partyLabel, type BookingFieldErrors, type BookingParty } from '../../staff/appointments';
import { FormField } from '../FormField';
import { AlertIcon, InfoIcon, SuccessIcon } from '../icons';
import '../FormField.css';
import { Notice } from '../Notice';
import type { TimeOption } from './AvailabilityBrowser';
import './TimeDialog.css';

/** What the staff book and reschedule actions return to the dialog. */
export type StaffTimeResult =
  | { appointment: Appointment }
  | {
      error?: string;
      conflict?: boolean;
      fieldErrors?: BookingFieldErrors & { reason?: string };
    };

type Props = {
  mode: 'book' | 'reschedule';
  option: TimeOption;
  /** The appointment being moved (reschedule only). */
  current?: Appointment;
  today: string;
  /** Called with the appointment once it was booked or moved. */
  onClose: (done?: Appointment) => void;
};

const TEXT = {
  book: {
    title: 'Termin für Patientin/Patient buchen',
    submit: 'Termin buchen',
    done: 'Termin gebucht',
  },
  reschedule: {
    title: 'Termin verschieben',
    submit: 'Termin verschieben',
    done: 'Termin verschoben',
  },
};

/** The appointment list of the practice, opened at the week of `startsAt`. */
export function listLink(startsAt: string): string {
  return `/staff/appointments?week=${mondayOf(dateKey(new Date(startsAt)))}`;
}

/**
 * Confirms a time the practice books or moves for someone else: for a booking, the patient (by
 * e-mail) or the guest (name and phone, BR-24) and the reason category (BR-10); the doctor if
 * several are free. The practice is not bound to the online deadline, so none is shown.
 */
export function StaffTimeDialog({ mode, option, current, today, onClose }: Props) {
  const fetcher = useFetcher<StaffTimeResult>();
  const result = fetcher.data;
  const done = result && 'appointment' in result ? result.appointment : undefined;
  const failure = result && !('appointment' in result) ? result : undefined;
  const errors = failure?.fieldErrors;
  const submitting = fetcher.state !== 'idle';
  const [doctorId, setDoctorId] = useState(option.doctors[0]?.id ?? '');
  const [party, setParty] = useState<BookingParty>('patient');
  const [reason, setReason] = useState<AppointmentReason | ''>('');
  const reasonLabelId = useId();
  const doctorLabelId = useId();
  const formRef = useRef<HTMLFormElement>(null);
  const text = TEXT[mode];

  useEffect(() => {
    // Validate on submit: focus moves to the first field with an error (form behaviour 2).
    const first = errors && Object.keys(errors)[0];
    if (!first) return;
    const field = formRef.current?.querySelector<HTMLElement>(
      first === 'reason' ? '[data-field="reason"] button' : `[name="${first}"]`,
    );
    field?.focus();
  }, [errors]);

  const day = formatDay(dateKey(new Date(option.startsAt)), today);
  const doctor = option.doctors.find(({ id }) => id === doctorId);

  return (
    <Dialog.Root open onOpenChange={(open) => !open && onClose(done)}>
      <Dialog.Content maxWidth="560px" aria-describedby={undefined}>
        {done ? (
          <Flex direction="column" gap="5">
            <Flex direction="column" align="center" gap="3" pt="2">
              <span className="time-dialog__done-icon">
                <SuccessIcon size={32} />
              </span>
              <Dialog.Title size="6" align="center" mb="0">
                {text.done}
              </Dialog.Title>
              <Text as="p" size="3" color="gray" align="center" role="status">
                {formatDateTime(done.startsAt, today)} bei {done.doctor.displayName} für{' '}
                {partyLabel(done).name}
              </Text>
            </Flex>
            <Flex direction={{ initial: 'column-reverse', xs: 'row' }} gap="3" justify="end">
              {mode === 'book' && (
                <Button variant="soft" color="gray" size="3" onClick={() => onClose(done)}>
                  Weiteren Termin buchen
                </Button>
              )}
              <Button asChild size="3">
                <RouterLink to={listLink(done.startsAt)}>Zur Terminliste</RouterLink>
              </Button>
            </Flex>
          </Flex>
        ) : failure?.conflict ? (
          // Taken meanwhile (409): retrying cannot work, so the only way on is another time.
          <Flex direction="column" gap="5">
            <Dialog.Title size="6" mb="0">
              {text.title}
            </Dialog.Title>
            <Notice tone="error">{failure.error}</Notice>
            <Text as="p" size="3" color="gray">
              {day}, {formatTimeRange(option.startsAt, option.endsAt)}
            </Text>
            <Flex justify="end">
              <Button size="3" onClick={() => onClose()} autoFocus>
                Andere Uhrzeit wählen
              </Button>
            </Flex>
          </Flex>
        ) : (
          // autoComplete off: the browser should not remember other people's contact data.
          <fetcher.Form method="post" noValidate autoComplete="off" ref={formRef}>
            <input type="hidden" name="startsAt" value={option.startsAt} />
            <input type="hidden" name="doctorId" value={doctorId} />
            <input type="hidden" name="party" value={party} />
            <Flex direction="column" gap="5">
              <Dialog.Title size="6" mb="0">
                {text.title}
              </Dialog.Title>

              {/* Inside the modal dialog: a toast outside it would be inert (ui-design.md, section 7). */}
              {failure?.error && <Notice tone="error">{failure.error}</Notice>}

              <DataList.Root orientation={{ initial: 'vertical', xs: 'horizontal' }} size="2">
                {current && (
                  <>
                    <DataList.Item>
                      <DataList.Label minWidth="120px">Für</DataList.Label>
                      <DataList.Value>
                        <Text weight="medium">{partyLabel(current).name}</Text>
                      </DataList.Value>
                    </DataList.Item>
                    <DataList.Item>
                      <DataList.Label minWidth="120px">Bisher</DataList.Label>
                      <DataList.Value>
                        <Text color="gray" className="time-dialog__old">
                          {formatDateTime(current.startsAt, today)}, {current.doctor.displayName}
                        </Text>
                      </DataList.Value>
                    </DataList.Item>
                  </>
                )}
                <DataList.Item>
                  <DataList.Label minWidth="120px">{current ? 'Neuer Tag' : 'Tag'}</DataList.Label>
                  <DataList.Value>
                    <Text weight="medium">{day}</Text>
                  </DataList.Value>
                </DataList.Item>
                <DataList.Item>
                  <DataList.Label minWidth="120px">Uhrzeit</DataList.Label>
                  <DataList.Value>
                    <Text weight="medium">{formatTimeRange(option.startsAt, option.endsAt)}</Text>
                  </DataList.Value>
                </DataList.Item>
                {option.doctors.length === 1 && (
                  <DataList.Item>
                    <DataList.Label minWidth="120px">Ärztin/Arzt</DataList.Label>
                    <DataList.Value>
                      <Text weight="medium">{doctor?.displayName}</Text>
                    </DataList.Value>
                  </DataList.Item>
                )}
                {current && (
                  <DataList.Item>
                    <DataList.Label minWidth="120px">Grund</DataList.Label>
                    <DataList.Value>{reasonLabel(current.reason)}</DataList.Value>
                  </DataList.Item>
                )}
              </DataList.Root>

              {option.doctors.length > 1 && (
                <Flex direction="column" gap="2">
                  <Text id={doctorLabelId} size="2" weight="medium">
                    Ärztin/Arzt
                  </Text>
                  <RadioCards.Root
                    value={doctorId}
                    onValueChange={setDoctorId}
                    aria-labelledby={doctorLabelId}
                    columns={{ initial: '1', xs: '2' }}
                    gap="2"
                  >
                    {option.doctors.map((d) => (
                      <RadioCards.Item key={d.id} value={d.id}>
                        {d.displayName}
                      </RadioCards.Item>
                    ))}
                  </RadioCards.Root>
                </Flex>
              )}

              {mode === 'book' && (
                <>
                  <Flex direction="column" gap="2">
                    <Text size="2" weight="medium">
                      Für wen?
                    </Text>
                    <SegmentedControl.Root
                      value={party}
                      onValueChange={(value) => setParty(value as BookingParty)}
                      aria-label="Für wen?"
                    >
                      <SegmentedControl.Item value="patient">Patientenkonto</SegmentedControl.Item>
                      <SegmentedControl.Item value="guest">Gast ohne Konto</SegmentedControl.Item>
                    </SegmentedControl.Root>
                  </Flex>

                  {party === 'patient' ? (
                    <FormField
                      label="E-Mail-Adresse des Patientenkontos"
                      hint="Das Konto muss aktiv sein."
                      error={errors?.patientEmail}
                    >
                      {(control) => (
                        <TextField.Root
                          {...control}
                          name="patientEmail"
                          type="email"
                          size="3"
                          inputMode="email"
                          spellCheck={false}
                          maxLength={254}
                        />
                      )}
                    </FormField>
                  ) : (
                    <>
                      <FormField label="Name" error={errors?.guestName}>
                        {(control) => (
                          <TextField.Root
                            {...control}
                            name="guestName"
                            size="3"
                            spellCheck={false}
                            maxLength={100}
                          />
                        )}
                      </FormField>
                      <FormField
                        label="Telefonnummer"
                        hint="Mit Ländervorwahl, z. B. +49 170 1234567. Die Kontaktdaten werden 30 Tage nach dem Termin gelöscht."
                        error={errors?.guestPhone}
                      >
                        {(control) => (
                          <TextField.Root
                            {...control}
                            name="guestPhone"
                            type="tel"
                            size="3"
                            inputMode="tel"
                            maxLength={24}
                          />
                        )}
                      </FormField>
                    </>
                  )}

                  <Flex direction="column" gap="2" data-field="reason">
                    <Text id={reasonLabelId} size="2" weight="medium">
                      Grund des Termins
                    </Text>
                    <RadioCards.Root
                      name="reason"
                      value={reason}
                      onValueChange={(value) => setReason(value as AppointmentReason)}
                      aria-labelledby={reasonLabelId}
                      aria-describedby={`${reasonLabelId}-message`}
                      aria-invalid={errors?.reason ? true : undefined}
                      aria-required
                      columns={{ initial: '1', xs: '2' }}
                      gap="2"
                      size="1"
                    >
                      {REASONS.map(({ value, label }) => (
                        <RadioCards.Item key={value} value={value} className="time-dialog__reason">
                          {label}
                        </RadioCards.Item>
                      ))}
                    </RadioCards.Root>
                    {errors?.reason ? (
                      <Text
                        id={`${reasonLabelId}-message`}
                        size="2"
                        color="red"
                        className="form-field__error"
                      >
                        <AlertIcon size={16} />
                        {errors.reason}
                      </Text>
                    ) : (
                      <Text id={`${reasonLabelId}-message`} size="2" color="gray">
                        Nur eine Kategorie, keine Beschwerden.
                      </Text>
                    )}
                  </Flex>
                  {needsFasting(reason || undefined) && (
                    <Callout.Root color="amber" highContrast size="1">
                      <Callout.Icon>
                        <InfoIcon />
                      </Callout.Icon>
                      <Callout.Text>
                        Bitte weisen Sie darauf hin, nüchtern zu erscheinen.
                      </Callout.Text>
                    </Callout.Root>
                  )}
                </>
              )}

              <Flex direction={{ initial: 'column-reverse', xs: 'row' }} gap="3" justify="end">
                <Dialog.Close>
                  <Button type="button" variant="soft" color="gray" size="3">
                    Abbrechen
                  </Button>
                </Dialog.Close>
                <Button type="submit" size="3" loading={submitting}>
                  {text.submit}
                </Button>
              </Flex>
            </Flex>
          </fetcher.Form>
        )}
      </Dialog.Content>
    </Dialog.Root>
  );
}
