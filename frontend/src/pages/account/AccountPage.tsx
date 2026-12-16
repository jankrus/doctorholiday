import { AlertDialog, Badge, Button, Card, Flex, Heading, Text } from '@radix-ui/themes';
import { useEffect, useRef, useState } from 'react';
import {
  Form,
  Link,
  redirect,
  useActionData,
  useFetcher,
  useLoaderData,
  useNavigation,
  type ActionFunctionArgs,
} from 'react-router';
import { ROLE_LABEL } from '../../admin/users';
import { api, type Role, type SessionInfo } from '../../api/client';
import { errorMessage } from '../../api/errors';
import { protectedRedirect } from '../../auth/guards';
import { loadSession } from '../../auth/session';
import {
  isPasswordLengthValid,
  PASSWORD_MAX_LENGTH,
  PASSWORD_MIN_LENGTH,
  passwordLength,
  validatePasswordChange,
  type FieldErrors,
  type PasswordChangeInput,
} from '../../auth/validation';
import { FormField, useFocusFirstError } from '../../components/FormField';
import { Notice } from '../../components/Notice';
import { PageHeader } from '../../components/PageHeader';
import { PasswordField } from '../../components/PasswordField';
import { Requirement } from '../../components/Requirement';
import { toast } from '../../components/toastStore';
import { useErrorToast, useToast } from '../../components/Toasts';

type User = NonNullable<SessionInfo['user']>;

export type AccountData = { user: User };

const EVERY_ROLE: Role[] = ['PATIENT', 'STAFF', 'DOCTOR', 'ADMIN'];

/** The signed-in account (A22). Every role may open the page, once its login steps are done. */
export async function accountLoader(): Promise<AccountData | Response> {
  const session = await loadSession();
  const target = protectedRedirect(session, EVERY_ROLE);
  if (target || !session?.user) return redirect(target ?? '/login');
  return { user: session.user };
}

export type AccountResult = {
  saved?: 'password';
  fieldErrors?: FieldErrors<keyof PasswordChangeInput>;
  error?: string;
};

/** Password change (A23, BR-01, BR-15) or deletion of the own patient account (A24, BR-13). */
export async function accountAction({
  request,
}: ActionFunctionArgs): Promise<AccountResult | Response> {
  const form = await request.formData();
  const intent = String(form.get('intent') ?? '');
  try {
    if (intent === 'password') {
      const input: PasswordChangeInput = {
        currentPassword: String(form.get('currentPassword') ?? ''),
        newPassword: String(form.get('newPassword') ?? ''),
        confirmPassword: String(form.get('confirmPassword') ?? ''),
      };
      const fieldErrors = validatePasswordChange(input);
      if (fieldErrors) return { fieldErrors };
      const { response, error } = await api.POST('/api/v1/auth/password', {
        body: { currentPassword: input.currentPassword, newPassword: input.newPassword },
      });
      return response.ok ? { saved: 'password' } : { error: errorMessage(error) };
    }
    if (intent === 'delete') {
      const password = String(form.get('password') ?? '');
      if (!password) return { error: 'Bitte geben Sie Ihr Passwort ein, um das Konto zu löschen.' };
      const { response, error } = await api.POST('/api/v1/auth/account/delete', {
        body: { password },
      });
      if (!response.ok) return { error: errorMessage(error) };
      // Raised before the redirect, so the login page shows it and nothing stays in the URL.
      toast.success('Ihr Konto wurde gelöscht. Ihre persönlichen Daten sind entfernt.');
      return redirect('/login');
    }
    return { error: errorMessage(null) };
  } catch {
    return { error: errorMessage(null) };
  }
}

export function AccountPage() {
  const { user } = useLoaderData<AccountData>();

  return (
    <Flex direction="column" gap="6">
      <PageHeader title="Mein Konto">
        Hier sehen Sie Ihre Kontodaten, den Stand der Zwei-Faktor-Anmeldung und ändern Ihr Passwort.
      </PageHeader>
      <Details user={user} />
      <TwoFactor user={user} />
      <PasswordSection />
      {user.role === 'PATIENT' && <DeleteSection />}
    </Flex>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <Card size="3">
      <Flex direction="column" gap="4">
        <Heading as="h2" size="5">
          {title}
        </Heading>
        {children}
      </Flex>
    </Card>
  );
}

