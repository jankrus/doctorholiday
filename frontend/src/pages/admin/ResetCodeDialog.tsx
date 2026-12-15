import { AlertDialog, Button, Flex } from '@radix-ui/themes';
import { useState } from 'react';
import { useFetcher } from 'react-router';
import { userName, type User } from '../../admin/users';
import { Notice } from '../../components/Notice';
import { ResetCodeNotice } from '../../components/ResetCodeNotice';
import type { AdminResult } from './AdminPage';

/**
 * Issues a one-time password reset code for an account (A34, BR-25). The code stays in the fetcher's
 * data while the dialog is open: when the dialog has closed, by any means, the fetcher is reset, so the
 * code is gone from the screen and from the router's state; leaving the page removes the fetcher too.
 */
export function ResetCodeDialog({ user }: { user: User }) {
  const fetcher = useFetcher<AdminResult>();
  const [open, setOpen] = useState(false);
  const issued = fetcher.data?.resetCode;
  const failure = fetcher.data?.error;
  const submitting = fetcher.state !== 'idle';

  return (
    <AlertDialog.Root
      open={open}
      onOpenChange={(next) => {
        // While the code is being issued the dialog stays: closing now would drop the answer, although
        // the server may already have issued the new code and made the patient's earlier one invalid.
        if (!next && submitting) return;
        setOpen(next);
      }}
    >
      <AlertDialog.Trigger>
        <Button
          variant="soft"
          color="gray"
          size="2"
          aria-label={`Passwort-Code ausstellen: ${userName(user)}`}
        >
          Passwort-Code
        </Button>
      </AlertDialog.Trigger>
      {/* The code is cleared once the dialog is gone, after its fade-out: clearing it at the click would
          flash the question again while the dialog is still on screen. */}
      <AlertDialog.Content
        maxWidth="520px"
        onEscapeKeyDown={(event) => {
          if (submitting) event.preventDefault();
        }}
        onCloseAutoFocus={() => fetcher.reset()}
      >
        <fetcher.Form method="post" action="/admin">
          <input type="hidden" name="intent" value="resetCode" />
          <input type="hidden" name="id" value={user.id} />
          <input type="hidden" name="email" value={user.email ?? ''} />
          <Flex direction="column" gap="4">
            <AlertDialog.Title size="5" mb="0">
              {issued ? 'Code ausgestellt' : 'Passwort-Code ausstellen?'}
            </AlertDialog.Title>
            <AlertDialog.Description size="3">
              {issued
                ? `Der Code für ${userName(user)} ist unten zu sehen.`
                : `Stellen Sie den Code nur aus, wenn Sie ${userName(user)} persönlich oder telefonisch erkannt haben. Ein früherer, noch nicht eingelöster Code ist danach ungültig.`}
            </AlertDialog.Description>
            {issued && (
              <ResetCodeNotice
                issued={issued}
                onDismiss={() => setOpen(false)}
                dismissLabel="Schließen"
              />
            )}
            {/* Inside the modal dialog: a toast outside it would be inert (ui-design.md, section 7). */}
            {failure && <Notice tone="error">{failure}</Notice>}
            {!issued && (
              <Flex direction={{ initial: 'column-reverse', xs: 'row' }} gap="3" justify="end">
                <AlertDialog.Cancel>
                  <Button type="button" variant="soft" color="gray" size="3" disabled={submitting}>
                    Abbrechen
                  </Button>
                </AlertDialog.Cancel>
                <Button type="submit" size="3" loading={submitting}>
                  Code ausstellen
                </Button>
              </Flex>
            )}
          </Flex>
        </fetcher.Form>
      </AlertDialog.Content>
    </AlertDialog.Root>
  );
}
