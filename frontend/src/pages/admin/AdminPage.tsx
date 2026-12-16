import {
  AlertDialog,
  Badge,
  Button,
  Callout,
  Card,
  Code,
  Flex,
  Heading,
  Select,
  Text,
  TextField,
} from '@radix-ui/themes';
import { useEffect, useRef, useState } from 'react';
import {
  Form,
  Link as RouterLink,
  useActionData,
  useFetcher,
  useLoaderData,
  useNavigation,
  useSearchParams,
  type ActionFunctionArgs,
  type LoaderFunctionArgs,
} from 'react-router';
import {
  fetchUsers,
  filterFromSearch,
  PAGE_SIZE,
  PRACTICE_ROLES,
  ROLE_LABEL,
  userName,
  validateInvitation,
  type Invitation,
  type InvitationErrors,
  type User,
  type UserFilter,
  type UserPage,
} from '../../admin/users';
import { api, type Role } from '../../api/client';
import { errorCode, errorMessage } from '../../api/errors';
import { formatDateTime } from '../../appointments/time';
import { requireRole } from '../../auth/guards';
import { PASSWORD_RESET_ENABLED } from '../../features';
import { loadSession } from '../../auth/session';
import { CopyButton } from '../../components/CopyButton';
import { FormField, useFocusFirstError } from '../../components/FormField';
import { ChevronLeftIcon, ChevronRightIcon, InfoIcon, PlusIcon } from '../../components/icons';
import { Notice } from '../../components/Notice';
import { PageHeader } from '../../components/PageHeader';
import type { IssuedResetCode } from '../../components/ResetCodeNotice';
import { useErrorToast, useToast } from '../../components/Toasts';
import { ResetCodeDialog } from './ResetCodeDialog';

export type AdminData = {
  users: UserPage | null;
  filter: UserFilter;
  /** The signed-in admin, to mark their own row. */
  meId: string;
  error?: string;
};

const guard = requireRole(['ADMIN']);

/** The accounts of the practice (A15), filtered and paged by the query string. */
export async function adminLoader(args: LoaderFunctionArgs): Promise<AdminData | Response> {
  const redirect = await guard(args);
  if (redirect instanceof Response) return redirect;
  const session = await loadSession();
  const meId = session?.user?.id ?? '';
  const filter = filterFromSearch(new URL(args.request.url).searchParams);
  try {
    return { users: await fetchUsers(filter), filter, meId };
  } catch (error) {
    return { users: null, filter, meId, error: errorMessage(error) };
  }
}

export type AdminResult = {
  done?: 'role' | 'deactivated' | 'reactivated' | 'mfaReset';
  /** The one-time token: it lives in this result only and is gone with the next submit or page. */
  invitation?: Invitation;
  /** The one-time password reset code (A34): in the data of the dialog's fetcher only, gone when it closes. */
  resetCode?: IssuedResetCode;
  errors?: InvitationErrors;
  error?: string;
  /** The account an error belongs to, so it shows in that account's dialog. */
  id?: string;
};

/**
 * An invitation (A16), a role change (A17), a deactivation (A18), a reactivation (A33), a reset code
 * (A34) or the reset of another account's second factor (A25).
 */
