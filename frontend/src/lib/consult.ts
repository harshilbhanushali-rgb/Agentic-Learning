/**
 * Whom a CSM chooses to consult (2026-12-02): any combination of the experts whose calls are
 * in the Brain -- as the service reports them (`availableFrom`), since 2026-12-03. Ticked boxes go to the service as `experts`; all of them ticked is sent as
 * nothing at all, which the service reads as "everyone" -- so an expert added to the Brain
 * later is included by default rather than silently left out.
 *
 * The choice is remembered per browser. Storage can be missing or throw (private windows,
 * blocked site data), so every read and write is guarded and the default is everyone.
 */
// `badge`: each person's colour on their chip, from the Joveo palette (indigo, orchid, gold),
// darkened where needed so the white initials stay readable (4.5:1 or better).
export const CONSULTABLE = [
  { key: 'naren', name: 'Naren', initials: 'N', badge: '#5454bf' },
  { key: 'prateek', name: 'Prateek', initials: 'Pr', badge: '#985080' },
  { key: 'paul', name: 'Paul', initials: 'Pa', badge: '#8a5f26' },
] as const;

export type ExpertKey = (typeof CONSULTABLE)[number]['key'];

export const CONSULT_STORAGE_KEY = 'ask-naren-consult';

/** Everyone the site knows how to show, in chip order. */
export const ALL: ExpertKey[] = CONSULTABLE.map(e => e.key);

/**
 * WHO IS LOADED (B3, 2026-12-03): the experts the service reports from `GET /experts`, as keys
 * this site can show, in chip order. `null` (the service could not be asked) means everyone
 * the site knows -- what the picker showed before the service could say. Chips are built from
 * this, so a Brain without Prateek never offers "Prateek only".
 */
export function availableFrom(reported: readonly string[] | null | undefined): ExpertKey[] {
  if (!reported) return [...ALL];
  const keys = ALL.filter(k => reported.includes(k));
  return keys.length ? keys : [...ALL];
}

function known(keys: unknown, available: readonly ExpertKey[]): ExpertKey[] {
  if (!Array.isArray(keys)) return [];
  return available.filter(k => keys.includes(k));
}

/** The remembered choice among `available`, or everyone available. Never empty. */
export function loadConsult(available: readonly ExpertKey[] = ALL): ExpertKey[] {
  try {
    const raw = window.localStorage.getItem(CONSULT_STORAGE_KEY);
    const keys = raw ? known(JSON.parse(raw), available) : [];
    return keys.length ? keys : [...available];
  } catch {
    return [...available];
  }
}

export function saveConsult(keys: ExpertKey[]): void {
  try {
    window.localStorage.setItem(CONSULT_STORAGE_KEY, JSON.stringify(keys));
  } catch {
    // Not remembered on this browser; the choice still applies to this visit.
  }
}

/** What to send: the ticked keys, or undefined when everyone available is ticked. */
export function consultPayload(keys: ExpertKey[], available: readonly ExpertKey[] = ALL): ExpertKey[] | undefined {
  const chosen = known(keys, available);
  return chosen.length === 0 || chosen.length === available.length ? undefined : chosen;
}

/** Tick or untick one expert. The last ticked box cannot be unticked: nobody is not a choice. */
export function toggleConsult(keys: ExpertKey[], key: ExpertKey, available: readonly ExpertKey[] = ALL): ExpertKey[] {
  if (keys.includes(key)) return keys.length === 1 ? keys : keys.filter(k => k !== key);
  return available.filter(k => k === key || keys.includes(k));
}

/** "Prateek’s", "Naren’s and Paul’s": whose calls the waiting line says are searched. Names
 *  the ticked among those loaded, so it never claims a search the question did not ask for. */
export function searchedCalls(keys: ExpertKey[], available: readonly ExpertKey[] = ALL): string {
  const ticked = known(keys, available);
  const names = CONSULTABLE.filter(e => (ticked.length ? ticked : available).includes(e.key))
    .map(e => `${e.name}’s`);
  return names.length > 1 ? `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}` : names[0] ?? '';
}

/** "Everyone", "Paul only", or "Naren + Prateek": the line beside the chips. */
export function consultSummary(keys: ExpertKey[], available: readonly ExpertKey[] = ALL): string {
  const names = CONSULTABLE.filter(e => available.includes(e.key) && keys.includes(e.key)).map(e => e.name);
  if (names.length === 0 || names.length === available.length) return 'Everyone';
  return names.length === 1 ? `${names[0]} only` : names.join(' + ');
}

/**
 * THE PRODUCT DOCS CHIP (2026-12-18): Joveo's product docs (ADR 0020) as a source beside the
 * people, shown only when the service reports them loaded. On by default; off sends the
 * question as calls only. Remembered per browser under its own key, guarded like the people's.
 * Design: https://claude.ai/artifact/Rj4WE7czKwfqYLekwswzRq.
 */
export const DOCS_STORAGE_KEY = 'ask-naren-docs';

/** The remembered docs choice: off only when "false" was stored; anything else is on. */
export function loadDocs(): boolean {
  try {
    return window.localStorage.getItem(DOCS_STORAGE_KEY) !== 'false';
  } catch {
    return true;
  }
}

export function saveDocs(on: boolean): void {
  try {
    window.localStorage.setItem(DOCS_STORAGE_KEY, on ? 'true' : 'false');
  } catch {
    // Not remembered on this browser; the choice still applies to this visit.
  }
}

/** "Everyone + docs", "Paul only, calls only": the line beside the chips. `docs` is null
 *  when the service has no docs loaded, and the line is then exactly the people's. With one
 *  person loaded the chips show for docs alone, and that person is named: "Everyone" would
 *  claim more people than there are. */
export function sourcesSummary(keys: ExpertKey[], available: readonly ExpertKey[] = ALL, docs: boolean | null = null): string {
  const only = available.length === 1 ? CONSULTABLE.find(e => e.key === available[0])?.name : undefined;
  const who = only ?? consultSummary(keys, available);
  if (docs === null) return who;
  return docs ? `${who} + docs` : `${who}, calls only`;
}
