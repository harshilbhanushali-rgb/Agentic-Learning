import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import { ConsultPicker } from '@/components/ask-naren/ConsultPicker';

describe('ConsultPicker', () => {
  it('shows each person as a toggle, pressed when consulted', () => {
    render(<ConsultPicker value={['naren', 'paul']} onChange={() => {}} />);
    expect(screen.getByRole('button', { name: /Naren/ })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: /Prateek/ })).toHaveAttribute('aria-pressed', 'false');
    expect(screen.getByText('Naren + Paul')).toBeInTheDocument();
  });

  it('turns a person on or off', async () => {
    const onChange = vi.fn();
    render(<ConsultPicker value={['naren', 'paul']} onChange={onChange} />);
    await userEvent.click(screen.getByRole('button', { name: /Prateek/ }));
    expect(onChange).toHaveBeenLastCalledWith(['naren', 'prateek', 'paul']);
    await userEvent.click(screen.getByRole('button', { name: /Naren/ }));
    expect(onChange).toHaveBeenLastCalledWith(['paul']);
  });

  it('will not turn off the last person', async () => {
    const onChange = vi.fn();
    render(<ConsultPicker value={['paul']} onChange={onChange} />);
    const paul = screen.getByRole('button', { name: /Paul/ });
    expect(paul).toHaveAttribute('aria-disabled', 'true');
    await userEvent.click(paul);
    expect(onChange).not.toHaveBeenCalled();
  });
});
