import { AlertDialog, Box, Button, Card, Checkbox, Flex, Text, TextField } from '@radix-ui/themes';
import { useEffect, useState, type ReactNode } from 'react';
import {
  Form,
  redirect,
  useActionData,
  useBlocker,
  useFetcher,
  useLoaderData,
  useNavigate,
  useNavigation,
  type ActionFunctionArgs,
  type ShouldRevalidateFunction,
} from 'react-router';
import { api, type MfaEnrollment, type SessionInfo } from '../../api/client';
import { errorMessage } from '../../api/errors';
import { homePath } from '../../auth/guards';
import {
  normalizeRecoveryCode,
  normalizeTotpCode,
  recoveryCodeError,
  totpCodeError,
} from '../../auth/validation';
import { CopyButton } from '../../components/CopyButton';
import { FormField, type FieldControlProps } from '../../components/FormField';
import { DownloadIcon } from '../../components/icons';
import { LogoutButton } from '../../components/LogoutButton';
import { Notice } from '../../components/Notice';
import { OtpInput } from '../../components/OtpInput';
import { PageHeader } from '../../components/PageHeader';
import { PasswordField } from '../../components/PasswordField';
import { QrCode } from '../../components/QrCode';
import { useErrorToast, useToast } from '../../components/Toasts';
import './MfaPage.css';

type Mode = 'totp' | 'recovery';
type FormResult = { fieldError?: string; error?: string };
type ChallengeResult = FormResult & { mode: Mode };
type EnrollResult = FormResult & { enrollment?: MfaEnrollment };
type ConfirmResult = FormResult & { recoveryCodes?: string[]; session?: SessionInfo };

async function verify(body: { code: string } | { recoveryCode: string }) {
  try {
    const { data, error } = await api.POST('/api/v1/auth/mfa/verify', { body });
    return data ? { data } : { error: errorMessage(error) };
  } catch {
    return { error: errorMessage(null) };
  }
}

/** The password is asked again, so a stolen session cannot enrol someone else's app. */
async function enroll(password: string): Promise<EnrollResult> {
  if (!password) return { fieldError: 'Bitte geben Sie Ihr Passwort ein.' };
  try {
    const { data, error } = await api.POST('/api/v1/auth/mfa/enroll', { body: { password } });
    return data ? { enrollment: data } : { error: errorMessage(error) };
  } catch {
    return { error: errorMessage(null) };
  }
}

/** The first code enables MFA and returns the recovery codes, once (BR-07). */
async function confirmEnrollment(raw: string): Promise<ConfirmResult> {
  const code = normalizeTotpCode(raw);
  const fieldError = totpCodeError(code);
  if (fieldError) return { fieldError };
  const result = await verify({ code });
  if (!result.data) return { error: result.error };
  return { recoveryCodes: result.data.recoveryCodes ?? [], session: result.data.session };
}

async function decline(): Promise<FormResult | Response> {
  try {
    const { response, error } = await api.POST('/api/v1/auth/mfa/decline');
    // The index route reloads the session (no offer any more) and picks the start page.
    return response.ok ? redirect('/') : { error: errorMessage(error) };
  } catch {
    return { error: errorMessage(null) };
  }
}

/**
 * Four intents: `enroll` checks the password again and creates a TOTP secret, `confirm` enables
 * MFA with the first code and returns the recovery codes, `decline` turns down the optional offer
 * for patients (BR-26), anything else is the login challenge (TOTP or recovery code).
 */
