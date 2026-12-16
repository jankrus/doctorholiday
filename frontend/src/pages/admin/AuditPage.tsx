import { Badge, Button, Card, Flex, IconButton, Select, Text, TextField } from '@radix-ui/themes';
import { useState } from 'react';
import { useLoaderData, useSearchParams, type LoaderFunctionArgs } from 'react-router';
import {
  AUDIT_ACTION_LABEL,
  AUDIT_OUTCOME_LABEL,
  AUDIT_PAGE_SIZE,
  MAX_AUDIT_OFFSET,
  auditFilterFromSearch,
  auditRangeError,
  describeTarget,
  fetchAuditEvents,
  isAuditDay,
  shortId,
  type AuditAction,
  type AuditEvent,
  type AuditEventPage,
  type AuditFilter,
  type AuditOutcome,
} from '../../admin/audit';
import { errorMessage } from '../../api/errors';
import { formatDateTime } from '../../appointments/time';
import { requireRole } from '../../auth/guards';
import { loadSession } from '../../auth/session';
import { FormField } from '../../components/FormField';
import { ChevronLeftIcon, ChevronRightIcon, CloseIcon } from '../../components/icons';
import { Notice } from '../../components/Notice';
import { PageHeader } from '../../components/PageHeader';

export type AuditData = {
  events: AuditEventPage | null;
  filter: AuditFilter;
  /** The signed-in admin, so their own entries read "Sie". */
  meId: string;
  error?: string;
  /** A range that ends before it starts: shown at the date field, nothing is requested. */
  rangeError?: string;
};

const guard = requireRole(['ADMIN']);

/** The audit log (A21, FR-28), filtered and paged by the query string. */
export async function auditLoader(args: LoaderFunctionArgs): Promise<AuditData | Response> {
  const redirect = await guard(args);
  if (redirect instanceof Response) return redirect;
  const session = await loadSession();
  const meId = session?.user?.id ?? '';
  const filter = auditFilterFromSearch(new URL(args.request.url).searchParams);
  const rangeError = auditRangeError(filter);
  if (rangeError) return { events: null, filter, meId, rangeError };
  try {
    return { events: await fetchAuditEvents(filter), filter, meId };
  } catch (error) {
    return { events: null, filter, meId, error: errorMessage(error) };
  }
}

const ACTIONS_BY_LABEL = (Object.keys(AUDIT_ACTION_LABEL) as AuditAction[]).sort((a, b) =>
  AUDIT_ACTION_LABEL[a].localeCompare(AUDIT_ACTION_LABEL[b], 'de'),
);
const OUTCOMES = Object.keys(AUDIT_OUTCOME_LABEL) as AuditOutcome[];
const OUTCOME_COLOR = { SUCCESS: 'green', FAILURE: 'amber', DENIED: 'red' } as const;

