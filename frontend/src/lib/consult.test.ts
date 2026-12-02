import { afterEach, describe, expect, it } from 'vitest';

import { CONSULT_STORAGE_KEY, consultPayload, loadConsult, saveConsult, toggleConsult } from '@/lib/consult';

afterEach(() => window.localStorage.clear());

describe('whom to consult', () => {
  it('everyone by default, and everyone ticked is sent as nothing', () => {
    expect(loadConsult()).toEqual(['naren', 'prateek', 'paul']);
    expect(consultPayload(['naren', 'prateek', 'paul'])).toBeUndefined();
    expect(consultPayload(['prateek'])).toEqual(['prateek']);
  });

  it('remembers the choice, and ignores a stored value it does not understand', () => {
    saveConsult(['paul']);
    expect(loadConsult()).toEqual(['paul']);
    window.localStorage.setItem(CONSULT_STORAGE_KEY, '{not json');
    expect(loadConsult()).toEqual(['naren', 'prateek', 'paul']);
    window.localStorage.setItem(CONSULT_STORAGE_KEY, JSON.stringify(['someone_else']));
    expect(loadConsult()).toEqual(['naren', 'prateek', 'paul']);
  });

  it('the last ticked person cannot be unticked, and order stays fixed', () => {
    expect(toggleConsult(['paul'], 'paul')).toEqual(['paul']);
    expect(toggleConsult(['paul'], 'naren')).toEqual(['naren', 'paul']);
    expect(toggleConsult(['naren', 'paul'], 'naren')).toEqual(['paul']);
  });
});

describe('the line beside the chips', () => {
  it('says who is consulted', async () => {
    const { consultSummary } = await import('@/lib/consult');
    expect(consultSummary(['naren', 'prateek', 'paul'])).toBe('Everyone');
    expect(consultSummary(['paul'])).toBe('Paul only');
    expect(consultSummary(['naren', 'prateek'])).toBe('Naren + Prateek');
  });
});