export async function mfaAction({
  request,
}: ActionFunctionArgs): Promise<EnrollResult | ConfirmResult | ChallengeResult | Response> {
  const form = await request.formData();
  const intent = form.get('intent');
  const raw = String(form.get('code') ?? '');

  if (intent === 'enroll') return enroll(String(form.get('password') ?? ''));
  if (intent === 'decline') return decline();

  if (intent === 'confirm') return confirmEnrollment(raw);

  const mode: Mode = form.get('mode') === 'recovery' ? 'recovery' : 'totp';
  const code = mode === 'totp' ? normalizeTotpCode(raw) : normalizeRecoveryCode(raw);
  const fieldError = mode === 'totp' ? totpCodeError(code) : recoveryCodeError(code);
  if (fieldError) return { mode, fieldError };
  const result = await verify(mode === 'totp' ? { code } : { recoveryCode: code });
  if (result.data) return redirect(homePath(result.data.session));
  return { mode, error: result.error };
}

/**
 * The enrolment of a patient who set it up later, from the account page (A05). Only the two
 * enrolment intents: there is no login challenge and no offer to decline here.
 */
export async function accountMfaAction({
  request,
}: ActionFunctionArgs): Promise<EnrollResult | ConfirmResult> {
  const form = await request.formData();
  const intent = form.get('intent');
  if (intent === 'enroll') return enroll(String(form.get('password') ?? ''));
  if (intent === 'confirm') return confirmEnrollment(String(form.get('code') ?? ''));
  return { error: errorMessage(null) };
}

/**
 * The step guard must not run again after an action on this page: confirming the enrolment makes
 * the session `ACTIVE`, and the guard would redirect before the recovery codes are shown.
 */
export const mfaShouldRevalidate: ShouldRevalidateFunction = () => false;

/**
 * Three variants: the login challenge (`MFA_PENDING`), the mandatory enrolment for practice roles
 * (`MFA_ENROLLMENT_REQUIRED`) and the optional one for patients who have not answered the offer
 * yet (`ACTIVE` with `mfaOfferPending`, BR-26).
 */
export function MfaPage() {
  const session = useLoaderData<SessionInfo>();
  if (session.state === 'MFA_PENDING') return <MfaChallenge />;
  return <MfaEnrollment optional={session.state === 'ACTIVE'} />;
}

/**
 * Changes after every failed attempt. Used as `key`, it remounts the code input: the input is
 * empty again and takes the focus for the next code.
 */
function useAttemptKey(result: FormResult | undefined): number {
  const [attempt, setAttempt] = useState(0);
  const [seen, setSeen] = useState(result);
  // A new result is noticed while rendering (not in an effect, which would render twice): React
  // re-renders at once with the new state, before anything is committed.
  if (result !== seen) {
    setSeen(result);
    if (result?.error || result?.fieldError) setAttempt((n) => n + 1);
  }
  return attempt;
}

/** App codes get one box per digit; recovery codes (`xxxxx-xxxxx`) a single text field. */
function CodeInput({
  mode,
  label,
  autoFocus,
  ...control
}: FieldControlProps & { mode: Mode; label: string; autoFocus: boolean }) {
  if (mode === 'totp') {
    return <OtpInput {...control} label={label} name="code" autoFocus={autoFocus} />;
  }
  return (
    <TextField.Root
      {...control}
      name="code"
      size="3"
      className="mfa-code-input"
      autoComplete="one-time-code"
      placeholder="xxxxx-xxxxx"
      autoCapitalize="off"
      spellCheck={false}
      autoFocus={autoFocus}
    />
  );
}