export async function adminAction({ request }: ActionFunctionArgs): Promise<AdminResult> {
  const form = await request.formData();
  const intent = String(form.get('intent') ?? '');
  const id = String(form.get('id') ?? '');
  try {
    if (intent === 'invite') {
      const checked = validateInvitation({
        email: String(form.get('email') ?? ''),
        displayName: String(form.get('displayName') ?? ''),
        role: String(form.get('role') ?? ''),
      });
      if ('errors' in checked) return { errors: checked.errors };
      const { data, error } = await api.POST('/api/v1/users/invitations', { body: checked.value });
      return data ? { invitation: data } : { error: adminError(error, intent) };
    }
    if (intent === 'role') {
      const role = PRACTICE_ROLES.find((candidate) => candidate === form.get('role'));
      if (!role) return { id, error: errorMessage({ error: { code: 'VALIDATION_ERROR' } }) };
      const { data, error } = await api.PATCH('/api/v1/users/{id}/role', {
        params: { path: { id } },
        body: { role },
      });
      return data ? { id, done: 'role' } : { id, error: adminError(error, intent) };
    }
    if (intent === 'deactivate' || intent === 'reactivate') {
      const { data, error } = await api.POST(
        intent === 'deactivate' ? '/api/v1/users/{id}/deactivate' : '/api/v1/users/{id}/reactivate',
        { params: { path: { id } } },
      );
      return data
        ? { id, done: intent === 'deactivate' ? 'deactivated' : 'reactivated' }
        : { id, error: adminError(error, intent) };
    }
    if (intent === 'mfaReset') {
      // 204 has no body: success is the status, not `data`.
      const { error, response } = await api.POST('/api/v1/users/{id}/mfa/reset', {
        params: { path: { id } },
      });
      return response.ok ? { id, done: 'mfaReset' } : { id, error: adminError(error, intent) };
    }
    if (intent === 'resetCode') {
      const email = String(form.get('email') ?? '');
      const { data, error } = await api.POST('/api/v1/users/password-reset-codes', {
        body: { email },
      });
      return data
        ? { id, resetCode: { ...data, email } }
        : { id, error: adminError(error, intent) };
    }
    return { id, error: errorMessage(null) };
  } catch {
    return { id, error: errorMessage(null) };
  }
}

// Fixed texts for this page; the server's message is never shown (api/errors.ts).
function adminError(error: unknown, intent: string): string {
  switch (errorCode(error)) {
    case 'LAST_ADMIN':
      return 'Das ist die letzte aktive Administration. Bitte ernennen Sie zuerst jemand anderen zur Administration.';
    case 'ROLE_CHANGE_NOT_ALLOWED':
      return 'Bei einem Patientenkonto lässt sich die Rolle nicht ändern. Konten für das Praxisteam entstehen nur über eine Einladung.';
    case 'MFA_NOT_ENABLED':
      return intent === 'mfaReset'
        ? 'Für dieses Konto ist kein zweiter Faktor eingerichtet. Bitte laden Sie die Seite neu.'
        : errorMessage(error);
    case 'NOT_FOUND':
      if (intent === 'resetCode')
        return 'Zu diesem Konto gibt es keinen aktiven Zugang mehr. Bitte laden Sie die Seite neu.';
      if (intent === 'mfaReset')
        return 'Dieses Konto wurde nicht gefunden. Bitte laden Sie die Seite neu.';
      return errorMessage(error);
    case 'FORBIDDEN':
      if (intent === 'resetCode') return 'Für das eigene Konto lässt sich kein Code ausstellen.';
      if (intent === 'mfaReset')
        return 'Den eigenen zweiten Faktor können Sie hier nicht zurücksetzen.';
      return errorMessage(error);
    case 'CONFLICT':
      return intent === 'invite'
        ? 'Das ist so nicht möglich. Möglicherweise gibt es für diese E-Mail-Adresse schon ein Konto oder eine offene Einladung.'
        : errorMessage(error);
    default:
      return errorMessage(error);
  }
}

const DONE_TEXT = {
  role: 'Die Rolle wurde geändert. Die Person muss sich neu anmelden.',
  deactivated: 'Das Konto wurde deaktiviert.',
  reactivated: 'Das Konto wurde wieder aktiviert.',
  mfaReset: 'Der zweite Faktor wurde zurückgesetzt. Die Person ist abgemeldet.',
} as const;

export function AdminPage() {
  const data = useLoaderData<AdminData>();
  const result = useActionData<AdminResult>();
  useErrorToast(result);

  return (
    <Flex direction="column" gap="6">
      <PageHeader title="Verwaltung">
        Hier laden Sie Mitglieder des Praxisteams ein und verwalten alle Konten: Rolle ändern,
        Konten deaktivieren und wieder aktivieren, den zweiten Faktor zurücksetzen. Patientenkonten
        entstehen durch die Registrierung, Konten für das Praxisteam nur durch eine Einladung.
      </PageHeader>

      <InviteForm result={result} />
      <Accounts data={data} />
    </Flex>
  );
}

