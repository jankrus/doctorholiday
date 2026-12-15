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
import { errorMessage } from '../../api/errors';
import {
  isPasswordLengthValid,
  normalizeResetCode,
  PASSWORD_MAX_LENGTH,
  PASSWORD_MIN_LENGTH,
  passwordLength,
  validatePasswordReset,
  type FieldErrors,
  type PasswordResetInput,
} from '../../auth/validation';
import { FormField, useFocusFirstError } from '../../components/FormField';
import { PageHeader } from '../../components/PageHeader';
import { PasswordField } from '../../components/PasswordField';
import { Requirement } from '../../components/Requirement';
import { useErrorToast } from '../../components/Toasts';
import { toast } from '../../components/toastStore';

type ForgotResult = { fieldErrors?: FieldErrors<keyof PasswordResetInput>; error?: string };

/**
 * Checks the input locally, then redeems the code (A35, BR-25). The server answers every failure with
 * the same `400 INVALID_RESET_CODE`, and so does this page. The code and the password live in the
 * form data of this request only: not in the URL (a POST), not in storage, and the result carries
 * neither. A success does not log in; it leads to the login page.
 */
export async function forgotPasswordAction({
  request,
}: ActionFunctionArgs): Promise<ForgotResult | Response> {
  const form = await request.formData();
  const input: PasswordResetInput = {
    email: String(form.get('email') ?? '').trim(),
    code: normalizeResetCode(String(form.get('code') ?? '')),
    password: String(form.get('password') ?? ''),
    confirmPassword: String(form.get('confirmPassword') ?? ''),
  };
  const fieldErrors = validatePasswordReset(input);
  if (fieldErrors) return { fieldErrors };

  try {
    const { response, error } = await api.POST('/api/v1/auth/password-reset', {
      body: { email: input.email, code: input.code, newPassword: input.password },
    });
    if (response.ok) {
      // Raised before the redirect, so the login page shows it and nothing stays in the URL.
      toast.success('Ihr Passwort wurde zurückgesetzt. Sie können sich jetzt damit anmelden.');
      return redirect('/login');
    }
    return { error: errorMessage(error) };
  } catch {
    return { error: errorMessage(null) };
  }
}

export function ForgotPasswordPage() {
  const result = useActionData<ForgotResult>();
  const submitting = useNavigation().state === 'submitting';
  const formRef = useRef<HTMLFormElement>(null);
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const errors = result?.fieldErrors ?? {};

  useFocusFirstError(formRef, result?.fieldErrors);
  useErrorToast(result);

  const length = passwordLength(password);

  return (
    <Flex direction="column" gap="6">
      <PageHeader title="Passwort zurücksetzen">
        Wenn Sie Ihr Passwort vergessen haben, stellt Ihnen die Praxis einen einmaligen Code aus,
        persönlich oder telefonisch, nachdem sie Sie erkannt hat. Es wird nichts per E-Mail
        verschickt. Der Code gilt 15 Minuten und nur einmal. Danach werden alle Ihre Anmeldungen
        beendet und Sie melden sich mit dem neuen Passwort an; eine eingerichtete
        Zwei-Faktor-Anmeldung bleibt bestehen.
      </PageHeader>

      <Form method="post" noValidate ref={formRef}>
        <Flex direction="column" gap="5">
          <FormField label="E-Mail-Adresse" error={errors.email}>
            {(control) => (
              <TextField.Root
                {...control}
                name="email"
                type="email"
                size="3"
                autoComplete="email"
                inputMode="email"
                spellCheck={false}
              />
            )}
          </FormField>
          <FormField
            label="Code der Praxis"
            hint="Zehn Zeichen im Format xxxxx-xxxxx."
            error={errors.code}
          >
            {(control) => (
              <TextField.Root
                {...control}
                name="code"
                size="3"
                autoComplete="off"
                autoCapitalize="none"
                autoCorrect="off"
                spellCheck={false}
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
            Passwort zurücksetzen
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