function MfaChallenge() {
  const result = useActionData<ChallengeResult>();
  const submitting = useNavigation().state === 'submitting';
  const [mode, setMode] = useState<Mode>('totp');
  const current = result?.mode === mode ? result : undefined;
  const attempt = useAttemptKey(current);
  const toast = useToast();
  useErrorToast(result);

  return (
    <Flex direction="column" gap="6">
      <PageHeader title="Anmeldung bestätigen">
        {mode === 'totp'
          ? 'Geben Sie den 6-stelligen Code aus Ihrer Authenticator-App ein.'
          : 'Geben Sie einen Ihrer Wiederherstellungscodes ein. Jeder Code funktioniert nur einmal.'}
      </PageHeader>

      <Form method="post" noValidate key={mode}>
        <input type="hidden" name="mode" value={mode} />
        <Flex direction="column" gap="5">
          <FormField
            label={mode === 'totp' ? 'Bestätigungscode' : 'Wiederherstellungscode'}
            error={current?.fieldError}
          >
            {(control) => (
              <CodeInput
                {...control}
                key={attempt}
                mode={mode}
                label={mode === 'totp' ? 'Bestätigungscode' : 'Wiederherstellungscode'}
                autoFocus
              />
            )}
          </FormField>
          <Button type="submit" size="3" loading={submitting}>
            Bestätigen
          </Button>
        </Flex>
      </Form>

      <Flex direction="column" gap="4" align="start">
        <Button
          type="button"
          variant="ghost"
          size="2"
          onClick={() => {
            // The error was about the other kind of code.
            toast.dismissErrors();
            setMode(mode === 'totp' ? 'recovery' : 'totp');
          }}
        >
          {mode === 'totp'
            ? 'Kein Zugriff auf die App? Wiederherstellungscode verwenden'
            : 'Stattdessen den Code aus der App verwenden'}
        </Button>
        <LogoutButton>Abbrechen und abmelden</LogoutButton>
      </Flex>
    </Flex>
  );
}

/** Leaves the flow: optional enrolment declines the offer, mandatory enrolment logs out. */
function LeaveEnrollment({ optional }: { optional: boolean }) {
  const decline = useFetcher<FormResult>();
  useErrorToast(decline.data);
  if (!optional) {
    return (
      <Box>
        <LogoutButton>Abbrechen und abmelden</LogoutButton>
      </Box>
    );
  }
  return (
    <Flex direction="column" gap="3" align="start">
      <decline.Form method="post">
        <input type="hidden" name="intent" value="decline" />
        <Button
          type="submit"
          variant="ghost"
          color="gray"
          size="2"
          loading={decline.state !== 'idle'}
        >
          Ohne zweiten Faktor fortfahren
        </Button>
      </decline.Form>
      <Text as="p" size="2" color="gray">
        Wir fragen Sie danach nicht noch einmal.
      </Text>
    </Flex>
  );
}

/**
 * `leave` and `next` are for use outside the login flow: the account page offers its own way out
 * and goes back to the account after the recovery codes (the login flow logs out or declines, and
 * continues at the start page of the role).
 */
