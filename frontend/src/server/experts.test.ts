import { describe, expect, it, vi } from 'vitest';

import { CACHE_MS, createExpertsLookup } from '@/server/experts';

const ok = async () => ({ ok: true as const, base: 'http://ask-naren' });
const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });

describe('who is loaded, for the Answer from chips (B3)', () => {
  it('reads the keys the service reports', async () => {
    const f = vi.fn(async (_url: string, _init?: RequestInit) => json(200, { experts: [{ key: 'naren', name: 'Naren', exchanges: 7 }, { key: 'paul' }] }));
    expect(await createExpertsLookup(ok, f)()).toEqual(['naren', 'paul']);
    expect(f.mock.calls[0][0]).toBe('http://ask-naren/experts');
  });

  it('is null whenever the service cannot say, so the page keeps its chips', async () => {
    expect(await createExpertsLookup(async () => ({ ok: false as const, reason: 'x' }), vi.fn())()).toBeNull();
    expect(await createExpertsLookup(ok, async () => json(404, { status: 'not_configured' }))()).toBeNull();
    expect(await createExpertsLookup(ok, async () => json(200, { experts: [] }))()).toBeNull();
    expect(await createExpertsLookup(ok, async () => { throw new Error('down'); })()).toBeNull();
  });

  it('keeps a success for a while and asks again after', async () => {
    let t = 0;
    const f = vi.fn(async () => json(200, { experts: [{ key: 'naren' }] }));
    const lookup = createExpertsLookup(ok, f, () => t);
    await lookup();
    await lookup();
    expect(f).toHaveBeenCalledTimes(1);
    t = CACHE_MS + 1;
    await lookup();
    expect(f).toHaveBeenCalledTimes(2);
  });
});
