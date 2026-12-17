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

  describe('the Product docs chip (2026-12-18)', () => {
    it('is not there when the service has no docs loaded', () => {
      render(<ConsultPicker value={['naren', 'prateek', 'paul']} onChange={() => {}} />);
      expect(screen.queryByRole('button', { name: /docs/i })).not.toBeInTheDocument();
      expect(screen.getByText('Everyone')).toBeInTheDocument();
    });

    it('shows after the people, pressed when on, and the line says so', () => {
      render(<ConsultPicker value={['naren', 'prateek', 'paul']} onChange={() => {}} docs onDocsChange={() => {}} />);
      const buttons = screen.getAllByRole('button');
      expect(buttons[buttons.length - 1]).toHaveAccessibleName(/Product docs/);
      expect(screen.getByRole('button', { name: /Product docs/ })).toHaveAttribute('aria-pressed', 'true');
      expect(screen.getByText('Everyone + docs')).toBeInTheDocument();
    });

    it('can always be turned off, even with one person left, and on again', async () => {
      const onDocsChange = vi.fn();
      const onChange = vi.fn();
      const { rerender } = render(<ConsultPicker value={['paul']} onChange={onChange} docs onDocsChange={onDocsChange} />);
      const chip = screen.getByRole('button', { name: /Product docs/ });
      expect(chip).not.toHaveAttribute('aria-disabled');
      await userEvent.click(chip);
      expect(onDocsChange).toHaveBeenLastCalledWith(false);
      expect(onChange).not.toHaveBeenCalled();
      rerender(<ConsultPicker value={['paul']} onChange={onChange} docs={false} onDocsChange={onDocsChange} />);
      expect(screen.getByRole('button', { name: /Product docs/ })).toHaveAttribute('aria-pressed', 'false');
      expect(screen.getByText('Paul only, calls only')).toBeInTheDocument();
      await userEvent.click(screen.getByRole('button', { name: /Product docs/ }));
      expect(onDocsChange).toHaveBeenLastCalledWith(true);
    });

    it('reads "Docs" in the conversation composer, and waits while a question is asked', async () => {
      const onDocsChange = vi.fn();
      render(<ConsultPicker value={['naren']} onChange={() => {}} docs onDocsChange={onDocsChange} compact disabled />);
      const chip = screen.getByRole('button', { name: /^Docs$/ });
      await userEvent.click(chip);
      expect(onDocsChange).not.toHaveBeenCalled();
    });
  });
});
