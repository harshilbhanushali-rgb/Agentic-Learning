/**
 * Whom a CSM chooses to consult (2026-12-02): any combination of the experts whose calls are
 * in the Brain. Ticked boxes go to the service as `experts`; all of them ticked is sent as
 * nothing at all, which the service reads as "everyone" -- so an expert added to the Brain
 * later is included by default rather than silently left out.
 *
 * The choice is remembered per browser. Storage can be missing or throw (private windows,
 * blocked site data), so every read and write is guarded and the default is everyone.
 */
export const CONSULTABLE = [
  { key: 'naren', name: 'Naren' },
  { key: 'prateek', name: 'Prateek' },
  { key: 'paul', name: 'Paul' },
] as const;

export type ExpertKey = (typeof CONSULTABLE)[number]['key'];

export const CONSULT_STORAGE_KEY = 'ask-naren-consult';

const ALL: ExpertKey[] = CONSULTABLE.map(e => e.key);

function known(keys: unknown): ExpertKey[] {
  if (!Array.isArray(keys)) return [];
  return ALL.filter(k => keys.includes(k));
}

/** The remembered choice, or everyone. Never empty. */
export function loadConsult(): ExpertKey[] {
  try {
    const raw = window.localStorage.getItem(CONSULT_STORAGE_KEY);
    const keys = raw ? known(JSON.parse(raw)) : [];
    return keys.length ? keys : [...ALL];
  } catch {
    return [...ALL];
  }
}

export function saveConsult(keys: ExpertKey[]): void {
  try {
    window.localStorage.setItem(CONSULT_STORAGE_KEY, JSON.stringify(keys));
  } catch {
    // Not remembered on this browser; the choice still applies to this visit.
  }
}

/** What to send: the ticked keys, or undefined when everyone is ticked. */
export function consultPayload(keys: ExpertKey[]): ExpertKey[] | undefined {
  const chosen = known(keys);
  return chosen.length === 0 || chosen.length === ALL.length ? undefined : chosen;
}

/** Tick or untick one expert. The last ticked box cannot be unticked: nobody is not a choice. */
export function toggleConsult(keys: ExpertKey[], key: ExpertKey): ExpertKey[] {
  if (keys.includes(key)) return keys.length === 1 ? keys : keys.filter(k => k !== key);
  return ALL.filter(k => k === key || keys.includes(k));
}
