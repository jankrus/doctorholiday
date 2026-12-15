import { Button, Flex, Link, Text, TextField } from '@radix-ui/themes';
import { useRef, useState } from 'react';
import {
  Form,
  Link as RouterLink,
  redirect,
  useActionData,
  useNavigation,
  type ActionFunctionArgs,
} from 'react-router';
import { api } from '../../api/client';
import { errorCode, errorMessage } from '../../api/errors';
import {
  normalizeInvitationToken,
  validateInvitationAcceptance,
  type InvitationAcceptance,
} from '../../auth/invitation';
import {
  isPasswordLengthValid,
  PASSWORD_MAX_LENGTH,
  PASSWORD_MIN_LENGTH,
  passwordLength,
  type FieldErrors,
} from '../../auth/validation';
import { FormField, useFocusFirstError } from '../../components/FormField';
import { PageHeader } from '../../components/PageHeader';
import { PasswordField } from '../../components/PasswordField';
import { Requirement } from '../../components/Requirement';
import { useErrorToast } from '../../components/Toasts';
import { toast } from '../../components/toastStore';

type InvitationResult = {
  fieldErrors?: FieldErrors<keyof InvitationAcceptance>;
  error?: string;
  /** The token is of no use any more (refused, or its address has an account): the field is cleared. */
  clearToken?: boolean;
};

// An unknown, an expired and a used token are one text (`400 INVALID_INVITATION`, as the contract defines,
// from the error map): the page says nothing that would help guessing tokens.
const ADDRESS_TAKEN =
  'Für die eingeladene E-Mail-Adresse gibt es inzwischen ein Konto. Bitte wenden Sie sich an die Administration der Praxis.';

/**
 * Checks the input locally, then accepts the invitation (A02, BR-14). The token and the password travel
 * in the body of a POST only: not in the URL, not in storage, not in the result. The endpoint does not
 * log in, so a success leads to the login page.
 */
export async function invitationAction({
  request,
}: ActionFunctionArgs): Promise<InvitationResult | Response> {
  const form = await request.formData();
  const input: InvitationAcceptance = {
    token: normalizeInvitationToken(String(form.get('token') ?? '')),
    password: String(form.get('password') ?? ''),
    confirmPassword: String(form.get('confirmPassword') ?? ''),
  };
  const fieldErrors = validateInvitationAcceptance(input);
  if (fieldErrors) return { fieldErrors };

  try {
    const { response, error } = await api.POST('/api/v1/auth/invitations/accept', {
      body: { token: input.token, password: input.password },
    });
    if (response.ok) {
      // Raised before the redirect, so the login page shows it and nothing stays in the URL.
      toast.success(
        'Ihr Konto wurde angelegt. Sie können sich jetzt anmelden und richten dabei die Zwei-Faktor-Anmeldung ein.',
      );
      return redirect('/login');
    }
    const code = errorCode(error);
    // Only these two mean that the token is no use any more. After `422 PASSWORD_TOO_COMMON`, `429` or a
    // network failure it is still valid, and it may have been dictated over the phone: it stays.
    if (code === 'INVALID_INVITATION') return { error: errorMessage(error), clearToken: true };
    if (code === 'CONFLICT') return { error: ADDRESS_TAKEN, clearToken: true };
    return { error: errorMessage(error) };
  } catch {
    return { error: errorMessage(null) };
  }
}

export function InvitationPage() {
  const result = useActionData<InvitationResult>();
  const submitting = useNavigation().state === 'submitting';
  const formRef = useRef<HTMLFormElement>(null);
  const [token, setToken] = useState('');
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const errors = result?.fieldErrors ?? {};

  // After the server has answered with an error the passwords are cleared (what was typed should not stay
  // on the screen), and the token too when it is of no use any more. The result object is new for every
  // submit, so this runs once per answer, while rendering (not in an effect, which would render twice).
  const [seen, setSeen] = useState(result);
  if (result !== seen) {
    setSeen(result);
    if (result?.error) {
      if (result.clearToken) setToken('');
      setPassword('');
      setConfirmPassword('');
    }
  }

  useFocusFirstError(formRef, result?.fieldErrors);
  useErrorToast(result);

  const length = passwordLength(password);

  return (
    <Flex direction="column" gap="6">
      <PageHeader title="Einladung annehmen">
        Die Administration der Praxis hat Ihnen ein Token gegeben, persönlich oder telefonisch.
        Geben Sie es hier mit einem neuen Passwort ein. Das Token gilt nur einmal. Danach melden Sie
        sich an und richten die Zwei-Faktor-Anmeldung ein.
      </PageHeader>

      <Form method="post" noValidate ref={formRef}>
        <Flex direction="column" gap="5">
          <FormField label="Token der Einladung" hint="43 Zeichen." error={errors.token}>
            {(control) => (
              <TextField.Root
                {...control}
                name="token"
                size="3"
                autoComplete="off"
                autoCapitalize="none"
                autoCorrect="off"
                spellCheck={false}
                value={token}
                onChange={(event) => setToken(event.target.value)}
              />
            )}
          </FormField>
          <FormField
            label="Neues Passwort"
            error={errors.password}
            hint={
              <Flex direction="column" gap="1">
                <Requirement met={isPasswordLengthValid(password)}>
                  {length > PASSWORD_MAX_LENGTH
                    ? `Höchstens ${PASSWORD_MAX_LENGTH} Zeichen`
                    : `Mindestens ${PASSWORD_MIN_LENGTH} Zeichen`}
                </Requirement>
                <Text as="p" size="2" color="gray">
                  Tipp: Einige zufällige Wörter ergeben ein starkes Passwort, das Sie sich leicht
                  merken können.
                </Text>
              </Flex>
            }
          >
            {(control) => (
              <PasswordField
                {...control}
                name="password"
                size="3"
                autoComplete="new-password"
                value={password}
                onChange={(event) => setPassword(event.target.value)}
              />
            )}
          </FormField>
          <FormField
            label="Neues Passwort wiederholen"
            error={errors.confirmPassword}
            hint={
              confirmPassword && (
                <Requirement met={confirmPassword === password}>
                  Passwörter stimmen überein
                </Requirement>
              )
            }
          >
            {(control) => (
              <PasswordField
                {...control}
                name="confirmPassword"
                size="3"
                autoComplete="new-password"
                value={confirmPassword}
                onChange={(event) => setConfirmPassword(event.target.value)}
              />
            )}
          </FormField>
          <Button type="submit" size="3" loading={submitting}>
            Konto anlegen
          </Button>
        </Flex>
      </Form>

      <Text as="p" size="2">
        <Link asChild weight="medium">
          <RouterLink to="/login">Zurück zur Anmeldung</RouterLink>
        </Link>
      </Text>
    </Flex>
  );
}
