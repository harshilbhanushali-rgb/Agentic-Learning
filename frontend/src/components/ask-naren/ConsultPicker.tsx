'use client';

import { ALL, CONSULTABLE, type ExpertKey, consultSummary, toggleConsult } from '@/lib/consult';

/**
 * Whom to answer from, above the question box (2026-12-02). Any combination, as toggle
 * chips: each a real <button aria-pressed>, so keyboard and screen readers get a toggle.
 * The last chip on cannot be turned off -- nobody is not a choice. Design:
 * https://claude.ai/artifact/8XqkEcKRHfAunGdKTkfLFc ("Ask Naren Consult Picker").
 */
export function ConsultPicker({
  value,
  available = ALL,
  onChange,
  disabled = false,
  compact = false,
}: {
  value: ExpertKey[];
  /** Who is loaded in the Brain (B3): a chip for each of them only. */
  available?: readonly ExpertKey[];
  onChange: (next: ExpertKey[]) => void;
  disabled?: boolean;
  /** The conversation's composer: a size smaller than the empty page's. */
  compact?: boolean;
}) {
  return (
    <div
      role="group"
      aria-label="Whose calls to answer from"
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
            className={[
              'inline-flex items-center rounded-full border font-medium transition-colors duration-fast ease-out-quart',
              'focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary',
              compact ? 'h-[30px] gap-[7px] pl-1 pr-[11px] text-[12.5px]' : 'h-9 gap-2 pl-[5px] pr-3 text-[13.5px]',
              on
                ? 'border-[color:color-mix(in_oklch,var(--color-primary)_45%,transparent)] bg-primary-subtle text-primary-active'
                : 'border-line bg-bg text-ink-2 hover:border-[color:color-mix(in_oklch,var(--color-primary)_35%,transparent)] hover:text-ink',
              last ? 'cursor-not-allowed' : disabled ? 'cursor-wait' : 'cursor-pointer',
            ].join(' ')}
          >
            <span
              aria-hidden="true"
              className={`inline-flex items-center justify-center rounded-full font-bold text-white ${compact ? 'h-[22px] w-[22px] text-[10px]' : 'h-[26px] w-[26px] text-[11px]'}`}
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
      <span className="ml-auto text-[12px] text-ink-placeholder" aria-live="polite">
        {consultSummary(value, available)}
      </span>
    </div>
  );
}
