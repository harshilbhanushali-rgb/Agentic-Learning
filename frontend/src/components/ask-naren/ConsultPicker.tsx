'use client';

import { CONSULTABLE, type ExpertKey, toggleConsult } from '@/lib/consult';

/**
 * Whom to consult, above the question box (2026-12-02). Any combination; the last ticked
 * box cannot be unticked. Plain checkboxes in a fieldset, so keyboard and screen readers get
 * the native behaviour.
 */
export function ConsultPicker({
  value,
  onChange,
  disabled = false,
}: {
  value: ExpertKey[];
  onChange: (next: ExpertKey[]) => void;
  disabled?: boolean;
}) {
  return (
    <fieldset className="flex w-full flex-wrap items-center gap-x-4 gap-y-1.5 px-1" disabled={disabled}>
      <legend className="sr-only">Whose calls to answer from</legend>
      <span aria-hidden="true" className="text-[12.5px] font-medium text-ink-2">
        Consult
      </span>
      {CONSULTABLE.map(({ key, name }) => {
        const checked = value.includes(key);
        const last = checked && value.length === 1;
        return (
          <label
            key={key}
            className={`flex items-center gap-1.5 text-[13px] text-ink ${last ? 'cursor-not-allowed' : 'cursor-pointer'}`}
            title={last ? 'Consult at least one person' : undefined}
          >
            <input
              type="checkbox"
              className="h-3.5 w-3.5 accent-[var(--color-primary)]"
              checked={checked}
              disabled={last}
              onChange={() => onChange(toggleConsult(value, key))}
            />
            {name}
          </label>
        );
      })}
    </fieldset>
  );
}
