import { Box, Button } from '@radix-ui/themes';
import { Link, redirect } from 'react-router';
import { protectedRedirect } from '../../auth/guards';
import { loadSession } from '../../auth/session';
import { MfaEnrollment } from '../auth/MfaPage';

/**
 * Setting up the second factor later (A05): only for a patient without it. Practice roles set it
 * up at their first login, and once it is on there is nothing to set up.
 */
export async function accountMfaLoader(): Promise<null | Response> {
  const session = await loadSession();
  const target = protectedRedirect(session, ['PATIENT']);
  if (target) return redirect(target);
  return session?.user?.mfaEnabled ? redirect('/account') : null;
}

/** The same steps as at login (password, QR code, first code, recovery codes), inside the app. */
export function AccountMfaPage() {
  return (
    <Box maxWidth="32rem">
      <MfaEnrollment
        optional
        next="/account"
        leave={
          <Box>
            <Button asChild variant="ghost" color="gray" size="2">
              <Link to="/account">Abbrechen und zurück zum Konto</Link>
            </Button>
          </Box>
        }
      />
    </Box>
  );
}
