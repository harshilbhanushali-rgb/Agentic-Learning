import { afterEach, describe, expect, it } from 'vitest';

import { CONSULT_STORAGE_KEY, availableFrom, consultPayload, consultSummary, loadConsult, saveConsult, toggleConsult } from '@/lib/consult';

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

describe('whose calls the waiting line says are searched', () => {
  it('names exactly who is ticked among those loaded', async () => {
    const { searchedCalls } = await import('@/lib/consult');
    expect(searchedCalls(['naren'])).toBe('Naren’s');
    expect(searchedCalls(['prateek'])).toBe('Prateek’s');
    expect(searchedCalls(['naren', 'paul'])).toBe('Naren’s and Paul’s');
    expect(searchedCalls(['naren', 'prateek', 'paul'])).toBe('Naren’s, Prateek’s and Paul’s');
    expect(searchedCalls(['prateek'], ['naren'])).toBe('Naren’s');
  });
});

describe('only who the service says is loaded (B3)', () => {
  it('builds the chips from the service, and everyone the site knows when it cannot ask', () => {
    expect(availableFrom(['naren'])).toEqual(['naren']);
    expect(availableFrom(['paul', 'naren', 'someone_new'])).toEqual(['naren', 'paul']);
    expect(availableFrom(null)).toEqual(['naren', 'prateek', 'paul']);
    expect(availableFrom([])).toEqual(['naren', 'prateek', 'paul']);
  });

  it('drops a remembered choice of someone not loaded', () => {
    saveConsult(['prateek']);
    expect(loadConsult(['naren', 'paul'])).toEqual(['naren', 'paul']);
    saveConsult(['prateek', 'paul']);
    expect(loadConsult(['naren', 'paul'])).toEqual(['paul']);
  });

  it('everyone loaded ticked is sent as nothing, and summarised as everyone', () => {
    expect(consultPayload(['naren', 'paul'], ['naren', 'paul'])).toBeUndefined();
    expect(consultPayload(['naren'], ['naren', 'paul'])).toEqual(['naren']);
    expect(consultSummary(['naren', 'paul'], ['naren', 'paul'])).toBe('Everyone');
    expect(toggleConsult(['naren'], 'paul', ['naren', 'paul'])).toEqual(['naren', 'paul']);
  });
});

describe('the Product docs chip (2026-12-18)', () => {
  it('is on by default, remembered per browser, and anything unreadable is on', async () => {
    const { DOCS_STORAGE_KEY, loadDocs, saveDocs } = await import('@/lib/consult');
    expect(loadDocs()).toBe(true);
    saveDocs(false);
    expect(loadDocs()).toBe(false);
    saveDocs(true);
    expect(loadDocs()).toBe(true);
    window.localStorage.setItem(DOCS_STORAGE_KEY, 'maybe');
    expect(loadDocs()).toBe(true);
  });

  it('the line beside the chips says whether docs are searched, and nothing when none are loaded', async () => {
    const { sourcesSummary } = await import('@/lib/consult');
    expect(sourcesSummary(['naren', 'prateek', 'paul'], undefined, true)).toBe('Everyone + docs');
    expect(sourcesSummary(['naren', 'prateek', 'paul'], undefined, false)).toBe('Everyone, calls only');
    expect(sourcesSummary(['prateek'], undefined, true)).toBe('Prateek only + docs');
    expect(sourcesSummary(['naren', 'paul'], undefined, false)).toBe('Naren + Paul, calls only');
    expect(sourcesSummary(['naren', 'prateek', 'paul'], undefined, null)).toBe('Everyone');
    // Only Naren loaded: the chips show for docs alone, and "Everyone" would claim more people.
    expect(sourcesSummary(['naren'], ['naren'], true)).toBe('Naren + docs');
    expect(sourcesSummary(['naren'], ['naren'], false)).toBe('Naren, calls only');
  });
});