function InviteForm({ result }: { result: AdminResult | undefined }) {
  const navigation = useNavigation();
  const sending =
    navigation.state === 'submitting' && navigation.formData?.get('intent') === 'invite';
  const form = useRef<HTMLFormElement>(null);
  const [role, setRole] = useState<string>('DOCTOR');
  const [dismissed, setDismissed] = useState<string>();
  const invitation =
    result?.invitation && result.invitation.id !== dismissed ? result.invitation : null;
  useFocusFirstError(form, result?.errors);

  // A sent invitation clears the fields, so the next one cannot repeat the last by accident.
  useEffect(() => {
    if (result?.invitation) form.current?.reset();
  }, [result?.invitation]);

  return (
    <Flex direction="column" gap="4">
      <Heading as="h2" size="5">
        Person einladen
      </Heading>
      <Card size="3">
        <Form ref={form} method="post" noValidate>
          <input type="hidden" name="intent" value="invite" />
          <input type="hidden" name="role" value={role} />
          <Flex direction="column" gap="4">
            <Flex direction={{ initial: 'column', sm: 'row' }} gap="4">
              <Flex direction="column" flexGrow="1" flexBasis="0">
                <FormField label="Name" error={result?.errors?.displayName}>
                  {(control) => (
                    <TextField.Root
                      {...control}
                      name="displayName"
                      size="3"
                      maxLength={100}
                      autoComplete="off"
                    />
                  )}
                </FormField>
              </Flex>
              <Flex direction="column" flexGrow="1" flexBasis="0">
                <FormField label="E-Mail-Adresse" error={result?.errors?.email}>
                  {(control) => (
                    <TextField.Root
                      {...control}
                      name="email"
                      type="email"
                      size="3"
                      maxLength={254}
                      autoComplete="off"
                    />
                  )}
                </FormField>
              </Flex>
            </Flex>
            <Flex direction="column" gap="2">
              <Text as="label" id="invite-role-label" size="2" weight="medium">
                Rolle
              </Text>
              <Select.Root value={role} onValueChange={setRole} size="3">
                <Select.Trigger aria-labelledby="invite-role-label" style={{ maxWidth: 280 }} />
                <Select.Content>
                  {PRACTICE_ROLES.map((practiceRole) => (
                    <Select.Item key={practiceRole} value={practiceRole}>
                      {ROLE_LABEL[practiceRole]}
                    </Select.Item>
                  ))}
                </Select.Content>
              </Select.Root>
              {result?.errors?.role && (
                <Text size="2" color="red">
                  {result.errors.role}
                </Text>
              )}
            </Flex>
            <Flex>
              <Button type="submit" size="3" loading={sending}>
                <PlusIcon />
                Einladung erstellen
              </Button>
            </Flex>
          </Flex>
        </Form>
      </Card>

      {invitation && (
        <TokenNotice invitation={invitation} onDismiss={() => setDismissed(invitation.id)} />
      )}
    </Flex>
  );
}