export function AuditPage() {
  const data = useLoaderData<AuditData>();
  const [params, setParams] = useSearchParams();
  const { filter, events } = data;

  // Every filter change starts on the first page again.
  const change = (next: Record<string, string | undefined>) => {
    const merged = new URLSearchParams(params);
    merged.delete('offset');
    for (const [key, value] of Object.entries(next)) {
      if (value) merged.set(key, value);
      else merged.delete(key);
    }
    setParams(merged, { preventScrollReset: true });
  };
  const page = (offset: number) => {
    const merged = new URLSearchParams(params);
    if (offset > 0) merged.set('offset', String(offset));
    else merged.delete('offset');
    setParams(merged, { preventScrollReset: true });
  };

  const first = filter.offset + 1;
  const last = filter.offset + (events?.items.length ?? 0);
  const atLimit = filter.offset + AUDIT_PAGE_SIZE > MAX_AUDIT_OFFSET;

  return (
    <Flex direction="column" gap="6">
      <PageHeader title="Protokoll">
        Hier sehen Sie, wer wann was in der Praxis-Software getan hat: Anmeldungen, Änderungen an
        Konten, Terminen und Arbeitszeiten sowie verweigerte Zugriffe. Die Einträge lassen sich
        nicht ändern. Das Protokoll enthält keine Namen, nur Kennungen und die IP-Adresse.
      </PageHeader>

      <Flex gap="4" wrap="wrap" align="start">
        <Flex direction="column" gap="2">
          <Text as="label" id="audit-action-label" size="2" weight="medium">
            Aktion
          </Text>
          <Select.Root
            value={filter.action ?? 'all'}
            onValueChange={(action) => change({ action: action === 'all' ? undefined : action })}
            size="3"
          >
            <Select.Trigger aria-labelledby="audit-action-label" style={{ minWidth: 260 }} />
            <Select.Content>
              <Select.Item value="all">Alle Aktionen</Select.Item>
              {ACTIONS_BY_LABEL.map((action) => (
                <Select.Item key={action} value={action}>
                  {AUDIT_ACTION_LABEL[action]}
                </Select.Item>
              ))}
            </Select.Content>
          </Select.Root>
        </Flex>
        <Flex direction="column" gap="2">
          <Text as="label" id="audit-outcome-label" size="2" weight="medium">
            Ergebnis
          </Text>
          <Select.Root
            value={filter.outcome ?? 'all'}
            onValueChange={(outcome) =>
              change({ outcome: outcome === 'all' ? undefined : outcome })
            }
            size="3"
          >
            <Select.Trigger aria-labelledby="audit-outcome-label" style={{ minWidth: 180 }} />
            <Select.Content>
              <Select.Item value="all">Alle Ergebnisse</Select.Item>
              {OUTCOMES.map((outcome) => (
                <Select.Item key={outcome} value={outcome}>
                  {AUDIT_OUTCOME_LABEL[outcome]}
                </Select.Item>
              ))}
            </Select.Content>
          </Select.Root>
        </Flex>
        <DateFilter label="Von" value={filter.from} onCommit={(from) => change({ from })} />
        <DateFilter
          label="Bis"
          value={filter.to}
          error={data.rangeError}
          onCommit={(to) => change({ to })}
        />
      </Flex>

      {filter.actor && (
        <Flex align="center" gap="2">
          <Badge size="2" color="gray">
            Person {shortId(filter.actor)}
          </Badge>
          <IconButton
            type="button"
            size="1"
            variant="ghost"
            color="gray"
            aria-label="Filter Person entfernen"
            onClick={() => change({ actor: undefined })}
          >
            <CloseIcon />
          </IconButton>
        </Flex>
      )}

      {data.error && <Notice tone="error">{data.error}</Notice>}

      {events && events.items.length === 0 && (
        <Text as="p" color="gray">
          Keine Einträge mit dieser Auswahl.
        </Text>
      )}

      {events && events.items.length > 0 && (
        <Flex direction="column" gap="4">
          <Text as="p" size="2" color="gray" aria-live="polite">
            Einträge {first} bis {last} von {events.total}
          </Text>
          <Flex asChild direction="column" gap="3">
            <ul aria-label="Protokolleinträge" style={{ listStyle: 'none', padding: 0, margin: 0 }}>
              {events.items.map((event) => (
                <li key={event.id}>
                  <EventCard event={event} meId={data.meId} />
                </li>
              ))}
            </ul>
          </Flex>
          <Flex gap="3" justify="between" align="center" wrap="wrap">
            <Button
              type="button"
              variant="soft"
              color="gray"
              disabled={filter.offset === 0}
              onClick={() => page(Math.max(0, filter.offset - AUDIT_PAGE_SIZE))}
            >
              <ChevronLeftIcon />
              Zurück
            </Button>
            {atLimit && last < events.total && (
              <Text as="p" size="2" color="gray">
                Weiter zurück blättern geht hier nicht. Ältere Einträge finden Sie über den
                Zeitraum.
              </Text>
            )}
            <Button
              type="button"
              variant="soft"
              color="gray"
              disabled={last >= events.total || atLimit}
              onClick={() => page(filter.offset + AUDIT_PAGE_SIZE)}
            >
              Weiter
              <ChevronRightIcon />
            </Button>
          </Flex>
        </Flex>
      )}
    </Flex>
  );
}

/**
 * A day of the range. While a date is typed, the field reports nothing until day, month and year are
 * there, and then a year that grows digit by digit (0002, 0020, 0202, 2026). The field keeps what is
 * typed and changes the query only for a complete day; leaving it empty removes the filter.
 */
function DateFilter({
  label,
  value,
  error,
  onCommit,
}: {
  label: string;
  value: string | undefined;
  error?: string;
  onCommit: (day: string | undefined) => void;
}) {
  const [draft, setDraft] = useState(value ?? '');
  // A new value from the query (another filter, back button) replaces the draft; set while
  // rendering, not in an effect, which would render twice.
  const [seen, setSeen] = useState(value);
  if (value !== seen) {
    setSeen(value);
    setDraft(value ?? '');
  }

  return (
    <FormField label={label} error={error}>
      {(control) => (
        <TextField.Root
          {...control}
          type="date"
          size="3"
          min="1900-01-01"
          value={draft}
          onChange={(event) => {
            const next = event.target.value;
            setDraft(next);
            if (isAuditDay(next) && next !== value) onCommit(next);
          }}
          onBlur={() => {
            if (!draft && value) onCommit(undefined);
          }}
        />
      )}
    </FormField>
  );
}

function EventCard({ event, meId }: { event: AuditEvent; meId: string }) {
  const actor = !event.actorId
    ? 'Unbekannt'
    : event.actorId === meId
      ? 'Sie'
      : `Konto ${shortId(event.actorId)}`;
  const target = describeTarget(event.target);
  return (
    <Card size="2">
      <Flex direction="column" gap="1">
        <Flex align="center" gap="2" wrap="wrap">
          <Text as="span" size="3" weight="medium">
            {AUDIT_ACTION_LABEL[event.action] ?? event.action}
          </Text>
          <Badge color={OUTCOME_COLOR[event.outcome] ?? 'gray'}>
            {AUDIT_OUTCOME_LABEL[event.outcome] ?? event.outcome}
          </Badge>
        </Flex>
        <Flex gap="4" wrap="wrap">
          <Text as="span" size="2" color="gray">
            {formatDateTime(event.timestamp)}
          </Text>
          <Text as="span" size="2" color="gray" title={event.actorId}>
            Durch: {actor}
          </Text>
          {target && (
            <Text as="span" size="2" color="gray" title={event.target}>
              Betrifft: {target}
            </Text>
          )}
          {event.ip && (
            <Text as="span" size="2" color="gray">
              IP {event.ip}
            </Text>
          )}
        </Flex>
      </Flex>
    </Card>
  );
}
