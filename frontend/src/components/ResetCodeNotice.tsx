import { Button, Callout, Code, Flex, Text } from '@radix-ui/themes';
import { formatDateTime } from '../appointments/time';
import { CopyButton } from './CopyButton';
import { InfoIcon } from './icons';
import './ResetCodeNotice.css';

export type IssuedResetCode = { code: string; expiresAt: string; email: string };

/**
 * A password reset code (A34, BR-25), shown exactly once. The code lives only in the result that the
 * caller holds, so it is gone with the next submit, with `onDismiss` and with the page; it is never
 * written to a toast, to storage or to the URL.
 */
export function ResetCodeNotice({
  issued,
  onDismiss,
  dismissLabel = 'Code ausblenden',
}: {
  issued: IssuedResetCode;
  onDismiss: () => void;
  dismissLabel?: string;
}) {
  return (
    <Callout.Root color="amber" highContrast role="status">
      <Callout.Icon>
        <InfoIcon />
      </Callout.Icon>
      {/* Callout.Text is a paragraph, so everything inside is inline-level (span), laid out as blocks by the flex containers. */}
      <Callout.Text>
        <Flex as="span" direction="column" gap="3">
          <Text as="span" size="3" weight="medium">
            Code für {issued.email}
          </Text>
          <Text as="span" size="2">
            Dieser Code wird nur jetzt angezeigt und danach nicht noch einmal. Geben Sie ihn der
            Person persönlich oder telefonisch weiter, nachdem Sie sie erkannt haben; es wird nichts
            per E-Mail verschickt. Sie gibt ihn auf der Anmeldeseite unter „Passwort vergessen?“
            zusammen mit einem neuen Passwort ein. Der Code gilt einmal und bis{' '}
            {formatDateTime(issued.expiresAt)}; ein früherer, noch nicht eingelöster Code ist damit
            ungültig.
          </Text>
          <Flex as="span" align="center" gap="3" wrap="wrap">
            <Code size="4" className="reset-code" data-testid="reset-code">
              {issued.code}
            </Code>
            <CopyButton text={issued.code}>Code kopieren</CopyButton>
          </Flex>
          <Flex as="span">
            <Button type="button" variant="soft" color="gray" onClick={onDismiss}>
              {dismissLabel}
            </Button>
          </Flex>
        </Flex>
      </Callout.Text>
    </Callout.Root>
  );
}