/** The token is shown here once; it is neither stored nor put into a link or an e-mail. */
function TokenNotice({ invitation, onDismiss }: { invitation: Invitation; onDismiss: () => void }) {
  return (
    <Callout.Root color="amber" highContrast role="status">
      <Callout.Icon>
        <InfoIcon />
      </Callout.Icon>
      {/* Callout.Text is a paragraph, so everything inside is inline-level (span), laid out as blocks by the flex containers. */}
      <Callout.Text>
        <Flex as="span" direction="column" gap="3">
          <Text as="span" size="3" weight="medium">
            Einladung für {invitation.email} ({ROLE_LABEL[invitation.role]})
          </Text>
          <Text as="span" size="2">
            Dieses Token wird nur jetzt angezeigt und danach nicht noch einmal. Geben Sie es der
            eingeladenen Person persönlich oder telefonisch weiter; es wird nichts per E-Mail
            verschickt. Sie gibt es auf der Seite „Einladung annehmen“ (Link auf der Anmeldeseite)
            zusammen mit einem neuen Passwort ein. Die Einladung gilt einmal und bis{' '}
            {formatDateTime(invitation.expiresAt)}.
          </Text>
          <Flex as="span" align="center" gap="3" wrap="wrap">
            <Code size="3" data-testid="invitation-token" style={{ wordBreak: 'break-all' }}>
              {invitation.token}
            </Code>
            <CopyButton text={invitation.token}>Token kopieren</CopyButton>
          </Flex>
          <Flex as="span">
            <Button type="button" variant="soft" color="gray" onClick={onDismiss}>
              Token ausblenden
            </Button>
          </Flex>
        </Flex>
      </Callout.Text>
    </Callout.Root>
  );
}

const STATUS_LABEL = { all: 'Alle', active: 'Aktiv', inactive: 'Deaktiviert' } as const;

function Accounts({ data }: { data: AdminData }) {
  const [params, setParams] = useSearchParams();
  const { filter, users } = data;

  const change = (next: Record<string, string | undefined>) => {
    const merged = new URLSearchParams(params);
    for (const [key, value] of Object.entries(next)) {
      if (value) merged.set(key, value);
      else merged.delete(key);
    }
    setParams(merged, { preventScrollReset: true });
  };
  const first = filter.offset + 1;
  const last = filter.offset + (users?.items.length ?? 0);

  return (
    <Flex direction="column" gap="4">
      <Heading as="h2" size="5">
        Konten
      </Heading>

      <Flex gap="4" wrap="wrap" align="end">
        <Flex direction="column" gap="2">
          <Text as="label" id="filter-role-label" size="2" weight="medium">
            Rolle filtern
          </Text>
          <Select.Root
            value={filter.role ?? 'all'}
            onValueChange={(role) =>
              change({ role: role === 'all' ? undefined : role, offset: undefined })
            }
            size="3"
          >
            <Select.Trigger aria-labelledby="filter-role-label" style={{ minWidth: 220 }} />
            <Select.Content>
              <Select.Item value="all">Alle</Select.Item>
              {(Object.keys(ROLE_LABEL) as Role[]).map((role) => (
                <Select.Item key={role} value={role}>
                  {ROLE_LABEL[role]}
                </Select.Item>
              ))}
            </Select.Content>
          </Select.Root>
        </Flex>
        <Flex direction="column" gap="2">
          <Text as="label" id="filter-status-label" size="2" weight="medium">
            Status filtern
          </Text>
          <Select.Root
            value={filter.status}
            onValueChange={(status) =>
              change({ status: status === 'all' ? undefined : status, offset: undefined })
            }
            size="3"
          >
            <Select.Trigger aria-labelledby="filter-status-label" style={{ minWidth: 180 }} />
            <Select.Content>
              {(Object.keys(STATUS_LABEL) as (keyof typeof STATUS_LABEL)[]).map((status) => (
                <Select.Item key={status} value={status}>
                  {STATUS_LABEL[status]}
                </Select.Item>
              ))}
            </Select.Content>
          </Select.Root>
        </Flex>
      </Flex>

      {data.error && <Notice tone="error">{data.error}</Notice>}

      {users && users.items.length === 0 && (
        <Text as="p" color="gray">
          Keine Konten mit dieser Auswahl.
        </Text>
      )}

      {users && users.items.length > 0 && (
        <>
          <Text as="p" size="2" color="gray" aria-live="polite">
            Konten {first} bis {last} von {users.total}
          </Text>
          <Flex asChild direction="column" gap="3">
            <ul style={{ listStyle: 'none', padding: 0, margin: 0 }}>
              {users.items.map((user) => (
                <li key={user.id}>
                  <UserCard user={user} isMe={user.id === data.meId} />
                </li>
              ))}
            </ul>
          </Flex>
          <Flex gap="3" justify="between">
            <Button
              type="button"
              variant="soft"
              color="gray"
              disabled={filter.offset === 0}
              onClick={() => {
                const offset = Math.max(0, filter.offset - PAGE_SIZE);
                change({ offset: offset > 0 ? String(offset) : undefined });
              }}
            >
              <ChevronLeftIcon />
              Zurück
            </Button>
            <Button
              type="button"
              variant="soft"
              color="gray"
              disabled={last >= users.total}
              onClick={() => change({ offset: String(filter.offset + PAGE_SIZE) })}
            >
              Weiter
              <ChevronRightIcon />
            </Button>
          </Flex>
        </>
      )}
    </Flex>
  );
}