export function MfaEnrollment({
  optional,
  leave,
  next,
}: {
  optional: boolean;
  leave?: ReactNode;
  next?: string;
}) {
  const enroll = useFetcher<EnrollResult>();
  const confirm = useFetcher<ConfirmResult>();
  const attempt = useAttemptKey(confirm.data);
  const passwordAttempt = useAttemptKey(enroll.data);
  const enrollment = enroll.data?.enrollment;
  useErrorToast(enroll.data);
  useErrorToast(confirm.data);

  if (confirm.data?.recoveryCodes && confirm.data.session) {
    return (
      <RecoveryCodes
        codes={confirm.data.recoveryCodes}
        next={next ?? homePath(confirm.data.session)}
      />
    );
  }

  if (!enrollment) {
    return (
      <Flex direction="column" gap="6">
        {optional ? (
          <PageHeader title="Konto zusätzlich schützen?">
            Mit einem zweiten Faktor bleibt Ihr Konto auch dann sicher, wenn jemand Ihr Passwort
            kennt: Bei der Anmeldung geben Sie zusätzlich einen Code aus einer Authenticator-App auf
            Ihrem Smartphone ein. Das ist freiwillig und dauert etwa zwei Minuten.
          </PageHeader>
        ) : (
          <PageHeader title="Zweiten Faktor einrichten">
            Konten des Praxisteams sind zusätzlich zum Passwort mit einem zweiten Faktor geschützt.
            Dafür brauchen Sie eine Authenticator-App auf Ihrem Smartphone. Die Einrichtung dauert
            etwa zwei Minuten.
          </PageHeader>
        )}
        <enroll.Form method="post" noValidate>
          <input type="hidden" name="intent" value="enroll" />
          <Flex direction="column" gap="5">
            <FormField
              label="Passwort"
              hint="Zur Sicherheit bestätigen Sie die Einrichtung mit Ihrem Passwort."
              error={enroll.data?.fieldError}
            >
              {(control) => (
                // Remounted empty after a failed attempt.
                <PasswordField
                  {...control}
                  key={passwordAttempt}
                  name="password"
                  size="3"
                  autoComplete="current-password"
                  autoFocus={passwordAttempt > 0}
                />
              )}
            </FormField>
            <Button type="submit" size="3" loading={enroll.state !== 'idle'} className="mfa-full">
              {optional ? 'Zweiten Faktor einrichten' : 'Einrichtung starten'}
            </Button>
          </Flex>
        </enroll.Form>
        {leave ?? <LeaveEnrollment optional={optional} />}
      </Flex>
    );
  }

  return (
    <Flex direction="column" gap="6">
      <PageHeader title="Zweiten Faktor einrichten">
        Verbinden Sie Ihre Authenticator-App in drei Schritten mit Ihrem Konto.
      </PageHeader>

      <ol className="mfa-steps">
        <li>
          <Text as="p" size="3" weight="medium">
            App öffnen
          </Text>
          <Text as="p" size="2" color="gray">
            Öffnen Sie Ihre Authenticator-App und fügen Sie ein neues Konto hinzu.
          </Text>
        </li>
        <li>
          <Text as="p" size="3" weight="medium">
            QR-Code scannen
          </Text>
          <Flex direction="column" gap="3" mt="3">
            <Card size="2" className="mfa-qr">
              <QrCode value={enrollment.otpauthUri} label="QR-Code für die Authenticator-App" />
            </Card>
            <details className="mfa-secret">
              <summary>
                <Text size="2">Scannen nicht möglich? Schlüssel manuell eingeben</Text>
              </summary>
              <Flex direction="column" gap="3" align="start" mt="3">
                <Text as="p" size="2" color="gray">
                  Geben Sie diesen Schlüssel in der App ein (zeitbasiert, 6 Ziffern):
                </Text>
                <code className="mfa-secret__value">{groupSecret(enrollment.secret)}</code>
                <CopyButton text={enrollment.secret}>Schlüssel kopieren</CopyButton>
              </Flex>
            </details>
          </Flex>
        </li>
        <li>
          <Text as="p" size="3" weight="medium">
            Code eingeben
          </Text>
          <Box mt="3">
            <confirm.Form method="post" noValidate>
              <input type="hidden" name="intent" value="confirm" />
              <Flex direction="column" gap="5">
                <FormField
                  label="Bestätigungscode"
                  hint="Die App zeigt einen 6-stelligen Code, der sich alle 30 Sekunden ändert."
                  error={confirm.data?.fieldError}
                >
                  {(control) => (
                    // No focus on first show, so the page does not jump past the QR code.
                    <CodeInput
                      {...control}
                      key={attempt}
                      mode="totp"
                      label="Bestätigungscode"
                      autoFocus={attempt > 0}
                    />
                  )}
                </FormField>
                <Button type="submit" size="3" loading={confirm.state !== 'idle'}>
                  Bestätigen und aktivieren
                </Button>
              </Flex>
            </confirm.Form>
          </Box>
        </li>
      </ol>

      {leave ?? <LeaveEnrollment optional={optional} />}
    </Flex>
  );
}

/** Base32 secret in groups of four, easier to type: `ABCD EFGH …`. */
function groupSecret(secret: string): string {
  return secret.replace(/(.{4})(?=.)/g, '$1 ');
}

