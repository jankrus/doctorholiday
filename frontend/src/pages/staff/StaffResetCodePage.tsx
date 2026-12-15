import { Button, Flex, Text, TextField } from '@radix-ui/themes';
import { useRef, useState } from 'react';
import { Form, useActionData, useNavigation, type ActionFunctionArgs } from 'react-router';
import { api } from '../../api/client';
import { errorCode, errorMessage } from '../../api/errors';
import { emailError, type FieldErrors } from '../../auth/validation';
import { requireRole } from '../../auth/guards';
import { FormField, useFocusFirstError } from '../../components/FormField';
import { PageHeader } from '../../components/PageHeader';
import { ResetCodeNotice, type IssuedResetCode } from '../../components/ResetCodeNotice';
import { useErrorToast } from '../../components/Toasts';

/** Only `STAFF` issues codes for patients here (A34); a doctor has no such right, an admin uses the account list. */
export const staffResetCodeLoader = requireRole(['STAFF']);

type ResetCodeResult = {
  /** The one-time code: it lives in this result only and is gone with the next submit or page. */
  issued?: IssuedResetCode;
  fieldErrors?: FieldErrors<'email'>;
  error?: string;
};

// The same text for an address without an account and for one that is not a patient: `STAFF` learns
// nothing about other accounts (BR-02), and the server answers 404 for both.
const NO_PATIENT = 'Zu dieser E-Mail-Adresse gibt es kein passendes Patientenkonto.';

/** Issues a one-time reset code for the patient with this e-mail address (A34, BR-25). */
export async function staffResetCodeAction({
  request,
}: ActionFunctionArgs): Promise<ResetCodeResult> {
  const form = await request.formData();
  const email = String(form.get('email') ?? '').trim();
  const problem = emailError(
    email,
    'Bitte geben Sie die E-Mail-Adresse der Patientin oder des Patienten ein.',
  );
  if (problem) return { fieldErrors: { email: problem } };

  try {
    const { data, error } = await api.POST('/api/v1/users/password-reset-codes', {
      body: { email },
    });
    if (data) return { issued: { ...data, email } };
    const code = errorCode(error);
    return {
      error: code === 'NOT_FOUND' || code === 'FORBIDDEN' ? NO_PATIENT : errorMessage(error),
    };
  } catch {
    return { error: errorMessage(null) };
  }
}

export function StaffResetCodePage() {
  const result = useActionData<ResetCodeResult>();
  const submitting = useNavigation().state === 'submitting';
  const formRef = useRef<HTMLFormElement>(null);
  const [dismissed, setDismissed] = useState<IssuedResetCode>();
  const issued = result?.issued && result.issued !== dismissed ? result.issued : undefined;

  useFocusFirstError(formRef, result?.fieldErrors);
  useErrorToast(result);

  return (
    <Flex direction="column" gap="6">
      <PageHeader title="Passwort-Code ausstellen">
        Hat eine Patientin oder ein Patient das Passwort vergessen, stellen Sie hier einen
        einmaligen Code aus. Tun Sie das erst, wenn Sie die Person persönlich oder telefonisch
        erkannt haben. Sie sehen nur, ob es zu der Adresse ein Patientenkonto gibt, keine weiteren
        Daten.
      </PageHeader>

      {issued && <ResetCodeNotice issued={issued} onDismiss={() => setDismissed(issued)} />}

      <Form
        method="post"
        noValidate
        ref={formRef}
        // A second submit would issue a new code and make the one on the screen, which the patient may
        // already have been told, invalid. This also stops Enter in the field.
        onSubmit={(event) => {
          if (issued) event.preventDefault();
        }}
      >
        <Flex direction="column" gap="5" maxWidth="480px">
          <FormField
            label="E-Mail-Adresse der Patientin oder des Patienten"
            error={result?.fieldErrors?.email}
          >
            {(control) => (
              <TextField.Root
                {...control}
                name="email"
                type="email"
                size="3"
                autoComplete="off"
                inputMode="email"
                spellCheck={false}
                readOnly={!!issued}
              />
            )}
          </FormField>
          <Flex align="center" gap="3" wrap="wrap">
            <Button type="submit" size="3" loading={submitting} disabled={!!issued}>
              Code ausstellen
            </Button>
            {issued && (
              <Text as="span" size="2" color="gray">
                Blenden Sie den Code aus, um einen neuen auszustellen.
              </Text>
            )}
          </Flex>
        </Flex>
      </Form>

      <Text as="p" size="2" color="gray">
        Ein früherer, noch nicht eingelöster Code dieser Person wird dabei ungültig.
      </Text>
    </Flex>
  );
}