function Details({ user }: { user: User }) {
  return (
    <Section title="Ihre Kontodaten">
      <Flex asChild direction="column" gap="3">
        <dl style={{ margin: 0 }}>
          {[
            ['E-Mail-Adresse', user.email],
            ['Name', user.displayName?.trim() || 'nicht angegeben'],
            ['Rolle', ROLE_LABEL[user.role]],
          ].map(([term, value]) => (
            <Flex key={term} direction={{ initial: 'column', xs: 'row' }} gap="1">
              <Text asChild size="2" color="gray">
                <dt style={{ minWidth: 160 }}>{term}</dt>
              </Text>
              <Text asChild size="3">
                <dd style={{ margin: 0 }}>{value}</dd>
              </Text>
            </Flex>
          ))}
        </dl>
      </Flex>
    </Section>
  );
}

/**
 * The state of the second factor. A patient without it can set it up here (A05, the steps of the
 * login offer on `/account/mfa`); disabling it is not part of the contract.
 */
function TwoFactor({ user }: { user: User }) {
  const practice = user.role !== 'PATIENT';
  return (
    <Section title="Zwei-Faktor-Anmeldung">
      <Flex align="center" gap="3">
        <Badge color={user.mfaEnabled ? 'green' : 'gray'} size="2">
          {user.mfaEnabled ? 'aktiv' : 'nicht eingerichtet'}
        </Badge>
      </Flex>
      <Text as="p" size="2" color="gray">
        {user.mfaEnabled
          ? 'Beim Anmelden fragen wir zusätzlich nach dem Code aus Ihrer Authenticator-App.'
          : practice
            ? 'Für Ihre Rolle ist die Zwei-Faktor-Anmeldung Pflicht.'
            : 'Die Zwei-Faktor-Anmeldung ist für Patientinnen und Patienten freiwillig. Mit ihr bleibt Ihr Konto auch dann geschützt, wenn jemand Ihr Passwort kennt.'}
        {practice &&
          user.mfaEnabled &&
          ' Für Ihre Rolle ist sie Pflicht und lässt sich nicht abschalten.'}
      </Text>
      {!practice && !user.mfaEnabled && (
        <Button asChild variant="soft" size="2" style={{ alignSelf: 'start' }}>
          <Link to="/account/mfa">Zwei-Faktor-Anmeldung einrichten</Link>
        </Button>
      )}
    </Section>
  );
}

function PasswordSection() {
  const result = useActionData<AccountResult>();
  const toastApi = useToast();
  const navigation = useNavigation();
  const submitting =
    navigation.state === 'submitting' && navigation.formData?.get('intent') === 'password';
  const formRef = useRef<HTMLFormElement>(null);
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [confirm, setConfirm] = useState('');
  const [seen, setSeen] = useState(result);
  // A saved password empties the fields. A new result is noticed while rendering, not in an
  // effect (react-hooks/set-state-in-effect).
  if (result !== seen) {
    setSeen(result);
    if (result?.saved) {
      setCurrent('');
      setNext('');
      setConfirm('');
    }
  }
  useEffect(() => {
    if (result?.saved) {
      toastApi.success('Ihr Passwort wurde geändert. Alle anderen Anmeldungen wurden beendet.');
    }
  }, [result, toastApi]);
  useFocusFirstError(formRef, result?.fieldErrors);
  useErrorToast(result);

  const errors = result?.fieldErrors ?? {};
  const length = passwordLength(next);

  return (
    <Section title="Passwort ändern">
      <Form method="post" noValidate ref={formRef}>
        <input type="hidden" name="intent" value="password" />
        <Flex direction="column" gap="5">
          <FormField label="Aktuelles Passwort" error={errors.currentPassword}>
            {(control) => (
              <PasswordField
                {...control}
                name="currentPassword"
                size="3"
                autoComplete="current-password"
                value={current}
                onChange={(event) => setCurrent(event.target.value)}
              />
            )}
          </FormField>
          <FormField
            label="Neues Passwort"
            error={errors.newPassword}
            hint={
              <Flex direction="column" gap="1">
                <Requirement met={isPasswordLengthValid(next)}>
                  {length > PASSWORD_MAX_LENGTH
                    ? `Höchstens ${PASSWORD_MAX_LENGTH} Zeichen`
                    : `Mindestens ${PASSWORD_MIN_LENGTH} Zeichen`}
                </Requirement>
                <Text as="p" size="2" color="gray">
                  Nach der Änderung werden alle anderen Anmeldungen beendet.
                </Text>
              </Flex>
            }
          >
            {(control) => (
              <PasswordField
                {...control}
                name="newPassword"
                size="3"
                autoComplete="new-password"
                value={next}
                onChange={(event) => setNext(event.target.value)}
              />
            )}
          </FormField>
          <FormField
            label="Neues Passwort wiederholen"
            error={errors.confirmPassword}
            hint={
              confirm && (
                <Requirement met={confirm === next}>Passwörter stimmen überein</Requirement>
              )
            }
          >
            {(control) => (
              <PasswordField
                {...control}
                name="confirmPassword"
                size="3"
                autoComplete="new-password"
                value={confirm}
                onChange={(event) => setConfirm(event.target.value)}
              />
            )}
          </FormField>
          <Flex>
            <Button type="submit" size="3" loading={submitting}>
              Passwort ändern
            </Button>
          </Flex>
        </Flex>
      </Form>
    </Section>
  );
}