function downloadCodes(codes: string[]) {
  const text = [
    'Doctor Holiday – Wiederherstellungscodes',
    'Jeder Code funktioniert nur einmal.',
    '',
    ...codes,
    '',
  ].join('\n');
  const url = URL.createObjectURL(new Blob([text], { type: 'text/plain;charset=utf-8' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = 'doctor-holiday-wiederherstellungscodes.txt';
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 0);
}

/**
 * Shown exactly once after the enrolment (BR-07). The codes live only in this component's state
 * and are gone once the user continues.
 *
 * Until the box is ticked, leaving the page asks first: the codes cannot be shown or made again,
 * and MFA is already on. Inside the app (the account page) the header stays clickable, and the back
 * button and a reload lose the codes too. The question is a dialog, not a hard block, so logging out
 * still works.
 */
function RecoveryCodes({ codes, next }: { codes: string[]; next: string }) {
  const navigate = useNavigate();
  const [saved, setSaved] = useState(false);
  const blocker = useBlocker(
    ({ currentLocation, nextLocation }) =>
      !saved && currentLocation.pathname !== nextLocation.pathname,
  );
  useEffect(() => {
    if (saved) return;
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [saved]);

  return (
    <Flex direction="column" gap="6">
      <AlertDialog.Root open={blocker.state === 'blocked'}>
        <AlertDialog.Content maxWidth="480px">
          <Flex direction="column" gap="4">
            <AlertDialog.Title size="5" mb="0">
              Codes noch nicht gesichert
            </AlertDialog.Title>
            <AlertDialog.Description size="3">
              Die Wiederherstellungscodes werden nur jetzt angezeigt und lassen sich nicht noch
              einmal abrufen. Wenn Sie die Seite verlassen, sind sie verloren.
            </AlertDialog.Description>
            <Flex direction={{ initial: 'column-reverse', xs: 'row' }} gap="3" justify="end">
              <Button
                type="button"
                variant="soft"
                color="gray"
                size="3"
                onClick={() => blocker.state === 'blocked' && blocker.proceed()}
              >
                Ohne Sichern verlassen
              </Button>
              <Button
                type="button"
                size="3"
                autoFocus
                onClick={() => blocker.state === 'blocked' && blocker.reset()}
              >
                Hier bleiben
              </Button>
            </Flex>
          </Flex>
        </AlertDialog.Content>
      </AlertDialog.Root>

      <PageHeader title="Wiederherstellungscodes sichern">
        Falls Sie keinen Zugriff auf Ihre App haben, melden Sie sich mit einem dieser Codes an.
        Jeder Code funktioniert nur einmal. Die Codes werden nur jetzt angezeigt.
      </PageHeader>

      {/* Part of the page content, not a transient message: it stays inline (ui-design.md, section 7). */}
      <Notice tone="success">Die Zwei-Faktor-Authentifizierung ist aktiv.</Notice>

      <Card size="3">
        <ol className="mfa-recovery-codes" aria-label="Wiederherstellungscodes">
          {codes.map((code) => (
            <li key={code}>
              <code>{code}</code>
            </li>
          ))}
        </ol>
        <Flex gap="3" mt="4" wrap="wrap">
          <CopyButton text={codes.join('\n')}>Codes kopieren</CopyButton>
          <Button type="button" variant="soft" size="2" onClick={() => downloadCodes(codes)}>
            <DownloadIcon />
            Herunterladen
          </Button>
        </Flex>
      </Card>

      <Text as="label" size="2">
        <Flex gap="2" align="start">
          <Checkbox
            size="2"
            checked={saved}
            onCheckedChange={(checked) => setSaved(checked === true)}
          />
          Ich habe die Codes sicher aufbewahrt, zum Beispiel im Passwort-Manager oder ausgedruckt.
        </Flex>
      </Text>

      <Button type="button" size="3" disabled={!saved} onClick={() => navigate(next)}>
        Weiter
      </Button>
    </Flex>
  );
}
