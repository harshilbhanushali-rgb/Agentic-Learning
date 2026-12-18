'use client';

import { ALL, CONSULTABLE, type ExpertKey, sourcesSummary, toggleConsult } from '@/lib/consult';

/** The docs chip's badge: a teal beside the people's indigo, orchid and gold; white reads on it. */
const DOCS_BADGE = '#2f7a94';

function chipClass(on: boolean, compact: boolean, cursor: string): string {
  return [
    'inline-flex items-center rounded-full border font-medium transition-colors duration-fast ease-out-quart',
    'focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary',
    compact ? 'h-[30px] gap-[7px] pl-1 pr-[11px] text-[12.5px]' : 'h-9 gap-2 pl-[5px] pr-3 text-[13.5px]',
    on
      ? 'border-[color:color-mix(in_oklch,var(--color-primary)_45%,transparent)] bg-primary-subtle text-primary-active'
      : 'border-line bg-bg text-ink-2 hover:border-[color:color-mix(in_oklch,var(--color-primary)_35%,transparent)] hover:text-ink',
    cursor,
  ].join(' ');
}

function badgeClass(compact: boolean): string {
  return `inline-flex items-center justify-center rounded-full font-bold text-white ${compact ? 'h-[22px] w-[22px] text-[10px]' : 'h-[26px] w-[26px] text-[11px]'}`;
}

/**
 * Whom to answer from, above the question box (2026-12-02). Any combination, as toggle
 * chips: each a real <button aria-pressed>, so keyboard and screen readers get a toggle.
 * The last chip on cannot be turned off -- nobody is not a choice. Design:
 * https://claude.ai/artifact/8XqkEcKRHfAunGdKTkfLFc ("Ask Naren Consult Picker").
 *
 * `docs` (2026-12-18): Joveo's product docs as a source after the people, behind a divider.
 * Shown only when the service has docs loaded (`docs` not null). It is not a person, so it can
 * always be turned off -- at least one person stays on, so there is always something to answer
 * from. Design: https://claude.ai/artifact/Rj4WE7czKwfqYLekwswzRq.
 */
export function ConsultPicker({
  value,
  available = ALL,
  onChange,
  disabled = false,
  compact = false,
  docs = null,
  onDocsChange,
}: {
  value: ExpertKey[];
  /** Who is loaded in the Brain (B3): a chip for each of them only. */
  available?: readonly ExpertKey[];
  onChange: (next: ExpertKey[]) => void;
  disabled?: boolean;
  /** The conversation's composer: a size smaller than the empty page's. */
  compact?: boolean;
  /** Product docs on or off; null when the service has none loaded, and then no chip. */
  docs?: boolean | null;
  onDocsChange?: (on: boolean) => void;
}) {
  return (
    <div
      role="group"
      aria-label={docs === null ? 'Whose calls to answer from' : 'Sources to answer from'}
      className={`flex w-full flex-wrap items-center px-1 ${compact ? 'gap-1.5' : 'gap-2'}`}
    >
      <span aria-hidden="true" className={`mr-1 font-medium text-ink-2 ${compact ? 'text-[12px]' : 'text-[12.5px]'}`}>
        Answer from
      </span>
      {CONSULTABLE.filter(e => available.includes(e.key)).map(({ key, name, initials, badge }) => {
        const on = value.includes(key);
        const last = on && value.length === 1;
        return (
          <button
            key={key}
            type="button"
            aria-pressed={on}
            aria-disabled={last || disabled || undefined}
            title={last ? 'Answer from at least one person' : undefined}
            disabled={disabled}
            onClick={() => { if (!last) onChange(toggleConsult(value, key, available)); }}
            className={chipClass(on, compact, last ? 'cursor-not-allowed' : disabled ? 'cursor-wait' : 'cursor-pointer')}
          >
            <span
              aria-hidden="true"
              className={badgeClass(compact)}
              style={{ background: on ? badge : 'var(--color-ink-placeholder)' }}
            >
              {initials}
            </span>
            {name}
            {on && !compact && (
              <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="2"
                   strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M3.5 8.5l3 3 6-7" />
              </svg>
            )}
          </button>
        );
      })}
      {docs !== null && (
        <>
          <span aria-hidden="true" className={`w-px bg-line ${compact ? 'mx-[3px] h-[18px]' : 'mx-1 h-[22px]'}`} />
          <button
            type="button"
            aria-pressed={docs}
            title="Joveo’s product documentation (Cortex)"
            disabled={disabled}
            onClick={() => onDocsChange?.(!docs)}
            className={chipClass(docs, compact, disabled ? 'cursor-wait' : 'cursor-pointer')}
          >
            <span
              aria-hidden="true"
              className={badgeClass(compact)}
              style={{ background: docs ? DOCS_BADGE : 'var(--color-ink-placeholder)' }}
            >
              <svg width={compact ? 12 : 14} height={compact ? 12 : 14} viewBox="0 0 16 16" fill="none" stroke="#ffffff"
                   strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
                <path d="M4 1.5h5.5L12.5 4.5v10H4z" />
                <path d="M9.5 1.5v3h3" />
                <path d="M6 8h4.5M6 10.5h4.5" />
              </svg>
            </span>
            {compact ? 'Docs' : 'Product docs'}
            {docs && !compact && (
              <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="2"
                   strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M3.5 8.5l3 3 6-7" />
              </svg>
            )}
          </button>
        </>
      )}
      <span className="ml-auto text-[12px] text-ink-placeholder" aria-live="polite">
        {sourcesSummary(value, available, docs)}
      </span>
    </div>
  );
}
