import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { AnswerCard } from '@/components/ask-naren/AnswerCard';
import type { AskNarenAnswer } from '@/types';

const DOC = 'https://docs.joveo.ai/ai-chatbot/channels/whatsapp';

function answer(over: Partial<AskNarenAnswer>): AskNarenAnswer {
  return {
    outcome: 'answered',
    answer: 'Yes, once the number is registered.',
    quote: 'WhatsApp needs a Joveo-provisioned number.',
    citation: { label: 'call.txt', call_filename: 'call.txt', scenario_key: 'tracking_setup' },
    ...over,
  };
}

const docsCitation = {
  kind: 'docs' as const, label: 'AI Chatbot docs: WhatsApp', url: DOC,
  call_filename: '', scenario_key: '', release_notes: false,
};

describe('AnswerCard with product docs (ADR 0020)', () => {
  it('labels a docs-only answer as docs, never as what an expert said, and links the page', () => {
    render(<AnswerCard result={answer({ citation: docsCitation, basis: 'docs' })} />);
    expect(screen.getByText(/From Joveo's product docs — no expert call covers this/)).toBeInTheDocument();
    expect(screen.queryByText(/said on the call/)).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'AI Chatbot docs: WhatsApp' })).toHaveAttribute('href', DOC);
  });

  it('names release notes as release notes', () => {
    render(<AnswerCard result={answer({ citation: { ...docsCitation, release_notes: true }, basis: 'docs' })} />);
    expect(screen.getByText("From Joveo's release notes — no expert call covers this")).toBeInTheDocument();
  });

  it('keeps a call-quoted answer as the expert, and lists the docs it also used', () => {
    render(<AnswerCard result={answer({
      basis: 'calls_and_docs',
      docs_used: [{ label: 'AI Chatbot docs: WhatsApp', url: DOC }],
    })} />);
    expect(screen.getByText(/said on the call/)).toBeInTheDocument();
    expect(screen.getByText('From the product docs:')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'AI Chatbot docs: WhatsApp' })).toHaveAttribute('href', DOC);
  });

  it('never turns a non-http url into a link', () => {
    render(<AnswerCard result={answer({
      citation: { ...docsCitation, url: 'javascript:alert(1)' }, basis: 'docs',
    })} />);
    expect(screen.queryByRole('link')).not.toBeInTheDocument();
    expect(screen.getByText('AI Chatbot docs: WhatsApp')).toBeInTheDocument();
  });
});

describe('AnswerCard older-call note (CURRENT_FACTS)', () => {
  const older = (date: string | null) => ({ label: 'L', call_filename: 'c.txt', date, expert: 'prateek' });

  it('names the month of the oldest dated older call', () => {
    render(<AnswerCard result={answer({ older_calls: [older('2025-09-12'), older('2025-03-01')] })} />);
    expect(screen.getByRole('note')).toHaveTextContent(
      'Uses a call from March 2025. Product details may have changed since, so check before sharing.');
  });

  it('says "an older call" when none carries a date', () => {
    render(<AnswerCard result={answer({ older_calls: [older(null)] })} />);
    expect(screen.getByRole('note')).toHaveTextContent('Uses an older call.');
  });

  it('shows no note when the list is empty or absent', () => {
    render(<AnswerCard result={answer({ older_calls: [] })} />);
    expect(screen.queryByRole('note')).not.toBeInTheDocument();
    render(<AnswerCard result={answer({})} />);
    expect(screen.queryByRole('note')).not.toBeInTheDocument();
  });
});