function DeleteSection() {
  const fetcher = useFetcher<AccountResult>();
  const [open, setOpen] = useState(false);
  const submitting = fetcher.state !== 'idle';
  const failure = fetcher.data?.error;

  return (
    <Section title="Konto löschen">
      <Text as="p" size="2" color="gray">
        Wenn Sie Ihr Konto löschen, werden Ihre künftigen Termine abgesagt und Ihre persönlichen
        Daten (E-Mail-Adresse und Name) entfernt. Sie werden abgemeldet. Das lässt sich nicht
        rückgängig machen.
      </Text>
      <Flex>
        <AlertDialog.Root
          open={open}
          onOpenChange={(next) => {
            // While the deletion runs the dialog stays: closing now would reset the fetcher and drop the
            // redirect and the notice of a success, although the backend may already have deleted the
            // account and ended the session, and the person would think they had cancelled.
            if (!next && fetcher.state !== 'idle') return;
            setOpen(next);
            // An old error must not show up when the dialog opens again.
            if (!next) fetcher.reset();
          }}
        >
          <AlertDialog.Trigger>
            <Button variant="soft" color="red" size="3">
              Konto löschen …
            </Button>
          </AlertDialog.Trigger>
          <AlertDialog.Content maxWidth="480px">
            <fetcher.Form method="post" action="/account" noValidate>
              <input type="hidden" name="intent" value="delete" />
              <Flex direction="column" gap="4">
                <AlertDialog.Title size="5" mb="0">
                  Konto endgültig löschen?
                </AlertDialog.Title>
                <AlertDialog.Description size="3">
                  Ihre künftigen Termine werden abgesagt, Ihre persönlichen Daten entfernt, und Sie
                  werden abgemeldet. Vergangene Termine bleiben ohne Ihre Daten erhalten. Zur
                  Bestätigung geben Sie bitte Ihr Passwort ein.
                </AlertDialog.Description>
                <FormField label="Passwort">
                  {(control) => (
                    <PasswordField
                      {...control}
                      name="password"
                      size="3"
                      autoComplete="current-password"
                    />
                  )}
                </FormField>
                {/* Inside the modal dialog: a toast outside it would be inert (ui-design.md, section 7). */}
                {failure && <Notice tone="error">{failure}</Notice>}
                <Flex direction={{ initial: 'column-reverse', xs: 'row' }} gap="3" justify="end">
                  <AlertDialog.Cancel>
                    <Button
                      type="button"
                      variant="soft"
                      color="gray"
                      size="3"
                      disabled={submitting}
                    >
                      Abbrechen
                    </Button>
                  </AlertDialog.Cancel>
                  <Button type="submit" color="red" size="3" loading={submitting}>
                    Konto endgültig löschen
                  </Button>
                </Flex>
              </Flex>
            </fetcher.Form>
          </AlertDialog.Content>
        </AlertDialog.Root>
      </Flex>
    </Section>
  );
}