function UserCard({ user, isMe }: { user: User; isMe: boolean }) {
  return (
    <Card size="2">
      <Flex direction={{ initial: 'column', sm: 'row' }} gap="3" justify="between" align="start">
        <Flex direction="column" gap="1">
          <Flex align="center" gap="2" wrap="wrap">
            <Text as="span" size="3" weight="medium">
              {userName(user)}
            </Text>
            {isMe && <Badge color="gray">Sie</Badge>}
            <Badge color={user.role === 'PATIENT' ? 'gray' : 'green'}>
              {ROLE_LABEL[user.role]}
            </Badge>
            {!user.isActive && <Badge color="red">Deaktiviert</Badge>}
            {user.mfaEnabled && <Badge color="blue">Zwei-Faktor</Badge>}
          </Flex>
          {user.displayName && (
            <Text as="span" size="2" color="gray">
              {user.email}
            </Text>
          )}
        </Flex>
        <Flex gap="2" wrap="wrap">
          {PASSWORD_RESET_ENABLED && user.isActive && !isMe && <ResetCodeDialog user={user} />}
          <Button asChild variant="soft" color="gray" size="2">
            <RouterLink
              to={`/admin/audit?actor=${user.id}`}
              aria-label={`Protokoll: ${userName(user)}`}
            >
              Protokoll
            </RouterLink>
          </Button>
          {/* Never the own account (BR-16); without a second factor there is nothing to reset. */}
          {user.mfaEnabled && !isMe && <ActionDialog user={user} kind="mfaReset" isMe={isMe} />}
          {user.isActive && <ActionDialog user={user} kind="role" isMe={isMe} />}
          {user.isActive ? (
            <ActionDialog user={user} kind="deactivate" isMe={isMe} />
          ) : (
            <ActionDialog user={user} kind="reactivate" isMe={isMe} />
          )}
        </Flex>
      </Flex>
    </Card>
  );
}

const DIALOG = {
  role: {
    button: 'Rolle ändern',
    title: 'Rolle ändern?',
    submit: 'Rolle ändern',
    color: undefined,
  },
  deactivate: {
    button: 'Deaktivieren',
    title: 'Konto deaktivieren?',
    submit: 'Konto deaktivieren',
    color: 'red',
  },
  reactivate: {
    button: 'Aktivieren',
    title: 'Konto wieder aktivieren?',
    submit: 'Konto aktivieren',
    color: undefined,
  },
  mfaReset: {
    button: 'Zwei-Faktor zurücksetzen',
    title: 'Zweiten Faktor zurücksetzen?',
    submit: 'Zurücksetzen',
    color: 'red',
  },
} as const;

function ActionDialog({
  user,
  kind,
  isMe,
}: {
  user: User;
  kind: keyof typeof DIALOG;
  isMe: boolean;
}) {
  const fetcher = useFetcher<AdminResult>();
  const toast = useToast();
  const [open, setOpen] = useState(false);
  const [role, setRole] = useState<string>(
    PRACTICE_ROLES.find((candidate) => candidate !== user.role) ?? 'STAFF',
  );
  const text = DIALOG[kind];
  const submitting = fetcher.state !== 'idle';
  const failure = fetcher.data?.error;
  const done = fetcher.data?.done;

  // The row stays after the change, so the dialog closes itself and a toast confirms. The dialog
  // closes while rendering (not in an effect, which would render twice); the toast stays in the
  // effect because it is a side effect.
  const [seenDone, setSeenDone] = useState(done);
  if (done !== seenDone) {
    setSeenDone(done);
    if (done) setOpen(false);
  }
  useEffect(() => {
    if (done) toast.success(DONE_TEXT[done]);
  }, [done, toast]);

  return (
    <AlertDialog.Root open={open} onOpenChange={setOpen}>
      <AlertDialog.Trigger>
        <Button
          variant="soft"
          color={text.color ?? 'gray'}
          size="2"
          aria-label={`${text.button}: ${userName(user)}`}
        >
          {text.button}
        </Button>
      </AlertDialog.Trigger>
      <AlertDialog.Content maxWidth="480px">
        <fetcher.Form method="post" action="/admin">
          <input type="hidden" name="intent" value={kind} />
          <input type="hidden" name="id" value={user.id} />
          {kind === 'role' && <input type="hidden" name="role" value={role} />}
          <Flex direction="column" gap="4">
            <AlertDialog.Title size="5" mb="0">
              {text.title}
            </AlertDialog.Title>
            <AlertDialog.Description size="3">
              {kind === 'role' &&
                `${userName(user)} ist aktuell: ${ROLE_LABEL[user.role]}. Mit der neuen Rolle gelten sofort andere Rechte. Alle Anmeldungen der Person werden beendet, sie muss sich neu anmelden.`}
              {kind === 'deactivate' &&
                `${userName(user)} kann sich danach nicht mehr anmelden, alle Anmeldungen werden beendet. Das Konto und die Daten bleiben erhalten und lassen sich wieder aktivieren.`}
              {kind === 'reactivate' &&
                `${userName(user)} kann sich danach wieder mit der bisherigen Rolle, dem Passwort und dem zweiten Faktor anmelden.`}
              {kind === 'mfaReset' &&
                `Die Authenticator-App und die Wiederherstellungscodes von ${userName(user)} gelten danach nicht mehr, alle Anmeldungen werden beendet. Ein Konto des Praxisteams richtet den zweiten Faktor bei der nächsten Anmeldung neu ein. Setzen Sie ihn nur zurück, wenn Sie die Person persönlich oder telefonisch erkannt haben.`}
            </AlertDialog.Description>
            {isMe && kind !== 'reactivate' && (
              <Text as="p" size="2" color="gray">
                Das ist Ihr eigenes Konto: Sie werden danach abgemeldet.
              </Text>
            )}
            {kind === 'role' && (
              <Flex direction="column" gap="2">
                <Text as="label" id={`role-label-${user.id}`} size="2" weight="medium">
                  Neue Rolle
                </Text>
                <Select.Root value={role} onValueChange={setRole} size="3">
                  <Select.Trigger aria-labelledby={`role-label-${user.id}`} />
                  <Select.Content>
                    {PRACTICE_ROLES.map((practiceRole) => (
                      <Select.Item key={practiceRole} value={practiceRole}>
                        {ROLE_LABEL[practiceRole]}
                      </Select.Item>
                    ))}
                  </Select.Content>
                </Select.Root>
              </Flex>
            )}
            {/* Inside the modal dialog: a toast outside it would be inert (ui-design.md, section 7). */}
            {failure && <Notice tone="error">{failure}</Notice>}
            <Flex direction={{ initial: 'column-reverse', xs: 'row' }} gap="3" justify="end">
              <AlertDialog.Cancel>
                <Button type="button" variant="soft" color="gray" size="3">
                  Abbrechen
                </Button>
              </AlertDialog.Cancel>
              <Button type="submit" color={text.color} size="3" loading={submitting}>
                {text.submit}
              </Button>
            </Flex>
          </Flex>
        </fetcher.Form>
      </AlertDialog.Content>
    </AlertDialog.Root>
  );
}
